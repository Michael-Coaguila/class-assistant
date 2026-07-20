"""Workers en QThread del Asistente de clase.

Cada worker vive en su propio hilo y SOLO emite señales; tocar widgets ocurre en
el hilo principal (controller/UI). Los imports pesados (torch/faster-whisper)
son perezosos: solo al empezar a escuchar.

  · TranscribeWorker   — audio_capture → vad → transcriber. Emite `final` y `error`.
  · StreamAnswerWorker — assistant → llm_client (streaming). Emite `started`,
                         `chunk`, `done` y `failed`.
  · Proactive/Catchup/Summary/Slide/TermGen — tareas puntuales contra el LLM.
"""

import logging
import time

from PyQt5.QtCore import QObject, pyqtSignal

from class_assistant import transcript_filter
from class_assistant.llm_client import AIError

_log = logging.getLogger(__name__)

# Ignora enunciados muy cortos (< 0.4 s): suelen ser ruido/dings que el STT
# convierte en "palabras" inventadas.
_MIN_UTTER_SAMPLES = int(0.4 * 16000)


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
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, assistant, image, context):
        super().__init__()
        self._assistant = assistant
        self._image = image
        self._context = context

    def run(self):
        # OCR local primero (rápido, gratis): mejora la lectura de texto pequeño del
        # LLM de visión y habilita el modo sin visión. Nunca rompe el flujo.
        ocr_text = ""
        try:
            from class_assistant import ocr
            ocr_text = ocr.ocr_image_b64((self._image or {}).get("data", ""))
        except Exception as e:  # noqa: BLE001
            _log.info("OCR de diapositiva falló (se sigue sin él): %s", e)
        try:
            self.done.emit(self._assistant.explain_slide(
                self._image, self._context, ocr_text=ocr_text) or "")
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
