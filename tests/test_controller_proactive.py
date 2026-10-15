"""Tests del flujo proactivo del controller (detector → clasificador → sugerencia)
con un Assistant falso: lo que se decide al llegar cada línea de la transcripción.

Usa el overlay y los QThread reales (sin audio ni red). Los datos del usuario se
aíslan apuntando %APPDATA% a un directorio temporal.
"""

import threading

import pytest

from class_assistant import decision
from class_assistant.controller import AppController
from class_assistant.settings import Settings
from class_assistant.ui.overlay import AssistantOverlay

_PREGUNTA_1 = "¿Cuál es la diferencia entre incidente y problema?"
_PREGUNTA_2 = "¿Quién se vería más beneficiado con esa base?"
_DUDOSA_SI = "a ver entonces cuál sería la diferencia entre capa y nivel"
_DUDOSA_NO = "cómo les decía la semana pasada esto viene en el examen"


class _FakeAssistant:
    """Clasifica y responde sin red. `hold` permite retener una respuesta en vuelo."""

    def __init__(self):
        self.classified = []
        self.answered = []
        self.replies = {}
        self.hold = None   # threading.Event: answer_proactive espera hasta que se active

    def classify_snippet(self, snippet, context=""):
        self.classified.append(snippet)
        return "pregunta" if "diferencia" in snippet else ""

    def answer_proactive(self, trigger, context, kind):
        self.answered.append(trigger)
        if self.hold is not None:
            self.hold.wait(5)
        return self.replies.get(trigger, f"R: {trigger}")


class _LLMConfigurado:
    def is_configured(self):
        return True


@pytest.fixture()
def flujo(qtbot, tmp_path, monkeypatch):
    """(controller, assistant falso, sugerencias mostradas) con la escucha "activa"."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    settings = Settings()
    overlay = AssistantOverlay(settings)
    qtbot.addWidget(overlay)
    ctl = AppController(overlay, settings)
    fake = _FakeAssistant()
    ctl._assistant = fake
    ctl._llm = _LLMConfigurado()
    ctl._want_listening = True
    ctl._proactive_gate = decision.CooldownGate(0.05)   # cooldown corto para el test
    shown = []
    monkeypatch.setattr(overlay, "show_proactive", shown.append)
    yield ctl, fake, shown
    if fake.hold is not None:
        fake.hold.set()
    ctl.shutdown()


def test_pregunta_segura_produce_sugerencia(flujo, qtbot):
    ctl, fake, shown = flujo
    ctl._maybe_proactive(_PREGUNTA_1)
    qtbot.waitUntil(lambda: shown == [f"R: {_PREGUNTA_1}"], timeout=3000)
    assert fake.classified == []                 # señal fuerte: sin pasar por el clasificador


def test_pregunta_que_llega_con_el_asistente_ocupado_no_se_pierde(flujo, qtbot):
    # Antes: la 2ª pregunta se descartaba por "busy" (y por el cooldown).
    ctl, fake, shown = flujo
    fake.hold = threading.Event()
    ctl._maybe_proactive(_PREGUNTA_1)
    qtbot.waitUntil(lambda: fake.answered == [_PREGUNTA_1], timeout=3000)
    ctl._maybe_proactive(_PREGUNTA_2)            # llega mientras se responde la 1ª
    assert ctl._proactive_pending.peek()[0] == _PREGUNTA_2
    fake.hold.set()
    qtbot.waitUntil(lambda: len(shown) == 2, timeout=3000)
    assert shown == [f"R: {_PREGUNTA_1}", f"R: {_PREGUNTA_2}"]


def test_dudoso_confirmado_por_el_clasificador_se_responde(flujo, qtbot):
    ctl, fake, shown = flujo
    ctl._maybe_proactive(_DUDOSA_SI)
    qtbot.waitUntil(lambda: shown == [f"R: {_DUDOSA_SI}"], timeout=3000)
    assert fake.classified == [_DUDOSA_SI]


def test_dudoso_descartado_no_sugiere_ni_gasta_el_turno(flujo, qtbot):
    # Antes: el caso dudoso consumía el cooldown aunque resultara no ser pregunta, y
    # la pregunta real que venía detrás se quedaba sin sugerencia.
    ctl, fake, shown = flujo
    ctl._proactive_gate = decision.CooldownGate(60.0)
    ctl._maybe_proactive(_DUDOSA_NO)
    qtbot.waitUntil(lambda: fake.classified == [_DUDOSA_NO] and not ctl._proactive_busy,
                    timeout=3000)
    assert shown == []
    ctl._maybe_proactive(_PREGUNTA_1)
    qtbot.waitUntil(lambda: shown == [f"R: {_PREGUNTA_1}"], timeout=3000)


def test_respuesta_nada_no_muestra_tarjeta_y_devuelve_el_turno(flujo, qtbot):
    ctl, fake, shown = flujo
    ctl._proactive_gate = decision.CooldownGate(60.0)
    fake.replies[_PREGUNTA_2] = ""               # el modelo contestó NADA
    ctl._maybe_proactive(_PREGUNTA_2)
    qtbot.waitUntil(lambda: fake.answered == [_PREGUNTA_2] and not ctl._proactive_busy,
                    timeout=3000)
    assert shown == []
    ctl._maybe_proactive(_PREGUNTA_1)            # no espera los 60 s
    qtbot.waitUntil(lambda: shown == [f"R: {_PREGUNTA_1}"], timeout=3000)


def test_el_cooldown_retrasa_pero_no_descarta(flujo, qtbot):
    ctl, fake, shown = flujo
    ctl._proactive_gate = decision.CooldownGate(0.4)
    ctl._maybe_proactive(_PREGUNTA_1)
    qtbot.waitUntil(lambda: len(shown) == 1, timeout=3000)
    ctl._maybe_proactive(_PREGUNTA_2)            # dentro del cooldown: espera su turno
    assert len(shown) == 1 and ctl._proactive_pending.peek() is not None
    qtbot.waitUntil(lambda: len(shown) == 2, timeout=3000)


def test_muletilla_no_dispara_nada(flujo, qtbot):
    ctl, fake, shown = flujo
    ctl._maybe_proactive("y eso es la arquitectura dirigida por eventos, ¿ya?")
    qtbot.wait(100)
    assert shown == [] and fake.classified == [] and fake.answered == []


def test_en_pausa_no_se_sugiere(flujo, qtbot):
    ctl, fake, shown = flujo
    ctl._want_listening = False
    ctl._maybe_proactive(_PREGUNTA_1)
    qtbot.wait(100)
    assert shown == [] and fake.answered == []
    assert ctl._proactive_pending.peek() is None
