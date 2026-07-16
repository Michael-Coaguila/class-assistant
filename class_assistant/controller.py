"""
controller.py — Orquestador entre la UI y los subsistemas (audio / STT / LLM).

La UI (overlay_window) solo emite señales y expone métodos de actualización; aquí se
decide qué hacer con ellas y se gestionan los hilos:

  · TranscribeWorker  — audio_capture → vad → transcriber, en su propio QThread.
                        Emite `final` (línea confirmada) y `error`.
  · StreamAnswerWorker — assistant → llm_client (streaming), en otro QThread por cada
                        pregunta. Emite `started`, `chunk`, `done` (texto completo) y `failed`.

Regla de oro: los workers solo `emit`; tocar widgets ocurre en el hilo principal vía
slots. Los imports pesados (torch/faster-whisper) son perezosos: solo al empezar a
escuchar, para que el arranque de la app sea inmediato.
"""

import logging
import time

from PyQt5.QtCore import QCoreApplication, QObject, QThread, pyqtSignal

from class_assistant import course_context, detector, session_store, transcript_filter
from class_assistant.assistant import Assistant
from class_assistant.llm_client import AIError, LLMClient
from class_assistant.transcript_buffer import TranscriptBuffer

_log = logging.getLogger(__name__)

# Ignora enunciados muy cortos (< 0.4 s): suelen ser ruido/dings que el STT
# convierte en "palabras" inventadas.
_MIN_UTTER_SAMPLES = int(0.4 * 16000)

# Proactividad: como máximo una sugerencia cada N segundos (anti-spam).
_PROACTIVE_COOLDOWN_S = 12.0

# Modo focus: como máximo un análisis automático cada N segundos.
_FOCUS_COOLDOWN_S = 5.0

# Memoria conversacional: cuántos pares (pregunta, respuesta) recientes se reenvían al LLM
# para dar continuidad a las preguntas de seguimiento ("¿y por qué?"). Más turnos = más
# contexto pero más tokens; se recorta también por caracteres para acotar el coste.
_HISTORY_MAX_TURNS = 6
_HISTORY_MAX_CHARS = 4000


# ── Puerta anti-eco ───────────────────────────────────────────────────────────────
class SpeechGate:
    """Marca cuándo el audio del sistema (profesor) está sonando, para que el micrófono
    no transcriba el eco de los altavoces como si fuera el alumno."""

    def __init__(self):
        self._until = 0.0

    def mark_system_active(self, hold=1.0):
        self._until = time.time() + hold

    def system_active(self) -> bool:
        return time.time() < self._until


# ── Worker de audio + STT ────────────────────────────────────────────────────────
class TranscribeWorker(QObject):
    final = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, settings, source="loopback", gate=None, vocab="", echo_phrases=None):
        super().__init__()
        self._settings = settings
        self._source = source
        self._gate = gate
        self._vocab = vocab                      # sesga el vocabulario (hotwords/prompt/keyterm)
        self._echo_phrases = echo_phrases or []  # frases que, solas, son eco del sesgo → descartar
        self._echo_suppress = bool(settings.get("mic_echo_suppression", True))
        # Anti-alucinación: gate de energía antes del STT + limpieza después (ver
        # transcript_filter.py). Atacan silencio/ruido → "suscríbete"/bucles/palabras inventadas.
        self._min_rms = float(settings.get("stt_min_rms", 0.005) or 0.0)
        self._clean = bool(settings.get("stt_clean_transcript", True))
        # True desde el arranque: si el usuario pulsa Detener MIENTRAS run() aún carga el
        # modelo (tarda segundos en CPU), stop() debe ganar. Con False inicial había una
        # carrera: stop() ponía False y run() lo pisaba con True → worker zombi que seguía
        # transcribiendo (y generando sugerencias) para siempre.
        self._running = True
        self._capture = None

    def run(self):
        try:
            import numpy as np

            # imports perezosos (cargan torch/whisper)
            from class_assistant import audio_capture, transcriber, vad

            self._capture = audio_capture.AudioCapture(
                device_index=(self._settings.get("audio_device_index")
                              if self._source == "loopback"
                              else self._settings.get("mic_device_index")),
                source=self._source)
            segmenter = vad.VoiceSegmenter(
                min_silence_ms=int(self._settings.get("vad_min_silence_ms") or 700),
                max_utterance_s=float(self._settings.get("vad_max_utterance_s") or 14))
            stt = transcriber.make_transcriber(self._settings, vocab=self._vocab)

            if not self._running:
                return   # el usuario detuvo mientras cargaba el modelo: no abrir el audio
            self._capture.start()
            sys_seen = 0.0   # última vez que el sistema sonaba (solo relevante en micro)
            while self._running:
                try:
                    buf = self._capture.frames.get(timeout=0.3)
                except Exception:
                    continue

                if self._gate is not None:
                    if self._source == "loopback":
                        # Marca "el profesor está sonando" según la energía del audio.
                        if float(np.sqrt(np.mean(buf * buf))) > 0.01:
                            self._gate.mark_system_active()
                    elif self._echo_suppress and self._gate.system_active():
                        sys_seen = time.time()

                for utt in segmenter.process(buf):
                    if not self._running:
                        break
                    if len(utt) < _MIN_UTTER_SAMPLES:
                        continue
                    # Puerta de energía: un enunciado casi-mudo (silencio/ruido de fondo)
                    # hace que Whisper alucine ("suscríbete") o entre en bucle. No lo
                    # mandamos al STT.
                    if (self._min_rms > 0.0
                            and float(np.sqrt(np.mean(utt * utt))) < self._min_rms):
                        continue
                    # Micro: descartar enunciados que coinciden con el audio del sistema
                    # (es eco del altavoz, no la voz del alumno). Heurística half-duplex;
                    # con auriculares no hay eco y conviene mic_echo_suppression=false.
                    if (self._source == "mic" and self._echo_suppress
                            and (time.time() - sys_seen) < 1.5):
                        continue
                    text = stt.transcribe(utt)
                    if self._clean:
                        text = transcript_filter.clean_transcript(
                            text, echo_phrases=self._echo_phrases)
                    if text:
                        self.final.emit(text)
        except Exception as e:
            _log.warning("TranscribeWorker: %s", e)
            self.error.emit(str(e))
        finally:
            if self._capture is not None:
                self._capture.stop()

    def stop(self):
        self._running = False


# ── Worker de respuesta del LLM EN STREAMING (token a token) ─────────────────────
class StreamAnswerWorker(QObject):
    """Responde a una pregunta del alumno emitiendo el texto por trozos según llega del
    LLM, para que aparezca palabra a palabra en el chat en vez de congelar la ventana hasta
    el final. Acumula el texto completo y lo entrega en `done` para el historial."""
    started = pyqtSignal()
    chunk = pyqtSignal(str)
    done = pyqtSignal(str)      # texto completo (para el historial conversacional)
    failed = pyqtSignal(str)

    def __init__(self, assistant, question, context, history=None, deep=False, slide=None):
        super().__init__()
        self._assistant = assistant
        self._question = question
        self._slide = slide   # última diapositiva capturada (formato neutro) o None
        self._context = context
        self._history = history or []
        self._deep = deep

    def run(self):
        try:
            self.started.emit()
            parts = []
            for piece in self._assistant.stream_reactive(
                    self._question, self._context, deep=self._deep, history=self._history,
                    slide=self._slide):
                if piece:
                    parts.append(piece)
                    self.chunk.emit(piece)
            self.done.emit("".join(parts).strip())
        except AIError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"Error inesperado: {e}")


# ── Worker de sugerencia proactiva ───────────────────────────────────────────────
class ProactiveWorker(QObject):
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, assistant, trigger, context, kind):
        super().__init__()
        self._assistant = assistant
        self._trigger = trigger
        self._context = context
        self._kind = kind

    def run(self):
        try:
            text = self._assistant.answer_proactive(
                self._trigger, self._context, self._kind)
            self.done.emit(text or "")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


# ── Worker de rescate / focus (answer_catchup) ───────────────────────────────────
class CatchupWorker(QObject):
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, assistant, context, auto):
        super().__init__()
        self._assistant = assistant
        self._context = context
        self._auto = auto

    def run(self):
        try:
            text = self._assistant.answer_catchup(self._context, auto=self._auto)
            self.done.emit(text or "")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


# ── Worker de resumen de fin de clase ────────────────────────────────────────────
class SummaryWorker(QObject):
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, assistant, transcript):
        super().__init__()
        self._assistant = assistant
        self._transcript = transcript

    def run(self):
        try:
            self.done.emit(self._assistant.answer_summary(self._transcript) or "")
        except AIError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"Error inesperado: {e}")


# ── Worker de explicación de diapositiva (visión) ─────────────────────────────────
class SlideWorker(QObject):
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, assistant, image, context):
        super().__init__()
        self._assistant = assistant
        self._image = image
        self._context = context

    def run(self):
        try:
            self.done.emit(self._assistant.explain_slide(self._image, self._context) or "")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


# ── Worker de generación de términos (autocompletar vocabulario del curso) ────────
class TermGenWorker(QObject):
    done = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, assistant, topic, existing):
        super().__init__()
        self._assistant = assistant
        self._topic = topic
        self._existing = existing

    def run(self):
        try:
            self.done.emit(self._assistant.generate_terms(self._topic, self._existing))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


# ── Controlador ──────────────────────────────────────────────────────────────────
class AppController:
    def __init__(self, overlay, settings):
        self._overlay = overlay
        self._settings = settings
        self._buffer = TranscriptBuffer()
        self._session = session_store.SessionStore()   # guarda transcripción + Q&A por clase
        self._course = course_context.CourseContext(settings)
        self._llm = LLMClient(settings.llm_config())
        self._vision_llm = LLMClient(settings.vision_config())
        self._assistant = Assistant(self._llm, self._course, vision_llm=self._vision_llm)
        self._gate = SpeechGate()   # coordina loopback↔micro para anular el eco
        self._last_session_path = None   # última sesión CERRADA (Detener) para anexar
        self._mic_paused = False         # el micro se apagó por PAUSA (Reanudar lo devuelve)
        self._slide_jobs = []
        self._slide_busy = False
        overlay.attach_course(self._course)
        overlay.set_term_generator(self._run_term_generation)   # autocompletar vocabulario

        self._stt_thread = None
        self._stt_worker = None
        self._mic_thread = None
        self._mic_worker = None
        self._answer_jobs = []      # refs vivas hasta que el hilo termine de verdad
        self._answer_streaming = False   # una respuesta reactiva en streaming a la vez
        self._history = []          # [(pregunta, respuesta)] de esta conversación (memoria)
        self._proactive_jobs = []
        self._graveyard = []        # (thread, worker) detenidos, vivos hasta `finished`
        self._want_listening = False  # estado DESEADO por el usuario (separado del actual)
        self._want_mic = False
        self._proactive_busy = False
        self._last_proactive_t = 0.0
        self._last_trigger = ""
        self._catchup_jobs = []
        self._catchup_busy = False    # rescate manual en curso (anti-spam de clics)
        self._termgen_jobs = []       # generación de términos del curso (autocompletar)
        self._summary_jobs = []       # resumen de fin de clase
        self._summary_busy = False
        self._focus_on = False
        self._focus_busy = False
        self._last_focus_t = 0.0
        self._last_focus_trigger = ""

        overlay.listen_toggled.connect(self._on_listen_toggled)
        overlay.stop_requested.connect(self._on_stop)
        overlay.slide_captured.connect(self._on_slide_captured)
        overlay.mic_toggled.connect(self._on_mic_toggled)
        overlay.question_submitted.connect(self._on_question)
        overlay.new_conversation.connect(self._on_new_conversation)
        overlay.settings_applied.connect(self._on_settings_applied)
        overlay.catchup_requested.connect(self._on_catchup)
        overlay.focus_toggled.connect(self._on_focus_toggled)
        overlay.summary_requested.connect(self._on_summary)

    # ── Gestión de hilos (sin bloquear; vivos hasta que terminen) ────────────────
    def _retire(self, thread, worker):
        """Detiene un worker SIN bloquear la GUI. Conserva la referencia (cementerio)
        hasta que el hilo emita `finished`, para que Qt no destruya un QThread mientras
        sigue corriendo ('QThread: Destroyed while thread is still running')."""
        if thread is None:
            return
        if worker is not None and hasattr(worker, "stop"):
            worker.stop()
        self._graveyard.append((thread, worker))
        thread.finished.connect(lambda: self._reap(thread, worker))
        thread.quit()

    def _reap(self, thread, worker):
        try:
            self._graveyard.remove((thread, worker))
        except ValueError:
            pass

    def _restart(self, source):
        """Reinicia el worker de `source` arrancando el nuevo SOLO cuando el viejo haya
        terminado (su stream de audio ya cerrado), para no abrir el dispositivo dos veces.
        Si el usuario detiene/cierra durante la espera, el reinicio se cancela."""
        if source == "loopback":
            old_t, old_w = self._stt_thread, self._stt_worker
            self._stt_thread = self._stt_worker = None
            starter = self._start_listening
        else:
            old_t, old_w = self._mic_thread, self._mic_worker
            self._mic_thread = self._mic_worker = None
            starter = self._start_mic
        if old_t is None:
            if self._still_wanted(source):
                starter()
            return

        def _go():
            try:
                old_t.finished.disconnect(_go)
            except Exception:
                pass
            if self._still_wanted(source):   # el usuario pudo detener/cerrar entretanto
                starter()

        old_t.finished.connect(_go)
        self._retire(old_t, old_w)

    def _still_wanted(self, source):
        return self._want_listening if source == "loopback" else self._want_mic

    # ── Escucha ───────────────────────────────────────────────────────────────────
    def _on_listen_toggled(self, on: bool):
        self._want_listening = on
        if on:
            self._start_listening()
            # Reanudar devuelve el micro que la pausa apagó.
            if self._mic_paused:
                self._mic_paused = False
                self._want_mic = True
                self._start_mic()
                self._overlay.set_mic(True)
        else:
            self._stop_listening()
            # PAUSA significa pausa: el micro también se detiene (si seguía grabando,
            # la píldora mentiría; y sin loopback la puerta anti-eco queda ciega y la voz
            # del profesor por los altavoces se transcribiría como "Tú").
            if self._mic_thread is not None:
                self._mic_paused = True
                self._want_mic = False
                self._stop_mic()
                self._overlay.set_mic(False)

    def _start_listening(self):
        if self._stt_thread is not None:
            return
        # Abrir la sesión de guardado al empezar a escuchar (una por clase; si ya hay una
        # abierta —p. ej. tras una pausa— se conserva y se sigue anexando).
        if not self._session.is_open():
            self._session.start(topic=self._course.topic, course=self._course.folder)
        # El stack nativo (torch/ctranslate2/onnxruntime) ya se precargó en main.py
        # ANTES que PyQt5, para evitar el WinError 1114 de DLLs en Windows.
        self._stt_worker = TranscribeWorker(self._settings, source="loopback",
                                            gate=self._gate,
                                            vocab=self._course.stt_hotwords(),
                                            echo_phrases=self._course.echo_phrases())
        self._stt_thread = QThread()
        self._stt_worker.moveToThread(self._stt_thread)
        self._stt_thread.started.connect(self._stt_worker.run)
        # Identidad capturada en el connect: un worker RETIRADO (restart/pausa) que emita
        # tarde no debe tocar la UI ni, peor, matar al worker NUEVO con su error.
        w = self._stt_worker
        w.final.connect(lambda t, w=w: self._on_final(t, w))
        w.error.connect(lambda m, w=w: self._on_stt_error(m, w))
        self._stt_thread.start()

    def _on_final(self, text: str, worker=None):
        # Puertas anti-zombi: por identidad (worker retirado en un restart) y por deseo
        # (el usuario ya no quiere escuchar). Sin tocar la UI en ninguno de los dos casos.
        if worker is not None and worker is not self._stt_worker:
            return
        if not self._want_listening:
            return
        self._buffer.add_final(text, speaker="Prof")
        self._session.log_transcript("Prof", text)
        self._overlay.append_transcript_final(text, speaker="Prof")
        if self._focus_on:
            self._maybe_focus(text)      # modo focus: la IA vigila todo (pausa la heurística)
        else:
            self._maybe_proactive(text)  # detector heurístico normal

    # ── Micrófono (tu voz) ───────────────────────────────────────────────────────
    def _on_mic_toggled(self, on: bool):
        self._want_mic = on
        self._mic_paused = False   # el usuario toma el control manual del micro
        if on:
            self._start_mic()
        else:
            self._stop_mic()

    def _start_mic(self):
        if self._mic_thread is not None:
            return
        self._mic_worker = TranscribeWorker(self._settings, source="mic", gate=self._gate,
                                            vocab=self._course.stt_hotwords(),
                                            echo_phrases=self._course.echo_phrases())
        self._mic_thread = QThread()
        self._mic_worker.moveToThread(self._mic_thread)
        self._mic_thread.started.connect(self._mic_worker.run)
        w = self._mic_worker
        w.final.connect(lambda t, w=w: self._on_mic_final(t, w))
        w.error.connect(lambda m, w=w: self._on_mic_error(m, w))
        self._mic_thread.start()

    def _on_mic_final(self, text: str, worker=None):
        # Tu propia voz: va al contexto y a la transcripción, pero NO dispara
        # sugerencias proactivas (esas son para las preguntas del profesor).
        if worker is not None and worker is not self._mic_worker:
            return   # puerta anti-zombi por identidad (ver _on_final)
        if not self._want_mic:
            return
        self._buffer.add_final(text, speaker="Tú")
        # Sin sesión abierta (mic activado tras Detener o antes de Escuchar) se anexa a la
        # última clase; NUNCA via log_transcript directo, cuyo _ensure abriría una sesión
        # fantasma sin tema imposible de cerrar desde la UI.
        if self._session.is_open():
            self._session.log_transcript("Tú", text)
        elif self._last_session_path:
            session_store.append_transcript(self._last_session_path, "Tú", text)
        self._overlay.append_transcript_final(text, speaker="Tú")

    def _on_mic_error(self, msg: str, worker=None):
        if worker is not None and worker is not self._mic_worker:
            return   # error tardío de un mic retirado: no apagar el nuevo
        self._want_mic = False
        self._overlay.show_toast(f"Micrófono: {msg}")
        self._overlay.set_mic(False)
        self._stop_mic()

    def _stop_mic(self):
        self._retire(self._mic_thread, self._mic_worker)
        self._mic_thread = None
        self._mic_worker = None

    # ── Aplicar configuración (dispositivos / STT / LLM) ──────────────────────────
    def _on_settings_applied(self):
        # Recargar material del curso y reconstruir cliente LLM + asistente.
        self._course.reload()
        self._llm = LLMClient(self._settings.llm_config())
        self._vision_llm = LLMClient(self._settings.vision_config())
        self._assistant = Assistant(self._llm, self._course, vision_llm=self._vision_llm)
        # Reiniciar STT/micro activos para tomar dispositivo, backend o vocabulario nuevos.
        if self._stt_thread is not None:
            self._restart("loopback")
        if self._mic_thread is not None:
            self._restart("mic")

    # ── Proactividad ─────────────────────────────────────────────────────────────
    def _maybe_proactive(self, text: str):
        if not self._settings.get("proactive_enabled", True):
            return
        if self._proactive_busy or not self._llm.is_configured():
            return
        if (time.time() - self._last_proactive_t) < _PROACTIVE_COOLDOWN_S:
            return
        kind = detector.classify_segment(text)
        if not kind or text == self._last_trigger:
            return
        self._last_proactive_t = time.time()
        self._last_trigger = text
        self._proactive_busy = True

        worker = ProactiveWorker(self._assistant, text, self._buffer.recent_text(), kind)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(self._on_proactive_done)
        worker.done.connect(lambda *_: self._end_proactive(thread, worker))
        worker.failed.connect(lambda *_: self._end_proactive(thread, worker))
        self._proactive_jobs.append((thread, worker))
        thread.start()

    def _on_proactive_done(self, text: str):
        if text.strip():
            self._overlay.show_proactive(text.strip())

    def _end_proactive(self, thread, worker):
        self._proactive_busy = False
        self._proactive_jobs = [(t, w) for (t, w) in self._proactive_jobs if t is not thread]
        self._retire(thread, worker)

    # ── Rescate (manual) y modo focus (auto) ──────────────────────────────────────
    def _on_focus_toggled(self, on: bool):
        self._focus_on = on

    def _on_catchup(self):
        if self._catchup_busy:
            return  # ya hay un rescate en curso → ignorar clics repetidos
        if not self._llm.is_configured():
            self._overlay.show_toast(
                "Configura tu LLM en Configuración (⚙) para usar el rescate.", "warn")
            return
        context = self._buffer.recent_text(seconds=40)
        if not context.strip():
            self._overlay.show_toast(
                "Activa Escuchar primero: aún no hay transcripción.", "warn")
            return
        self._catchup_busy = True
        self._overlay.set_rescue_enabled(False)
        self._spawn_catchup(context, auto=False)

    def _maybe_focus(self, text: str):
        if self._focus_busy or not self._llm.is_configured():
            return
        if (time.time() - self._last_focus_t) < _FOCUS_COOLDOWN_S:
            return
        if text == self._last_focus_trigger:
            return
        self._last_focus_t = time.time()
        self._last_focus_trigger = text
        self._focus_busy = True
        self._spawn_catchup(self._buffer.recent_text(seconds=30), auto=True)

    def _spawn_catchup(self, context, auto):
        worker = CatchupWorker(self._assistant, context, auto)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(lambda t: self._on_catchup_done(t, auto))
        worker.done.connect(lambda *_: self._end_catchup(thread, worker, auto))
        worker.failed.connect(lambda m: None if auto else self._overlay.show_toast(m))
        worker.failed.connect(lambda *_: self._end_catchup(thread, worker, auto))
        self._catchup_jobs.append((thread, worker))
        thread.start()

    def _on_catchup_done(self, text: str, auto: bool):
        text = (text or "").strip()
        if not text:
            return
        # En modo focus: ignorar si el usuario apagó focus mientras tanto o si no hay nada.
        if auto and (not self._focus_on or text.strip('"\'').upper().startswith("NADA")):
            return
        self._overlay.show_catchup(text)

    def _end_catchup(self, thread, worker, auto: bool):
        if auto:
            self._focus_busy = False
        else:
            self._catchup_busy = False
            self._overlay.set_rescue_enabled(True)
        self._catchup_jobs = [(t, w) for (t, w) in self._catchup_jobs if t is not thread]
        self._retire(thread, worker)

    # ── Resumen de fin de clase ──────────────────────────────────────────────────
    def _on_summary(self):
        if self._summary_busy:
            return
        if not self._llm.is_configured():
            self._overlay.show_toast(
                "Configura tu LLM en Configuración (⚙) para generar el resumen.", "warn")
            return
        # Transcripción COMPLETA de la clase: de la sesión abierta, o de la recién
        # cerrada (flujo normal: Detener → oferta → resumen), o del buffer como respaldo.
        transcript = ""
        path = self._session.path if self._session.is_open() else self._last_session_path
        if path:
            transcript = session_store.transcript_text(path)
        else:
            # Respaldo del buffer SOLO si no hay archivo de sesión: si la sesión existe
            # pero está vacía, usar el buffer colaría la transcripción de la clase anterior.
            transcript = self._buffer.recent_text(max_chars=100000)
        if not transcript.strip():
            self._overlay.show_toast(
                "Aún no hay transcripción que resumir. Activa Escuchar primero.", "warn")
            return
        self._summary_busy = True
        self._overlay.set_summary_enabled(False)
        self._overlay.show_summary_loading()   # feedback inmediato: "generando…"
        worker = SummaryWorker(self._assistant, transcript)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(self._on_summary_done)
        worker.failed.connect(lambda m: self._overlay.show_toast(m))
        worker.done.connect(lambda *_: self._end_summary(thread, worker))
        worker.failed.connect(lambda *_: self._end_summary(thread, worker))
        self._summary_jobs.append((thread, worker))
        thread.start()

    def _on_summary_done(self, text: str):
        text = (text or "").strip()
        if not text:
            return
        # Guardar en la sesión abierta o anexar a la recién cerrada (Detener → resumen).
        if self._session.is_open():
            self._session.log_summary(text)
        elif self._last_session_path:
            session_store.append_summary(self._last_session_path, text)
        self._overlay.show_summary_result(text)

    def _end_summary(self, thread, worker):
        self._summary_busy = False
        self._overlay.dismiss_summary_loading()   # éxito o fallo: la tarjeta de carga se va
        self._overlay.set_summary_enabled(True)
        self._summary_jobs = [(t, w) for (t, w) in self._summary_jobs if t is not thread]
        self._retire(thread, worker)

    # ── Diapositivas: captura → explicación automática (visión) ──────────────────
    # Flujo "describe-y-conversa": el proveedor de VISIÓN (Gemini, gratis) describe la
    # diapositiva; esa descripción entra como TEXTO al buffer de la clase, y DeepSeek
    # (solo texto — su API rechaza imágenes, verificado) responde apoyándose en ella.
    def _on_slide_captured(self, pix):
        if self._slide_busy:
            self._overlay.show_toast("Espera: aún estoy analizando la anterior.", "warn")
            return
        if not self._assistant.has_vision():
            self._overlay.show_toast(
                "Para explicar diapositivas configura el proveedor de VISIÓN en ⚙ "
                "(DeepSeek no acepta imágenes; Google Gemini tiene nivel gratuito).", "warn")
            return
        try:
            from class_assistant import slide_utils
            image = slide_utils.qimage_to_jpeg_b64(pix.toImage())
        except Exception as e:  # noqa: BLE001
            self._overlay.show_toast(f"No se pudo procesar la captura: {e}")
            return
        self._slide_busy = True
        self._overlay.add_slide_thumbnail(pix)   # miniatura SOLO si la captura se aceptó
        self._overlay.show_slide_loading()
        worker = SlideWorker(self._assistant, image, self._buffer.recent_text())
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(self._on_slide_done)
        worker.failed.connect(self._on_slide_failed)
        worker.done.connect(lambda *_: self._end_slide(thread, worker))
        worker.failed.connect(lambda *_: self._end_slide(thread, worker))
        self._slide_jobs.append((thread, worker))
        thread.start()

    def _on_slide_done(self, text: str):
        text = (text or "").strip()
        if text:
            self._overlay.show_slide_explanation(text)
            # La descripción se vuelve CONTEXTO de la clase: las siguientes preguntas a
            # DeepSeek la ven por recent_text(), sin adjuntar imágenes a un API de texto.
            self._buffer.add_final(text, speaker="Diapositiva")
            self._log_qa_safe("[Diapositiva capturada]", text)
        else:
            # Sin texto (p. ej. Gemini gastó el presupuesto pensando): avisar en vez de
            # dejar la miniatura sin explicación y en silencio.
            self._overlay.show_toast(
                "El modelo de visión no devolvió explicación. Reintenta o usa un modelo "
                "con más tokens de salida.", "warn")

    def _on_slide_failed(self, msg: str):
        self._overlay.dismiss_slide_loading()
        low = (msg or "").lower()
        if "429" in low or "límite" in low or "limite" in low:
            self._overlay.show_toast(
                "Límite de peticiones de visión: espera ~1 min. Tip: gemini-2.5-flash-lite "
                "admite más peticiones gratis (⚙ → Visión).", "warn")
        elif any(k in low for k in ("image", "imagen", "vision", "multimodal", "422")):
            self._overlay.show_toast(
                "El proveedor de visión rechazó la imagen. Revisa el modelo y la clave "
                "en Configuración (⚙) → Visión.")
        else:
            self._overlay.show_toast(f"Diapositiva: {msg}")

    def _end_slide(self, thread, worker):
        self._slide_busy = False
        self._overlay.dismiss_slide_loading()
        self._slide_jobs = [(t, w) for (t, w) in self._slide_jobs if t is not thread]
        self._retire(thread, worker)

    # ── Generación de términos del curso (autocompletar desde el tema) ────────────
    def _run_term_generation(self, topic, existing, on_done, on_error):
        """Lanza la generación de vocabulario en un hilo y entrega el resultado a los
        callbacks del diálogo (que viven en el hilo de la GUI). Reusa el cementerio."""
        if not self._llm.is_configured():
            on_error("Configura tu LLM (clave de DeepSeek) en ⚙ para autogenerar términos.")
            return
        worker = TermGenWorker(self._assistant, topic, existing)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(on_done)
        worker.failed.connect(on_error)
        worker.done.connect(lambda *_: self._end_termgen(thread, worker))
        worker.failed.connect(lambda *_: self._end_termgen(thread, worker))
        self._termgen_jobs.append((thread, worker))
        thread.start()

    def _end_termgen(self, thread, worker):
        self._termgen_jobs = [(t, w) for (t, w) in self._termgen_jobs if t is not thread]
        self._retire(thread, worker)

    def _on_stop(self):
        """Detener = fin de LA CLASE: corta audio y micro, apaga focus y cierra el
        archivo de sesión. El chat, el historial y el buffer siguen consultables; el
        siguiente Escuchar abre una sesión nueva (guard is_open en _start_listening)."""
        self._want_listening = False
        self._stop_listening()
        self._want_mic = False
        self._mic_paused = False
        self._stop_mic()
        self._overlay.set_mic(False)
        self._focus_on = False
        self._overlay.set_focus(False)
        # Guardar la ruta ANTES de cerrar: el resumen y las preguntas post-clase se
        # anexan a ESTA sesión (append_*), no a una fantasma nueva.
        if self._session.is_open():
            self._last_session_path = self._session.path
        self._session.close()

    def _log_qa_safe(self, question, answer):
        """Registra Q&A en la sesión abierta, o la anexa a la última cerrada (post-clase)."""
        if self._session.is_open():
            self._session.log_qa(question, answer)
        elif self._last_session_path:
            session_store.append_qa(self._last_session_path, question, answer)

    def _on_stt_error(self, msg: str, worker=None):
        if worker is not None and worker is not self._stt_worker:
            return   # error tardío de un worker retirado: no matar la escucha nueva
        self._want_listening = False
        self._overlay.show_toast(f"Audio/STT: {msg}")
        # Pausa (no Detener): la sesión sigue abierta y el usuario decide reanudar o parar.
        self._overlay.set_listening(False)
        self._stop_listening()

    def _stop_listening(self):
        self._retire(self._stt_thread, self._stt_worker)
        self._stt_thread = None
        self._stt_worker = None

    # ── Preguntas a demanda (streaming token a token) ────────────────────────────
    def _on_question(self, text: str, deep: bool = False):
        if not self._llm.is_configured():
            self._overlay.show_toast(
                "Configura tu proveedor y clave de LLM en class_assistant_settings.json", "warn")
            return
        # Una sola respuesta reactiva en streaming a la vez: la UI usa una única burbuja
        # activa, así que dos preguntas simultáneas se mezclarían. Los flujos son cortos.
        if self._answer_streaming:
            self._overlay.show_toast("Espera a que termine la respuesta anterior.", "warn")
            return
        context = self._buffer.recent_text()
        # La diapositiva NO se adjunta como imagen (DeepSeek es solo texto): su
        # descripción ya está en el buffer como contexto (ver _on_slide_done).
        worker = StreamAnswerWorker(self._assistant, text, context,
                                    history=list(self._history), deep=deep)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.started.connect(self._overlay.answer_start)
        worker.chunk.connect(self._overlay.answer_append)
        worker.done.connect(self._overlay.answer_finish)
        worker.done.connect(lambda ans: self._remember(text, ans))
        worker.failed.connect(self._overlay.answer_fail)
        # Limpieza al terminar (éxito o error): libera el candado y retira el hilo.
        worker.done.connect(lambda *_: self._finish_job(thread, worker))
        worker.failed.connect(lambda *_: self._finish_job(thread, worker))
        self._answer_streaming = True
        self._answer_jobs.append((thread, worker))
        thread.start()

    def _remember(self, question, answer):
        """Guarda el turno en la memoria conversacional y recorta por turnos y caracteres."""
        answer = (answer or "").strip()
        if not answer:
            return
        self._log_qa_safe(question, answer)
        self._history.append((question, answer))
        self._history = self._history[-_HISTORY_MAX_TURNS:]
        # Recorte adicional por caracteres: descarta los turnos más antiguos hasta caber.
        total = sum(len(q) + len(a) for q, a in self._history)
        while len(self._history) > 1 and total > _HISTORY_MAX_CHARS:
            q, a = self._history.pop(0)
            total -= len(q) + len(a)

    def _on_new_conversation(self):
        """Vacía la memoria conversacional (no la transcripción de la clase)."""
        self._history = []

    def _finish_job(self, thread, worker):
        self._answer_streaming = False
        self._answer_jobs = [(t, w) for (t, w) in self._answer_jobs if t is not thread]
        self._retire(thread, worker)

    # ── Cierre ───────────────────────────────────────────────────────────────────
    def shutdown(self):
        self._want_listening = False
        self._want_mic = False
        self._session.close()
        self._stop_listening()
        self._stop_mic()
        for thread, worker in (list(self._answer_jobs) + list(self._proactive_jobs)
                               + list(self._catchup_jobs) + list(self._termgen_jobs)
                               + list(self._summary_jobs) + list(self._slide_jobs)):
            self._retire(thread, worker)
        self._answer_jobs = []
        self._proactive_jobs = []
        self._catchup_jobs = []
        self._termgen_jobs = []
        self._slide_jobs = []
        self._summary_jobs = []
        # Esperar (con tope) a que los hilos terminen de verdad, procesando eventos
        # para que se disparen sus `finished` y se vacíe el cementerio.
        deadline = time.time() + 8.0
        while self._graveyard and time.time() < deadline:
            QCoreApplication.processEvents()
            for thread, _w in list(self._graveyard):
                thread.wait(50)
