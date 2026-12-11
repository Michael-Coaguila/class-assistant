"""
controller.py — Orquestador entre la UI y los subsistemas (audio / STT / LLM).

La UI (ui/overlay) solo emite señales y expone métodos de actualización; aquí se
decide qué hacer con ellas y se gestionan los hilos (ver workers.py).

Regla de oro: los workers solo `emit`; tocar widgets ocurre en el hilo principal vía
slots.
"""

import logging
import time

from PyQt5.QtCore import QCoreApplication, QThread, QTimer

from class_assistant import course_context, decision, detector, session_store
from class_assistant.assistant import Assistant
from class_assistant.llm_client import FailoverLLM, LLMClient
from class_assistant.transcript_buffer import TranscriptBuffer
from class_assistant.workers import (
    CatchupWorker,
    ClassifyWorker,
    ProactiveWorker,
    SlideWorker,
    SpeechGate,
    StreamAnswerWorker,
    SummaryWorker,
    TermGenWorker,
    TranscribeWorker,
)

_log = logging.getLogger(__name__)

# Proactividad: como máximo una sugerencia cada N segundos (anti-spam).
_PROACTIVE_COOLDOWN_S = 8.0
# Una pregunta que llega mientras se responde otra (o durante el cooldown) espera su
# turno como máximo esto; pasado ese tiempo la clase ya siguió y se descarta.
_PROACTIVE_PENDING_MAX_S = 25.0

# Modo focus: como máximo un análisis automático cada N segundos.
_FOCUS_COOLDOWN_S = 5.0
# Modo focus: cuánta transcripción anterior acompaña, como contexto, a lo nuevo.
_FOCUS_CONTEXT_S = 45.0
# Modo focus: durante cuánto se le recuerda al modelo su última ayuda, para que no la
# repita si el profesor insiste en la misma pregunta mientras espera respuesta.
_FOCUS_REMEMBER_S = 90.0
# Rescate: cuánto se espera a que se transcriba el enunciado en curso antes de
# responder con lo que haya (holgado para una GPU; en CPU puede no llegar a tiempo).
_CATCHUP_FLUSH_TIMEOUT_MS = 3000

# Memoria conversacional: cuántos pares (pregunta, respuesta) recientes se reenvían al LLM
# para dar continuidad a las preguntas de seguimiento ("¿y por qué?"). Más turnos = más
# contexto pero más tokens; se recorta también por caracteres para acotar el coste.
_HISTORY_MAX_TURNS = 6
_HISTORY_MAX_CHARS = 4000

# Eco en el micrófono: un enunciado sospechoso espera este tiempo a que termine de
# transcribirse lo que decía el profesor, y se compara con lo que dijo en esta ventana.
_ECHO_CHECK_DELAY_MS = 1500
_ECHO_WINDOW_S = 25.0

# Texto literal (OCR) de una captura que se guarda como contexto de la clase.
_SLIDE_OCR_CONTEXT_CHARS = 1200

# Resumen diferido: al arrancar se ofrece resumir la última clase si quedó sin resumen,
# siempre que sea reciente y tenga contenido (no una prueba de dos frases).
_PENDING_SUMMARY_MAX_DAYS = 7
_PENDING_SUMMARY_MIN_LINES = 20


class AppController:
    def __init__(self, overlay, settings):
        self._overlay = overlay
        self._settings = settings
        self._buffer = TranscriptBuffer()
        self._session = session_store.SessionStore(    # guarda transcripción + Q&A por clase
            enabled=bool(settings.get("sessions_enabled", True)))
        self._course = course_context.CourseContext(settings)
        self._build_assistant()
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
        self._proactive_gate = decision.CooldownGate(_PROACTIVE_COOLDOWN_S)
        self._proactive_pending = decision.CandidateSlot(_PROACTIVE_PENDING_MAX_S)
        self._proactive_timer_armed = False
        self._catchup_jobs = []
        self._catchup_busy = False    # rescate manual en curso (anti-spam de clics)
        self._catchup_waiting = False  # rescate esperando el enunciado en curso
        self._termgen_jobs = []       # generación de términos del curso (autocompletar)
        self._summary_jobs = []       # resumen de fin de clase
        self._summary_busy = False
        self._summary_target = None   # archivo de sesión del resumen en curso
        self._pending_summary_path = None   # clase de otro día ofrecida al arrancar
        self._focus_on = False
        self._focus_busy = False
        self._focus_gate = decision.CooldownGate(_FOCUS_COOLDOWN_S)
        self._focus_pending = False   # hay líneas nuevas que el focus aún no analizó
        self._focus_seen = 0          # hasta qué línea de la transcripción ya miró
        self._focus_timer_armed = False
        self._focus_last = ("", 0.0)  # (última ayuda mostrada por el focus, instante)
        self._bg_error_shown = set()  # avisos de fallos en 2º plano ya mostrados (anti-spam)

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
        overlay.session_summary_requested.connect(self._on_summary)
        self._warn_legacy_truncated_docs()
        self._offer_pending_summary()

    def _build_assistant(self):
        """(Re)crea los clientes LLM y el asistente desde la configuración actual.
        `material_context_chars` (0 = automático) fija cuánto material del curso se
        manda por petición; «Priorizar mis documentos» se lee en cada respuesta, así
        el interruptor del menú surte efecto sin reconstruir nada."""
        self._llm = LLMClient(self._settings.llm_config())
        self._vision_llm = LLMClient(self._settings.vision_config())
        # El proveedor de visión (Gemini) hace también de RESPALDO del principal: si
        # este cae a mitad de clase, las respuestas siguen llegando (ver FailoverLLM).
        self._answer_llm = FailoverLLM(self._llm, self._vision_llm)
        self._failovers_seen = 0
        self._assistant = Assistant(
            self._answer_llm, self._course, vision_llm=self._vision_llm,
            material_budget=int(self._settings.get("material_context_chars", 0) or 0) or None,
            docs_first=lambda: bool(self._settings.get("docs_priority", True)))

    def _warn_legacy_truncated_docs(self):
        """Versiones anteriores guardaban solo los primeros 20 000 caracteres de cada
        documento. Lo que falta no se puede recuperar sin el archivo original."""
        names = self._course.legacy_truncated_docs()
        if names:
            self._overlay.show_toast(
                "Estos documentos se guardaron recortados por una versión anterior "
                "(solo su principio): " + ", ".join(names) + ". Vuelve a adjuntarlos en "
                "«Contexto de la clase» para que el asistente los lea completos.", "warn")

    # ── Gestión de hilos (sin bloquear; vivos hasta que terminen) ────────────────
    def _retire(self, thread, worker):
        """Detiene un worker SIN bloquear la GUI. Conserva la referencia (cementerio)
        hasta que el hilo emita `finished`, para que Qt no destruya un QThread mientras
        sigue corriendo ('QThread: Destroyed while thread is still running')."""
        if thread is None:
            return
        self._notify_failover()
        if worker is not None and hasattr(worker, "stop"):
            worker.stop()
        self._graveyard.append((thread, worker))
        thread.finished.connect(lambda: self._reap(thread, worker))
        thread.quit()

    def _notify_failover(self):
        """Si alguna respuesta tuvo que darla el proveedor de respaldo, avisarlo una vez
        (se llama al terminar cada tarea, ya en el hilo de la GUI)."""
        llm = getattr(self, "_answer_llm", None)
        if llm is None or llm.failovers <= self._failovers_seen:
            return
        if self._failovers_seen == 0:
            self._overlay.show_toast(
                "Tu proveedor de IA principal no responde (caído o saturado). Mientras "
                "tanto respondo con el de respaldo (el de Visión en ⚙).", "warn")
        self._failovers_seen = llm.failovers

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
        w.flushed.connect(lambda w=w: self._run_catchup(w))
        w.device_changed.connect(lambda name: self._overlay.show_toast(
            f"Cambió tu salida de audio: ahora escucho «{name}».", "warn"))
        # Degradación visible: si se quería GPU y se acabó en CPU, se dice (una vez).
        w.notice.connect(lambda m: self._notify_bg_error("stt", f"Transcripción: {m}"))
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
        if self._catchup_waiting:
            return   # es el vaciado que pidió el rescate: él mismo responderá
        if self._focus_on:
            self._maybe_focus()          # modo focus: la IA vigila todo (pausa la heurística)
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
        w.suspect.connect(lambda t, w=w: self._on_mic_suspect(t, w))
        w.device_changed.connect(lambda name: self._overlay.show_toast(
            f"Cambió tu micrófono: ahora uso «{name}».", "warn"))
        w.error.connect(lambda m, w=w: self._on_mic_error(m, w))
        self._mic_thread.start()

    def _on_mic_suspect(self, text: str, worker=None):
        """El micro captó algo MIENTRAS sonaba la clase: ¿eras tú o el profesor por los
        altavoces? Se espera un momento (la frase del profesor puede estar aún
        transcribiéndose) y se compara con lo que él dijo."""
        QTimer.singleShot(_ECHO_CHECK_DELAY_MS,
                          lambda: self._resolve_mic_suspect(text, worker))

    def _resolve_mic_suspect(self, text: str, worker=None):
        professor = self._buffer.recent_said_by("Prof", _ECHO_WINDOW_S)
        if decision.is_echo(text, professor):
            _log.info("Micrófono: enunciado descartado por ser eco de la clase.")
            return
        self._on_mic_final(text, worker)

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
        self._session.set_enabled(bool(self._settings.get("sessions_enabled", True)))
        self._course.reload()
        self._build_assistant()
        # Reiniciar STT/micro activos para tomar dispositivo, backend o vocabulario nuevos.
        if self._stt_thread is not None:
            self._restart("loopback")
        if self._mic_thread is not None:
            self._restart("mic")

    # ── Proactividad ─────────────────────────────────────────────────────────────
    def _notify_bg_error(self, key: str, msg: str):
        """Aviso de fallo de una tarea en SEGUNDO plano (proactivo/focus): visible,
        pero una sola vez por tipo y sesión — con la red caída cada enunciado
        fallaría y el toast se volvería spam."""
        if key in self._bg_error_shown:
            return
        self._bg_error_shown.add(key)
        self._overlay.show_toast(msg, "warn")

    def _maybe_proactive(self, text: str):
        if not self._settings.get("proactive_enabled", True):
            return
        if not self._llm.is_configured():
            return
        kind = detector.classify_segment(text)
        if kind:
            self._proactive_pending.offer(text, kind)
        self._pump_proactive()

    def _pump_proactive(self):
        """Atiende al candidato en espera si se puede. Se llama al llegar cada línea,
        al terminar una clasificación o una sugerencia y al vencer el cooldown: así una
        pregunta que llega con el asistente ocupado espera su turno en vez de perderse."""
        if self._proactive_busy:
            return
        if not self._want_listening:
            self._proactive_pending.clear()   # la clase se pausó: no sugerir en frío
            return
        item = self._proactive_pending.peek()
        if item is None:
            return
        text, kind, at = item
        if kind == "dudoso":
            # Etapa 2: el modelo rápido confirma antes de sugerir. Clasificar no
            # muestra nada, así que NO consume el cooldown (antes un caso dudoso que
            # resultaba no ser pregunta bloqueaba 12 s a la pregunta real siguiente).
            self._proactive_pending.take()
            self._proactive_busy = True
            self._spawn_classify(text, at)
            return
        wait = self._proactive_gate.remaining()
        if wait > 0:
            if not self._proactive_timer_armed:
                self._proactive_timer_armed = True
                QTimer.singleShot(int(wait * 1000) + 50, self._on_proactive_timer)
            return
        self._proactive_pending.take()
        if not self._proactive_gate.should_fire(text):
            return   # mismo disparador que la última sugerencia
        self._proactive_busy = True
        self._spawn_proactive(text, kind)

    def _on_proactive_timer(self):
        self._proactive_timer_armed = False
        self._pump_proactive()

    def _spawn_classify(self, text, at):
        worker = ClassifyWorker(self._assistant, text, self._buffer.recent_text(seconds=30))
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(lambda kind, trigger: self._on_classified(kind, trigger, at))
        worker.done.connect(lambda *_: self._end_job_only(thread, worker))
        worker.failed.connect(self._on_classify_failed)
        worker.failed.connect(lambda *_: self._end_job_only(thread, worker))
        self._proactive_jobs.append((thread, worker))
        thread.start()

    def _on_classified(self, kind: str, trigger: str, at: float):
        self._proactive_busy = False
        if kind:
            # Confirmado: vuelve al hueco con su instante ORIGINAL (no rejuvenece) y,
            # si entretanto llegó una pregunta segura más nueva, esa tiene prioridad.
            self._proactive_pending.offer(trigger, kind, at=at)
        self._pump_proactive()

    def _on_classify_failed(self, msg: str):
        self._proactive_busy = False
        self._notify_bg_error("proactive", f"Sugerencias: {msg}")
        self._pump_proactive()

    def _end_job_only(self, thread, worker):
        """Retira un hilo auxiliar sin tocar el candado busy (lo gestiona el flujo)."""
        self._proactive_jobs = [(t, w) for (t, w) in self._proactive_jobs if t is not thread]
        self._retire(thread, worker)

    def _spawn_proactive(self, text, kind):
        worker = ProactiveWorker(self._assistant, text, self._buffer.recent_text(), kind)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(self._on_proactive_done)
        worker.done.connect(lambda *_: self._end_proactive(thread, worker))
        worker.failed.connect(lambda m: self._notify_bg_error("proactive", f"Sugerencias: {m}"))
        worker.failed.connect(lambda *_: self._end_proactive(thread, worker))
        self._proactive_jobs.append((thread, worker))
        thread.start()

    def _on_proactive_done(self, text: str):
        if text.strip():
            self._overlay.show_proactive(text.strip())
        else:
            # El modelo juzgó que no había nada que responder: no se mostró nada, así
            # que el turno se devuelve y la siguiente pregunta no espera.
            self._proactive_gate.release()

    def _end_proactive(self, thread, worker):
        self._proactive_busy = False
        self._proactive_jobs = [(t, w) for (t, w) in self._proactive_jobs if t is not thread]
        self._retire(thread, worker)
        self._pump_proactive()   # ¿llegó otra pregunta mientras se respondía esta?

    # ── Rescate (manual) y modo focus (auto) ──────────────────────────────────────
    def _on_focus_toggled(self, on: bool):
        self._focus_on = on
        if on:
            # Vigila desde AHORA: lo dicho antes de activarlo es contexto, no pendiente.
            self._focus_seen = self._buffer.position()
            self._focus_pending = False

    def _on_catchup(self):
        """Rescate: responde lo último que planteó el profesor. La transcripción avanza
        por enunciados (se cierran con una pausa), así que lo que está diciendo AHORA
        aún no es texto: se pide al transcriptor que vacíe ese enunciado a medias y se
        responde cuando llega (o a los 3 s, con lo que haya)."""
        if self._catchup_busy:
            return  # ya hay un rescate en curso → ignorar clics repetidos
        if not self._llm.is_configured():
            self._overlay.show_toast(
                "Configura tu LLM en Configuración (⚙) para usar el rescate.", "warn")
            return
        self._catchup_busy = True
        self._catchup_waiting = True
        self._overlay.set_rescue_enabled(False)
        worker = self._stt_worker
        if worker is not None and self._want_listening:
            worker.request_flush()
            QTimer.singleShot(_CATCHUP_FLUSH_TIMEOUT_MS, self._run_catchup)
        else:
            self._run_catchup()   # en pausa o detenido: no hay enunciado en curso

    def _run_catchup(self, worker=None):
        """Lanza el rescate pendiente. Llega por `flushed` del transcriptor, por el
        temporizador de espera o directo; solo el primero en llegar lo lanza."""
        if not self._catchup_waiting:
            return
        if worker is not None and worker is not self._stt_worker:
            return   # vaciado tardío de un transcriptor ya retirado
        self._catchup_waiting = False
        context = self._buffer.recent_text(seconds=40)
        if not context.strip():
            self._catchup_busy = False
            self._overlay.set_rescue_enabled(True)
            self._overlay.show_toast(
                "Activa Escuchar primero: aún no hay transcripción.", "warn")
            return
        self._spawn_catchup(context, auto=False)

    def _maybe_focus(self):
        self._focus_pending = True
        self._pump_focus()

    def _pump_focus(self):
        """Analiza lo NUEVO desde el último análisis, si se puede. Se llama con cada
        línea, al terminar un análisis y al vencer el cooldown: una pregunta que llega
        con el focus ocupado (y tras la que el profesor se calla esperando respuesta)
        se atiende en cuanto queda libre, en vez de esperar a que alguien vuelva a hablar."""
        if not (self._focus_on and self._focus_pending) or self._focus_busy:
            return
        if not self._want_listening:
            self._focus_pending = False
            return
        if not self._llm.is_configured():
            return
        wait = self._focus_gate.remaining()
        if wait > 0:
            if not self._focus_timer_armed:
                self._focus_timer_armed = True
                QTimer.singleShot(int(wait * 1000) + 50, self._on_focus_timer)
            return
        prior, new = self._buffer.split_at(self._focus_seen, _FOCUS_CONTEXT_S)
        self._focus_pending = False
        if not new.strip() or not self._focus_gate.should_fire(new):
            return
        self._focus_seen = self._buffer.position()
        self._focus_busy = True
        last, at = self._focus_last
        recent = last if (time.time() - at) <= _FOCUS_REMEMBER_S else ""
        self._spawn_catchup(prior, auto=True, new=new, previous=recent)

    def _on_focus_timer(self):
        self._focus_timer_armed = False
        self._pump_focus()

    def _spawn_catchup(self, context, auto, new=None, previous=""):
        worker = CatchupWorker(self._assistant, context, new=new, previous=previous)
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(lambda t: self._on_catchup_done(t, auto))
        worker.done.connect(lambda *_: self._end_catchup(thread, worker, auto))
        worker.failed.connect(lambda m: (self._notify_bg_error("focus", f"Modo focus: {m}")
                                         if auto else self._overlay.show_toast(m)))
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
        if auto:
            self._focus_last = (text, time.time())
        self._overlay.show_catchup(text)

    def _end_catchup(self, thread, worker, auto: bool):
        if auto:
            self._focus_busy = False
        else:
            self._catchup_busy = False
            self._overlay.set_rescue_enabled(True)
        self._catchup_jobs = [(t, w) for (t, w) in self._catchup_jobs if t is not thread]
        self._retire(thread, worker)
        if auto:
            self._pump_focus()   # ¿llegó algo mientras se analizaba?

    # ── Resumen de fin de clase ──────────────────────────────────────────────────
    def _offer_pending_summary(self):
        """Al arrancar: si la última clase quedó sin resumen (se detuvo y se cerró la
        app, o el resumen falló), se ofrece generarlo ahora. Así «Detener» puede ser
        lo último que se haga al terminar una clase."""
        if not self._settings.get("sessions_enabled", True):
            return
        pending = session_store.latest_without_summary(
            _PENDING_SUMMARY_MAX_DAYS, _PENDING_SUMMARY_MIN_LINES)
        if pending is None:
            return
        # Atributo propio y NO _last_session_path: ese es "la clase recién cerrada",
        # a la que se anexan las preguntas post-clase; usarlo aquí colaría en la clase
        # de ayer lo que se pregunte hoy antes de escuchar.
        self._pending_summary_path = pending["path"]
        label = pending["topic"] or pending["course"] or "sin tema"
        day = (pending["started"] or "")[:10]
        self._overlay.offer_summary(
            f"Tu última clase ({label}, {day}) quedó sin resumen. ¿Lo genero ahora?")

    def _on_summary(self, path=None):
        """Genera el resumen. `path` = una sesión guardada concreta (desde «Sesiones
        guardadas»); sin él, la clase en curso o la última cerrada."""
        if self._summary_busy:
            self._overlay.show_toast("Ya hay un resumen generándose.", "warn")
            return
        if not self._llm.is_configured():
            self._overlay.show_toast(
                "Configura tu LLM en Configuración (⚙) para generar el resumen.", "warn")
            return
        # Transcripción COMPLETA de la clase: de la sesión pedida, de la abierta, o de
        # la última cerrada (Detener → oferta → resumen), o del buffer como respaldo.
        transcript = ""
        if not path:
            path = (self._session.path if self._session.is_open()
                    else self._last_session_path or self._pending_summary_path)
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
        self._summary_target = path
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
        # Se guarda en la sesión DE LA QUE SALIÓ (puede no ser la abierta: el resumen de
        # ayer generado mientras hoy ya se está escuchando otra clase).
        target, meta = self._summary_target, None
        if target and not (self._session.is_open() and self._session.path == target):
            session_store.append_summary(target, text)
            meta = session_store.read_session(target)["meta"]
        elif self._session.is_open():
            self._session.log_summary(text)
        self._overlay.show_summary_result(text, meta)

    def _end_summary(self, thread, worker):
        self._summary_busy = False
        self._overlay.dismiss_summary_loading()   # éxito o fallo: la tarjeta de carga se va
        self._overlay.set_summary_enabled(True)
        self._summary_jobs = [(t, w) for (t, w) in self._summary_jobs if t is not thread]
        self._retire(thread, worker)

    # ── Capturas: pantalla → respuesta inmediata (visión) ────────────────────────
    # El modelo que vea la captura (el LLM principal si admite imágenes; si no, el
    # proveedor de visión) responde en streaming. La respuesta y el texto de la pantalla
    # entran además al buffer de la clase, para poder seguir preguntando en el chat.
    def _on_slide_captured(self, pix):
        if self._slide_busy:
            self._overlay.show_toast("Espera: aún estoy analizando la anterior.", "warn")
            return
        if not self._assistant.has_vision():
            # Sin proveedor de visión aún se puede: el OCR local de Windows lee el
            # texto de la diapositiva y el LLM de texto la explica con él.
            from class_assistant import ocr
            if not ocr.is_available():
                self._overlay.show_toast(
                    "Para explicar capturas configura en ⚙ un modelo que vea imágenes "
                    "(DeepSeek-Flash o Google Gemini, que tiene nivel gratuito).",
                    "warn")
                return
            if not self._llm.is_configured():
                self._overlay.show_toast(
                    "Configura tu LLM en Configuración (⚙) para explicar diapositivas.",
                    "warn")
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
        worker.chunk.connect(self._overlay.slide_stream_append)
        worker.done.connect(self._on_slide_done)
        worker.failed.connect(self._on_slide_failed)
        worker.done.connect(lambda *_: self._end_slide(thread, worker))
        worker.failed.connect(lambda *_: self._end_slide(thread, worker))
        self._slide_jobs.append((thread, worker))
        thread.start()

    def _on_slide_done(self, text: str, ocr_text: str = ""):
        text = (text or "").strip()
        if text:
            self._overlay.show_slide_explanation(text)
            # La pantalla se vuelve CONTEXTO de la clase: las siguientes preguntas a
            # DeepSeek la ven por recent_text(), sin adjuntar imágenes a un API de texto.
            # Va también su texto literal (OCR): la explicación ya no lo transcribe, y
            # sin él un «¿y la opción b?» posterior no tendría de dónde responder.
            ocr_text = " ".join((ocr_text or "").split())[:_SLIDE_OCR_CONTEXT_CHARS]
            if ocr_text:
                self._buffer.add_final(ocr_text, speaker="Pantalla (texto)")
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
                "Límite de peticiones del modelo de visión: espera ~1 min y repite la "
                "captura.", "warn")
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
        # La captura NO se vuelve a adjuntar como imagen en cada pregunta: su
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
        self._history = decision.trim_history(
            self._history, _HISTORY_MAX_TURNS, _HISTORY_MAX_CHARS)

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
