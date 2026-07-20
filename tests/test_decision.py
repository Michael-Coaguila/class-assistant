"""Tests de la lógica de decisión pura extraída del controller (decision.py)."""

from class_assistant.decision import CooldownGate, trim_history


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


# ── CooldownGate ──────────────────────────────────────────────────────────────

def test_gate_dispara_y_respeta_cooldown():
    clk = FakeClock()
    g = CooldownGate(12.0, clock=clk)
    assert g.should_fire("¿qué es TCP?") is True
    clk.t += 5
    assert g.should_fire("¿y UDP?") is False    # dentro del cooldown
    clk.t += 8
    assert g.should_fire("¿y UDP?") is True     # cooldown vencido


def test_gate_no_repite_el_mismo_disparador():
    clk = FakeClock()
    g = CooldownGate(1.0, clock=clk)
    assert g.should_fire("hola") is True
    clk.t += 10
    assert g.should_fire("hola") is False       # mismo texto, aunque venció el cooldown
    clk.t += 10
    assert g.should_fire("otra") is True


def test_gate_busy_no_dispara_ni_consume_estado():
    clk = FakeClock()
    g = CooldownGate(1.0, clock=clk)
    assert g.should_fire("x", busy=True) is False
    # El intento rechazado por busy no marcó cooldown ni recordó el disparador.
    assert g.should_fire("x") is True


# ── trim_history ──────────────────────────────────────────────────────────────

def test_trim_por_turnos():
    h = [(f"q{i}", "a" * 100) for i in range(10)]
    out = trim_history(h, max_turns=6, max_chars=100_000)
    assert len(out) == 6
    assert out[-1] == h[-1]                     # los recientes sobreviven


def test_trim_por_caracteres_descarta_los_antiguos():
    h = [(f"q{i}", "a" * 100) for i in range(10)]
    out = trim_history(h, max_turns=6, max_chars=250)
    assert 1 <= len(out) < 6
    assert out[-1] == h[-1]
    assert sum(len(q) + len(a) for q, a in out) <= 250


def test_trim_conserva_al_menos_el_ultimo_turno():
    h = [("q", "a" * 10_000)]
    assert trim_history(h, 6, 100) == h         # excede el tope, pero no se vacía


def test_trim_no_muta_la_original():
    h = [(f"q{i}", "a") for i in range(10)]
    trim_history(h, 2, 10)
    assert len(h) == 10
