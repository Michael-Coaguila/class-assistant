"""Tests del resumen diferido y de las capturas en el controller, con un Assistant
falso: generar el resumen de una clase guardada (no solo la recién detenida),
ofrecerlo al arrancar y guardar el texto de una captura como contexto.

Usa el overlay y los QThread reales (sin audio ni red). Los datos del usuario se
aíslan apuntando %APPDATA% a un directorio temporal.
"""

import json
import os
from datetime import datetime, timedelta

import pytest

from class_assistant import session_store
from class_assistant.controller import AppController
from class_assistant.settings import Settings
from class_assistant.ui.overlay import AssistantOverlay


class _FakeAssistant:
    def __init__(self):
        self.summarized = []

    def answer_summary(self, transcript):
        self.summarized.append(transcript)
        return "# Repaso\n\nContenido del resumen."


class _LLMConfigurado:
    def is_configured(self):
        return True


def _guardar_clase(tmp_path, name, days_ago, lines=40, summary=False):
    """Sesión guardada en el %APPDATA% temporal, como la dejaría la app."""
    folder = os.path.join(str(tmp_path), "ClassAssistant", "sessions", "Redes")
    os.makedirs(folder, exist_ok=True)
    started = (datetime.now() - timedelta(days=days_ago)).isoformat(timespec="seconds")
    events = [{"type": "meta", "started": started, "topic": name, "course": "Redes"}]
    events += [{"type": "transcript", "speaker": "Prof", "text": f"{name} línea {i}"}
               for i in range(lines)]
    if summary:
        events.append({"type": "summary", "text": "# Viejo"})
    path = os.path.join(folder, f"{name}.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n")
    return path


@pytest.fixture()
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return tmp_path


def _arrancar(qtbot, monkeypatch):
    """Arranca overlay + controller y captura lo que se ofrece y lo que se muestra."""
    settings = Settings()
    overlay = AssistantOverlay(settings)
    qtbot.addWidget(overlay)
    seen = {"offers": [], "results": []}
    monkeypatch.setattr(overlay, "offer_summary", seen["offers"].append)
    monkeypatch.setattr(overlay, "show_summary_result",
                        lambda text, meta=None: seen["results"].append((text, meta)))
    ctl = AppController(overlay, settings)
    fake = _FakeAssistant()
    ctl._assistant = fake
    ctl._llm = _LLMConfigurado()
    return ctl, fake, seen


def _resumenes(path):
    return [e["text"] for e in session_store.read_session(path)["events"]
            if e.get("type") == "summary"]


def test_al_arrancar_se_ofrece_el_resumen_de_la_clase_de_ayer(entorno, qtbot, monkeypatch):
    ayer = _guardar_clase(entorno, "Subnetting", days_ago=1)
    ctl, fake, seen = _arrancar(qtbot, monkeypatch)
    try:
        assert len(seen["offers"]) == 1 and "Subnetting" in seen["offers"][0]
        ctl._on_summary()                         # el usuario pulsa «Crear resumen»
        qtbot.waitUntil(lambda: len(seen["results"]) == 1, timeout=3000)
        assert "Subnetting línea 0" in fake.summarized[0]
        assert _resumenes(ayer) == ["# Repaso\n\nContenido del resumen."]
        text, meta = seen["results"][0]
        assert meta["topic"] == "Subnetting"      # el encabezado es el de ESA clase
    finally:
        ctl.shutdown()


def test_no_se_ofrece_si_la_ultima_clase_ya_tiene_resumen(entorno, qtbot, monkeypatch):
    _guardar_clase(entorno, "Subnetting", days_ago=1, summary=True)
    ctl, _fake, seen = _arrancar(qtbot, monkeypatch)
    try:
        assert seen["offers"] == []
    finally:
        ctl.shutdown()


def test_resumen_de_una_sesion_guardada_cualquiera(entorno, qtbot, monkeypatch):
    # Desde «Sesiones guardadas»: una clase de hace semanas, con otra más reciente.
    vieja = _guardar_clase(entorno, "VLSM", days_ago=30)
    reciente = _guardar_clase(entorno, "OSPF", days_ago=1, summary=True)
    ctl, fake, seen = _arrancar(qtbot, monkeypatch)
    try:
        ctl._on_summary(vieja)
        qtbot.waitUntil(lambda: len(seen["results"]) == 1, timeout=3000)
        assert "VLSM línea 0" in fake.summarized[0]
        assert _resumenes(vieja) == ["# Repaso\n\nContenido del resumen."]
        assert _resumenes(reciente) == ["# Viejo"]          # la otra no se toca
    finally:
        ctl.shutdown()


def test_la_oferta_de_arranque_no_redirige_las_preguntas_de_hoy(entorno, qtbot, monkeypatch):
    # Preguntar algo ANTES de escuchar no debe anexarse a la clase de ayer.
    ayer = _guardar_clase(entorno, "Subnetting", days_ago=1)
    ctl, _fake, _seen = _arrancar(qtbot, monkeypatch)
    try:
        ctl._log_qa_safe("¿una pregunta de hoy?", "respuesta")
        assert [e for e in session_store.read_session(ayer)["events"]
                if e.get("type") == "qa"] == []
    finally:
        ctl.shutdown()


def test_la_captura_guarda_tambien_su_texto_como_contexto(entorno, qtbot, monkeypatch):
    ctl, _fake, _seen = _arrancar(qtbot, monkeypatch)
    try:
        ctl._on_slide_done("La respuesta es la opción b, porque…",
                           "¿Cuál es la máscara de una /26?\n a) 255.255.255.0  b) 255.255.255.192")
        context = ctl._buffer.recent_text()
        assert "Pantalla (texto): ¿Cuál es la máscara de una /26? a) 255.255.255.0" in context
        assert "Diapositiva: La respuesta es la opción b" in context
    finally:
        ctl.shutdown()
