"""Tests de los workers LLM (workers.py) con un Assistant falso.

Los workers son QObject: aquí se llama a run() directamente (sin QThread) y las
señales, con conexión directa en el mismo hilo, se entregan síncronamente. El
fixture qtbot (pytest-qt) garantiza que exista la QApplication.
"""

from class_assistant.llm_client import AIError
from class_assistant.workers import (
    CatchupWorker,
    ProactiveWorker,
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

    def answer_catchup(self, context, auto=False):
        self._maybe_fail()
        return "puntos clave"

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
    w = CatchupWorker(FakeAssistant(), "ctx", auto=True)
    done, failed, _ = _collect(w)
    w.run()
    assert done == ["puntos clave"] and failed == []


def test_proactive_worker_failed_no_lanza(qtbot):
    w = ProactiveWorker(FakeAssistant(fail=True), "trigger", "ctx", "pregunta")
    done, failed, _ = _collect(w)
    w.run()                              # la excepción se convierte en señal, no se propaga
    assert done == [] and failed == ["sin red"]
