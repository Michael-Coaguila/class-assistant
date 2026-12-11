"""Tests de los workers LLM (workers.py) con un Assistant falso.

Los workers son QObject: aquí se llama a run() directamente (sin QThread) y las
señales, con conexión directa en el mismo hilo, se entregan síncronamente. El
fixture qtbot (pytest-qt) garantiza que exista la QApplication.
"""

from class_assistant.llm_client import AIError
from class_assistant.workers import (
    CatchupWorker,
    ProactiveWorker,
    SlideWorker,
    StreamAnswerWorker,
    SummaryWorker,
)


class FakeAssistant:
    def __init__(self, fail=False):
        self._fail = fail

    def _maybe_fail(self):
        if self._fail:
            raise AIError("sin red")

    def stream_reactive(self, question, context, deep=False, history=None, slide=None):
        self._maybe_fail()
        yield "Hola "
        yield "mundo."

    def answer_summary(self, transcript):
        self._maybe_fail()
        return "resumen"

    def answer_catchup(self, context):
        self._maybe_fail()
        return "puntos clave"

    def answer_focus(self, prior, new, previous=""):
        self._maybe_fail()
        return f"focus: {new}"

    def answer_proactive(self, trigger, context, kind):
        self._maybe_fail()
        return "sugerencia"


def _collect(worker):
    """Conecta done/failed (y chunk si existe) a listas y devuelve (done, failed, chunks)."""
    done, failed, chunks = [], [], []
    worker.done.connect(done.append)
    worker.failed.connect(failed.append)
    if hasattr(worker, "chunk"):
        worker.chunk.connect(chunks.append)
    return done, failed, chunks


def test_stream_answer_emite_chunks_y_texto_completo(qtbot):
    w = StreamAnswerWorker(FakeAssistant(), "¿qué es TCP?", "ctx")
    done, failed, chunks = _collect(w)
    w.run()
    assert chunks == ["Hola ", "mundo."]
    assert done == ["Hola mundo."]      # acumulado para el historial conversacional
    assert failed == []


def test_stream_answer_failed_con_mensaje_legible(qtbot):
    w = StreamAnswerWorker(FakeAssistant(fail=True), "q", "ctx")
    done, failed, _ = _collect(w)
    w.run()
    assert failed == ["sin red"]
    assert done == []


def test_summary_worker_done_y_failed(qtbot):
    w = SummaryWorker(FakeAssistant(), "transcripción")
    done, failed, _ = _collect(w)
    w.run()
    assert done == ["resumen"] and failed == []

    w = SummaryWorker(FakeAssistant(fail=True), "transcripción")
    done, failed, _ = _collect(w)
    w.run()
    assert done == [] and failed == ["sin red"]


def test_catchup_worker(qtbot):
    w = CatchupWorker(FakeAssistant(), "ctx")
    done, failed, _ = _collect(w)
    w.run()
    assert done == ["puntos clave"] and failed == []


def test_catchup_worker_en_modo_focus_analiza_lo_nuevo(qtbot):
    w = CatchupWorker(FakeAssistant(), "lo anterior", new="¿qué es TCP?")
    done, failed, _ = _collect(w)
    w.run()
    assert done == ["focus: ¿qué es TCP?"] and failed == []


def test_proactive_worker_failed_no_lanza(qtbot):
    w = ProactiveWorker(FakeAssistant(fail=True), "trigger", "ctx", "pregunta")
    done, failed, _ = _collect(w)
    w.run()                              # la excepción se convierte en señal, no se propaga
    assert done == [] and failed == ["sin red"]


# ── SlideWorker: la captura se responde en streaming ─────────────────────────

class _SlideAssistant:
    def __init__(self, pieces, fail_after=None):
        self._pieces = pieces
        self._fail_after = fail_after
        self.ocr_seen = None

    def stream_slide(self, image, context, ocr_text=""):
        self.ocr_seen = ocr_text
        for n, piece in enumerate(self._pieces):
            if self._fail_after is not None and n >= self._fail_after:
                raise AIError("corte de red")
            yield piece


_CAPTURA = {"type": "image", "media_type": "image/jpeg", "data": ""}


def _slide(worker):
    chunks, done, failed = [], [], []
    worker.chunk.connect(chunks.append)
    worker.done.connect(lambda text, ocr: done.append(text))
    worker.failed.connect(failed.append)
    worker.run()
    return chunks, done, failed


def test_slide_worker_emite_trozos_y_el_texto_completo(qtbot):
    chunks, done, failed = _slide(SlideWorker(
        _SlideAssistant(["La correcta ", "es b)."]), _CAPTURA, "ctx"))
    assert chunks == ["La correcta ", "es b)."]
    assert done == ["La correcta es b)."] and failed == []


def test_slide_worker_que_falla_sin_texto_avisa(qtbot):
    chunks, done, failed = _slide(SlideWorker(
        _SlideAssistant(["x"], fail_after=0), _CAPTURA, "ctx"))
    assert done == [] and failed == ["corte de red"]


def test_slide_worker_cortado_a_medias_conserva_lo_escrito(qtbot):
    chunks, done, failed = _slide(SlideWorker(
        _SlideAssistant(["La correcta ", "es b)."], fail_after=1), _CAPTURA, "ctx"))
    assert done == ["La correcta"] and failed == []


# ── TranscribeWorker (micro): ¿eco de la clase o voz del alumno? ──────────────

def _run_mic(monkeypatch, clase_sonando, echo_suppression=True):
    """Ejecuta el bucle real del worker con captura, VAD y STT falsos: seis búferes
    de micro y un enunciado de 1 s. Devuelve (finales, sospechosos)."""
    import queue

    import numpy as np

    from class_assistant import audio_capture, transcriber, vad, workers

    class _Capture:
        def __init__(self, **kwargs):
            self.frames = queue.Queue()
            for _ in range(6):
                self.frames.put(np.full(800, 0.1, dtype=np.float32))

        def start(self):
            pass

        def stop(self):
            pass

    class _Segmenter:
        def __init__(self, **kwargs):
            self._n = 0

        def process(self, buf):
            self._n += 1
            return [np.full(16000, 0.1, dtype=np.float32)] if self._n == 5 else []

        def flush(self):
            return None

    class _STT:
        fallback_notice = ""

        def transcribe(self, utt):
            return "texto que captó el micrófono"

    monkeypatch.setattr(audio_capture, "AudioCapture", _Capture)
    monkeypatch.setattr(vad, "VoiceSegmenter", _Segmenter)
    monkeypatch.setattr(transcriber, "make_transcriber", lambda settings, vocab="": _STT())
    gate = workers.SpeechGate()
    if clase_sonando:
        gate.mark_system_active(hold=60)
    worker = workers.TranscribeWorker(
        {"mic_echo_suppression": echo_suppression, "stt_min_rms": 0.005,
         "stt_clean_transcript": False}, source="mic", gate=gate)
    finals, suspects = [], []
    worker.final.connect(lambda t: (finals.append(t), worker.stop()))
    worker.suspect.connect(lambda t: (suspects.append(t), worker.stop()))
    worker.run()
    return finals, suspects


def test_micro_con_la_clase_en_silencio_es_voz_del_alumno(qtbot, monkeypatch):
    finals, suspects = _run_mic(monkeypatch, clase_sonando=False)
    assert finals == ["texto que captó el micrófono"] and suspects == []


def test_micro_con_la_clase_sonando_queda_como_sospechoso_de_eco(qtbot, monkeypatch):
    # Antes se descartaba sin transcribir (se perdía al alumno si hablaba a la vez) o,
    # si el enunciado acababa tarde, se colaba el eco como «Tú».
    finals, suspects = _run_mic(monkeypatch, clase_sonando=True)
    assert suspects == ["texto que captó el micrófono"] and finals == []


def test_con_auriculares_el_filtro_apagado_no_marca_nada(qtbot, monkeypatch):
    finals, suspects = _run_mic(monkeypatch, clase_sonando=True, echo_suppression=False)
    assert finals == ["texto que captó el micrófono"] and suspects == []


# ── Seguir el dispositivo predeterminado (cambiar de audífonos a mitad de clase) ──

def test_el_vigia_avisa_una_vez_por_cambio_y_sin_saturar_a_windows():
    from class_assistant.audio_capture import DefaultDeviceWatcher

    class _Reloj:
        t = 0.0

        def __call__(self):
            return self.t

    reloj, actual, consultas = _Reloj(), {"id": "altavoces"}, []

    def probe():
        consultas.append(reloj.t)
        return actual["id"]

    w = DefaultDeviceWatcher("loopback", interval_s=2.0, clock=reloj, probe=probe)
    assert w.changed() is False                     # aún no toca volver a mirar
    actual["id"] = "audifonos"
    reloj.t = 1.0
    assert w.changed() is False and len(consultas) == 1
    reloj.t = 2.5
    assert w.changed() is True                      # conectó los audífonos
    reloj.t = 5.0
    assert w.changed() is False                     # mismo dispositivo: no repite


def test_sin_forma_de_saber_el_dispositivo_no_se_vigila():
    from class_assistant.audio_capture import DefaultDeviceWatcher
    assert DefaultDeviceWatcher("loopback", probe=lambda: None).changed() is False


def test_al_cambiar_el_predeterminado_la_captura_pasa_al_nuevo(qtbot, monkeypatch):
    import queue

    import numpy as np

    from class_assistant import audio_capture, transcriber, vad, workers

    capturas = []

    class _Capture:
        def __init__(self, device_index=None, source="loopback"):
            self._device_index = device_index
            self.uses_default = True
            self.device_name = f"dispositivo {len(capturas) + 1}"
            self.frames = queue.Queue()
            self.frames.put(np.zeros(800, dtype=np.float32))
            self.started = self.stopped = False
            capturas.append(self)

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

    class _Watcher:
        def __init__(self, source):
            self._n = 0

        def changed(self):
            self._n += 1
            return self._n == 2                     # cambia en la 2ª vuelta del bucle

    class _Segmenter:
        resets = 0

        def __init__(self, **kwargs):
            pass

        def process(self, buf):
            return []

        def reset(self):
            _Segmenter.resets += 1

    class _STT:
        fallback_notice = ""

    monkeypatch.setattr(audio_capture, "AudioCapture", _Capture)
    monkeypatch.setattr(audio_capture, "DefaultDeviceWatcher", _Watcher)
    monkeypatch.setattr(vad, "VoiceSegmenter", _Segmenter)
    monkeypatch.setattr(transcriber, "make_transcriber", lambda settings, vocab="": _STT())
    worker = workers.TranscribeWorker({}, source="loopback")
    cambios = []
    worker.device_changed.connect(lambda name: (cambios.append(name), worker.stop()))
    worker.run()
    assert cambios == ["dispositivo 2"]
    assert capturas[0].stopped and capturas[1].started
    assert worker._capture is capturas[1]
    assert _Segmenter.resets == 1


def test_con_un_dispositivo_elegido_a_mano_no_se_sigue_el_predeterminado(qtbot, monkeypatch):
    import queue

    from class_assistant import audio_capture, transcriber, vad, workers

    vigilados = []

    class _Capture:
        def __init__(self, device_index=None, source="loopback"):
            self.uses_default = False                # el usuario eligió uno concreto
            self.frames = queue.Queue()

        def start(self):
            pass

        def stop(self):
            pass

    class _Segmenter:
        def __init__(self, **kwargs):
            pass

        def process(self, buf):
            return []

    monkeypatch.setattr(audio_capture, "AudioCapture", _Capture)
    monkeypatch.setattr(audio_capture, "DefaultDeviceWatcher",
                        lambda source: vigilados.append(source))
    monkeypatch.setattr(vad, "VoiceSegmenter", _Segmenter)
    monkeypatch.setattr(transcriber, "make_transcriber",
                        lambda settings, vocab="": type("S", (), {"fallback_notice": ""})())
    worker = workers.TranscribeWorker({"audio_device_index": 20}, source="loopback")
    worker._running = False                          # una pasada basta
    worker.run()
    assert vigilados == []
