"""Tests del rescate y del modo focus en el controller, con un Assistant y un
transcriptor falsos: qué transcripción recibe cada uno y cuándo se lanza.

Usa el overlay y los QThread reales (sin audio ni red). Los datos del usuario se
aíslan apuntando %APPDATA% a un directorio temporal.
"""

import threading

import pytest
from PyQt5.QtCore import QObject, pyqtSignal

from class_assistant import decision
from class_assistant.controller import AppController
from class_assistant.settings import Settings
from class_assistant.ui.overlay import AssistantOverlay


class _FakeAssistant:
    def __init__(self):
        self.focus_calls = []      # (anterior, nuevo, ayuda previa)
        self.catchup_calls = []
        self.focus_reply = "NADA"
        self.hold = None           # threading.Event: answer_focus espera hasta activarse

    def answer_focus(self, prior, new, previous=""):
        self.focus_calls.append((prior, new, previous))
        if self.hold is not None:
            self.hold.wait(5)
        return "" if self.focus_reply == "NADA" else self.focus_reply

    def answer_catchup(self, context):
        self.catchup_calls.append(context)
        return "respuesta del rescate"


class _FakeSTT(QObject):
    """Transcriptor falso: registra las peticiones de vaciado."""
    flushed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.flush_requests = 0

    def request_flush(self):
        self.flush_requests += 1

    def stop(self):
        pass


class _LLMConfigurado:
    def is_configured(self):
        return True


@pytest.fixture()
def entorno(qtbot, tmp_path, monkeypatch):
    """(controller, assistant falso, tarjetas de rescate/focus mostradas)."""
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
    ctl._focus_gate = decision.CooldownGate(0.05)
    shown = []
    monkeypatch.setattr(overlay, "show_catchup", shown.append)
    yield ctl, fake, shown
    if fake.hold is not None:
        fake.hold.set()
    ctl.shutdown()


def _dice(ctl, text):
    """El profesor dice algo: llega una línea final de la transcripción."""
    ctl._on_final(text)


# ── Modo focus ────────────────────────────────────────────────────────────────

def test_focus_analiza_solo_lo_dicho_desde_que_se_activa(entorno, qtbot):
    ctl, fake, _shown = entorno
    _dice(ctl, "esto se dijo antes de activar el focus")
    ctl._on_focus_toggled(True)
    _dice(ctl, "alguien sabe qué es una derivada")
    qtbot.waitUntil(lambda: len(fake.focus_calls) == 1, timeout=3000)
    prior, new, _prev = fake.focus_calls[0]
    assert "alguien sabe qué es una derivada" in new
    assert "antes de activar" in prior and "antes de activar" not in new


def test_focus_no_vuelve_a_analizar_lo_ya_visto(entorno, qtbot):
    # Antes cada línea reenviaba los últimos 30 s enteros: la misma pregunta se
    # respondía una y otra vez mientras siguiera en la ventana.
    ctl, fake, _shown = entorno
    ctl._on_focus_toggled(True)
    _dice(ctl, "qué es una derivada")
    qtbot.waitUntil(lambda: len(fake.focus_calls) == 1 and not ctl._focus_busy, timeout=3000)
    qtbot.wait(80)                                   # vence el cooldown
    _dice(ctl, "bueno sigamos con el tema")
    qtbot.waitUntil(lambda: len(fake.focus_calls) == 2, timeout=3000)
    prior, new, _prev = fake.focus_calls[1]
    assert "qué es una derivada" not in new          # ya se analizó
    assert "qué es una derivada" in prior            # ahora es solo contexto
    assert "sigamos con el tema" in new


def test_focus_no_pierde_lo_que_llega_mientras_analiza(entorno, qtbot):
    # El caso que más duele: el profesor pregunta y SE CALLA esperando respuesta. Si
    # esa línea llegó con el focus ocupado, nadie más habla y antes nunca se analizaba.
    ctl, fake, _shown = entorno
    ctl._on_focus_toggled(True)
    fake.hold = threading.Event()
    _dice(ctl, "primera frase")
    qtbot.waitUntil(lambda: len(fake.focus_calls) == 1, timeout=3000)
    _dice(ctl, "y entonces cuál es la diferencia")   # llega con el focus ocupado
    fake.hold.set()
    qtbot.waitUntil(lambda: len(fake.focus_calls) == 2, timeout=3000)
    assert "cuál es la diferencia" in fake.focus_calls[1][1]


def test_focus_muestra_la_ayuda_y_la_recuerda_para_no_repetirla(entorno, qtbot):
    ctl, fake, shown = entorno
    ctl._on_focus_toggled(True)
    fake.focus_reply = "Una derivada es la pendiente de la tangente."
    _dice(ctl, "qué es una derivada")
    qtbot.waitUntil(lambda: shown == ["Una derivada es la pendiente de la tangente."],
                    timeout=3000)
    qtbot.wait(80)
    fake.focus_reply = "NADA"
    _dice(ctl, "a ver, qué es una derivada")          # el profesor insiste
    qtbot.waitUntil(lambda: len(fake.focus_calls) == 2 and not ctl._focus_busy, timeout=3000)
    assert fake.focus_calls[1][2] == "Una derivada es la pendiente de la tangente."
    assert len(shown) == 1                            # y no aparece una segunda tarjeta


def test_focus_apagado_no_analiza(entorno, qtbot):
    ctl, fake, _shown = entorno
    _dice(ctl, "qué es una derivada")
    qtbot.wait(100)
    assert fake.focus_calls == []


# ── Rescate ───────────────────────────────────────────────────────────────────

def test_rescate_espera_a_lo_que_el_profesor_esta_diciendo(entorno, qtbot):
    ctl, fake, shown = entorno
    stt = _FakeSTT()
    ctl._stt_worker = stt
    stt.flushed.connect(lambda: ctl._run_catchup(stt))
    _dice(ctl, "ya vimos el patrón broker")
    ctl._on_catchup()
    assert stt.flush_requests == 1 and fake.catchup_calls == []   # aún espera el vaciado
    _dice(ctl, "a ver cuál es su principal desventaja")           # llega lo que iba diciendo
    stt.flushed.emit()
    qtbot.waitUntil(lambda: shown == ["respuesta del rescate"], timeout=3000)
    assert "cuál es su principal desventaja" in fake.catchup_calls[0]
    ctl._stt_worker = None


def test_el_vaciado_del_rescate_no_dispara_otra_sugerencia(entorno, qtbot, monkeypatch):
    ctl, _fake, _shown = entorno
    stt = _FakeSTT()
    ctl._stt_worker = stt
    proactivas = []
    monkeypatch.setattr(ctl, "_maybe_proactive", proactivas.append)
    ctl._on_catchup()
    _dice(ctl, "¿cuál es su principal desventaja?")   # el rescate ya va a responder esto
    assert proactivas == []
    ctl._catchup_waiting = False
    ctl._catchup_busy = False
    ctl._stt_worker = None


def test_rescate_no_se_queda_colgado_si_el_vaciado_no_llega(entorno, qtbot, monkeypatch):
    import class_assistant.controller as controller_mod
    monkeypatch.setattr(controller_mod, "_CATCHUP_FLUSH_TIMEOUT_MS", 60)
    ctl, fake, shown = entorno
    ctl._stt_worker = _FakeSTT()                       # nunca emite `flushed`
    _dice(ctl, "qué es el patrón broker")
    ctl._on_catchup()
    qtbot.waitUntil(lambda: shown == ["respuesta del rescate"], timeout=3000)
    assert len(fake.catchup_calls) == 1                # y una sola vez
    ctl._stt_worker = None


def test_rescate_en_pausa_responde_al_momento(entorno, qtbot):
    ctl, fake, shown = entorno
    _dice(ctl, "qué es el patrón broker")
    ctl._want_listening = False                        # en pausa: no hay enunciado en curso
    ctl._on_catchup()
    qtbot.waitUntil(lambda: shown == ["respuesta del rescate"], timeout=3000)


def test_rescate_sin_transcripcion_avisa_y_se_libera(entorno, qtbot, monkeypatch):
    ctl, fake, _shown = entorno
    avisos = []
    monkeypatch.setattr(ctl._overlay, "show_toast", lambda m, level="error": avisos.append(m))
    ctl._want_listening = False
    ctl._on_catchup()
    assert fake.catchup_calls == [] and len(avisos) == 1
    assert ctl._catchup_busy is False                  # se puede volver a pulsar


# ── Micrófono: eco del profesor por los altavoces ─────────────────────────────

@pytest.fixture()
def con_micro(entorno, monkeypatch):
    import class_assistant.controller as controller_mod
    monkeypatch.setattr(controller_mod, "_ECHO_CHECK_DELAY_MS", 30)
    ctl, _fake, _shown = entorno
    ctl._want_mic = True
    mias = []
    monkeypatch.setattr(ctl._overlay, "append_transcript_final",
                        lambda text, speaker=None: mias.append((speaker, text)))
    return ctl, mias


def test_el_eco_del_profesor_no_se_anota_como_dicho_por_el_alumno(con_micro, qtbot):
    ctl, mias = con_micro
    _dice(ctl, "la gestión de incidentes busca restaurar el servicio lo antes posible")
    ctl._on_mic_suspect("gestion de incidentes busca restaurar el servicio")
    qtbot.wait(120)
    assert [m for m in mias if m[0] == "Tú"] == []
    assert "Tú:" not in ctl._buffer.recent_text()


def test_lo_que_dice_el_alumno_sobre_la_voz_del_profesor_si_se_anota(con_micro, qtbot):
    ctl, mias = con_micro
    _dice(ctl, "la gestión de incidentes busca restaurar el servicio lo antes posible")
    ctl._on_mic_suspect("profesor una consulta sobre la fecha de entrega")
    qtbot.waitUntil(lambda: ("Tú", "profesor una consulta sobre la fecha de entrega") in mias,
                    timeout=2000)
    assert "Tú: profesor una consulta" in ctl._buffer.recent_text()


def test_el_eco_se_decide_cuando_ya_llego_la_frase_del_profesor(con_micro, qtbot):
    # El micro puede transcribirse ANTES que la frase del profesor: por eso se espera.
    ctl, mias = con_micro
    ctl._on_mic_suspect("gestion de incidentes busca restaurar el servicio")
    _dice(ctl, "la gestión de incidentes busca restaurar el servicio lo antes posible")
    qtbot.wait(120)
    assert [m for m in mias if m[0] == "Tú"] == []
