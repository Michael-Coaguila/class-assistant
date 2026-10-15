"""Workers en QThread del Asistente de clase.

Cada worker vive en su propio hilo y SOLO emite señales; tocar widgets ocurre en
el hilo principal (controller/UI). Los imports pesados (torch/faster-whisper)
son perezosos: solo al empezar a escuchar.

  · TranscribeWorker   — audio_capture → vad → transcriber. Emite `final` y `error`.
  · StreamAnswerWorker — assistant → llm_client (streaming). Emite `started`,
                         `chunk`, `done` y `failed`.
  · Proactive/Catchup/Summary/Slide/TermGen — tareas puntuales contra el LLM.
"""

import collections
import logging
import time

from PyQt5.QtCore import QObject, pyqtSignal

from class_assistant import transcript_filter
from class_assistant.llm_client import AIError

_log = logging.getLogger(__name__)

# Ignora enunciados muy cortos (< 0.4 s): suelen ser ruido/dings que el STT
# convierte en "palabras" inventadas.
_MIN_UTTER_SAMPLES = int(0.4 * 16000)

# Nivel del audio de la clase a partir del cual se considera que "está sonando". Bajo a
# propósito: con 0.01 un participante que habla flojo no contaba y su voz, captada por
# el micro desde los altavoces, se transcribía como si fuera del alumno.
_SYSTEM_ACTIVE_RMS = 0.004
# Un enunciado del micro es SOSPECHOSO de eco si la clase sonó durante al menos esta
# parte de su duración. El controller decide comparando su texto con el del profesor.
_ECHO_OVERLAP_MIN = 0.2
# Un enunciado incluye, además de su audio, el silencio que lo cerró y el margen del VAD.
_UTTER_TAIL_S = 1.0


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
    # Enunciado del MICRO que coincidió con audio de la clase: puede ser el alumno o el
    # profesor sonando por los altavoces. Quien lo reciba decide (decision.is_echo).
    suspect = pyqtSignal(str)
    error = pyqtSignal(str)
    notice = pyqtSignal(str)   # aviso no fatal (p. ej. se quería GPU y se usa CPU)
    flushed = pyqtSignal()     # se atendió un request_flush() (hubiera o no audio)
    device_changed = pyqtSignal(str)   # se pasó al nuevo predeterminado (su nombre)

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
        self._flush_requested = False

    def run(self):  # noqa: C901 — bucle central de captura; se descompondrá al añadirle tests (roadmap fase 2)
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
            if getattr(stt, "fallback_notice", ""):
                self.notice.emit(stt.fallback_notice)

            if not self._running:
                return   # el usuario detuvo mientras cargaba el modelo: no abrir el audio
            self._capture.start()
            # Micro: por cada búfer, si la clase estaba sonando (≈ último minuto).
            activity: collections.deque = collections.deque(maxlen=1500)
            watch_echo = (self._source == "mic" and self._echo_suppress
                          and self._gate is not None)

            def overlap(utt) -> float:
                """Parte de la duración del enunciado en la que sonaba la clase."""
                start = time.time() - len(utt) / 16000 - _UTTER_TAIL_S
                marks = [on for t, on in activity if t >= start]
                return sum(marks) / len(marks) if marks else 0.0

            def transcribe(utt):
                """Filtros previos + STT + limpieza de un enunciado; emite `final`."""
                if len(utt) < _MIN_UTTER_SAMPLES:
                    return
                # Puerta de energía: un enunciado casi-mudo (silencio/ruido de fondo)
                # hace que Whisper alucine ("suscríbete") o entre en bucle. No lo
                # mandamos al STT.
                if (self._min_rms > 0.0
                        and float(np.sqrt(np.mean(utt * utt))) < self._min_rms):
                    return
                # Micro con la clase sonando: puede ser eco del altavoz. Antes se
                # descartaba mirando solo el FINAL del enunciado (se colaba el eco si
                # este acababa tarde, y se perdía la voz del alumno si hablaba a la
                # vez). Ahora se transcribe y se marca como sospechoso: se decide por
                # su texto. Con auriculares no hay eco: mic_echo_suppression=false.
                echo_suspect = watch_echo and overlap(utt) >= _ECHO_OVERLAP_MIN
                text = stt.transcribe(utt)
                if self._clean:
                    text = transcript_filter.clean_transcript(
                        text, echo_phrases=self._echo_phrases)
                if text:
                    (self.suspect if echo_suspect else self.final).emit(text)

            def feed(buf):
                """Un búfer de audio → VAD → los enunciados que cierre, transcritos."""
                if self._gate is not None:
                    if self._source == "loopback":
                        # Marca "la clase está sonando" según la energía del audio.
                        if float(np.sqrt(np.mean(buf * buf))) > _SYSTEM_ACTIVE_RMS:
                            self._gate.mark_system_active()
                    elif watch_echo:
                        activity.append((time.time(), self._gate.system_active()))
                for utt in segmenter.process(buf):
                    if not self._running:
                        break
                    transcribe(utt)

            # Si se escucha el predeterminado de Windows, se le sigue: al conectar unos
            # audífonos a mitad de clase el audio de la clase pasa a ellos, y el
            # dispositivo anterior queda en silencio (antes: minutos sin transcribir).
            watcher = (audio_capture.DefaultDeviceWatcher(self._source)
                       if getattr(self._capture, "uses_default", False) else None)

            def switch_device():
                old = self._capture
                old.stop()
                fresh = audio_capture.AudioCapture(device_index=old._device_index,
                                                   source=self._source)
                for attempt in (1, 2):
                    try:
                        fresh.start()
                        break
                    except Exception:  # noqa: BLE001 — Windows aún preparándolo
                        if attempt == 2:
                            raise
                        time.sleep(1.0)
                self._capture = fresh
                segmenter.reset()   # lo recogido del dispositivo anterior no se mezcla
                self.device_changed.emit(fresh.device_name)

            while self._running:
                if watcher is not None and watcher.changed():
                    switch_device()
                if self._flush_requested:
                    # Rescate: transcribir YA lo que el profesor lleva dicho. Primero el
                    # audio que aún espera en la cola, luego el enunciado a medias.
                    self._flush_requested = False
                    while True:
                        try:
                            feed(self._capture.frames.get_nowait())
                        except Exception:  # noqa: BLE001 — cola vacía
                            break
                    pending = segmenter.flush()
                    if pending is not None:
                        transcribe(pending)
                    self.flushed.emit()
                try:
                    buf = self._capture.frames.get(timeout=0.3)
                except Exception:
                    continue
                feed(buf)
        except Exception as e:
            _log.warning("TranscribeWorker: %s", e)
            self.error.emit(str(e))
        finally:
            if self._capture is not None:
                self._capture.stop()

    def stop(self):
        self._running = False

    def request_flush(self):
        """Pide (desde el hilo de la GUI) transcribir ya el enunciado en curso. El
        bucle lo atiende en su siguiente vuelta (≤ 0,3 s) y emite `flushed`."""
        self._flush_requested = True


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

    def __init__(self, assistant, context, new=None, previous=""):
        """`new` = lo dicho desde el último análisis del modo focus; con él, `context`
        es solo lo anterior y `previous` la última ayuda mostrada. Sin `new` es un
        rescate manual sobre `context`."""
        super().__init__()
        self._assistant = assistant
        self._context = context
        self._new = new
        self._previous = previous

    def run(self):
        try:
            if self._new is not None:
                text = self._assistant.answer_focus(self._context, self._new,
                                                    self._previous)
            else:
                text = self._assistant.answer_catchup(self._context)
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


# ── Worker de clasificación (Etapa 2 del detector) ────────────────────────────────
class ClassifyWorker(QObject):
    """Confirma o descarta un caso DUDOSO de la heurística con el modelo rápido
    (salida de una palabra). Emite (kind, trigger): kind "" = nada relevante."""
    done = pyqtSignal(str, str)
    failed = pyqtSignal(str)

    def __init__(self, assistant, trigger, context):
        super().__init__()
        self._assistant = assistant
        self._trigger = trigger
        self._context = context

    def run(self):
        try:
            kind = self._assistant.classify_snippet(self._trigger, self._context)
            self.done.emit(kind or "", self._trigger)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


# ── Worker de explicación de diapositiva (OCR local + visión) ─────────────────────
class SlideWorker(QObject):
    """Explica una captura de pantalla emitiendo el texto según llega (como el chat):
    lo primero que se lee es la respuesta, sin esperar a que termine de escribirse."""
    chunk = pyqtSignal(str)
    done = pyqtSignal(str, str)   # (explicación completa, texto OCR de la pantalla)
    failed = pyqtSignal(str)

    def __init__(self, assistant, image, context):
        super().__init__()
        self._assistant = assistant
        self._image = image
        self._context = context

    def run(self):
        # OCR local primero (~0,3 s, gratis): mejora la lectura de texto pequeño del
        # modelo de visión y habilita el modo sin visión. Nunca rompe el flujo.
        ocr_text = ""
        try:
            from class_assistant import ocr
            ocr_text = ocr.ocr_image_b64((self._image or {}).get("data", ""))
        except Exception as e:  # noqa: BLE001
            _log.info("OCR de diapositiva falló (se sigue sin él): %s", e)
        parts = []
        try:
            for piece in self._assistant.stream_slide(
                    self._image, self._context, ocr_text=ocr_text):
                parts.append(piece)
                self.chunk.emit(piece)
            self.done.emit("".join(parts).strip(), ocr_text)
        except Exception as e:  # noqa: BLE001
            if parts:
                # Se cortó a medias: mejor conservar lo ya escrito que perderlo.
                self.done.emit("".join(parts).strip(), ocr_text)
            else:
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
