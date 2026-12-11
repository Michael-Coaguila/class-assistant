"""Tests de la lógica de decisión pura extraída del controller (decision.py)."""

from class_assistant.decision import CandidateSlot, CooldownGate, is_echo, trim_history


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


# ── CooldownGate: cuánto falta y devolver el turno ────────────────────────────

def test_gate_remaining_cuenta_hacia_cero():
    clk = FakeClock()
    g = CooldownGate(8.0, clock=clk)
    assert g.remaining() == 0.0                 # nunca disparó
    g.should_fire("a")
    assert g.remaining() == 8.0
    clk.t += 3
    assert g.remaining() == 5.0
    clk.t += 60
    assert g.remaining() == 0.0


def test_gate_release_devuelve_el_turno():
    # La sugerencia no llegó a mostrarse (el modelo dijo NADA): la siguiente no espera.
    clk = FakeClock()
    g = CooldownGate(8.0, clock=clk)
    g.should_fire("¿no?")
    g.release()
    assert g.remaining() == 0.0
    assert g.should_fire("¿qué es TCP?") is True


# ── CandidateSlot: la pregunta que llega con el asistente ocupado ─────────────

def test_slot_guarda_y_entrega_una_vez():
    slot = CandidateSlot(25.0, clock=FakeClock())
    assert slot.take() is None
    slot.offer("¿qué es TCP?", "pregunta")
    assert slot.peek()[:2] == ("¿qué es TCP?", "pregunta")
    assert slot.take()[:2] == ("¿qué es TCP?", "pregunta")
    assert slot.take() is None


def test_slot_lo_nuevo_reemplaza_a_lo_viejo():
    slot = CandidateSlot(25.0, clock=FakeClock())
    slot.offer("¿qué es TCP?", "pregunta")
    slot.offer("¿y UDP?", "pregunta")
    assert slot.take()[0] == "¿y UDP?"


def test_slot_una_sospecha_no_desplaza_a_una_pregunta_segura():
    slot = CandidateSlot(25.0, clock=FakeClock())
    slot.offer("¿qué es TCP?", "pregunta")
    slot.offer("como les decía", "dudoso")
    slot.offer("esto se llama UDP", "concepto")
    assert slot.take()[:2] == ("¿qué es TCP?", "pregunta")


def test_slot_caduca():
    clk = FakeClock()
    slot = CandidateSlot(25.0, clock=clk)
    slot.offer("¿qué es TCP?", "pregunta")
    clk.t += 26
    assert slot.peek() is None                  # la clase ya siguió: llegaría tarde


def test_slot_una_pregunta_caducada_si_se_reemplaza():
    clk = FakeClock()
    slot = CandidateSlot(25.0, clock=clk)
    slot.offer("¿qué es TCP?", "pregunta")
    clk.t += 26
    slot.offer("cuánto vale", "dudoso")
    assert slot.take()[:2] == ("cuánto vale", "dudoso")


def test_slot_reofrecer_conserva_el_instante_original():
    # Un dudoso que vuelve confirmado de la clasificación no "rejuvenece".
    clk = FakeClock()
    slot = CandidateSlot(25.0, clock=clk)
    clk.t += 20
    slot.offer("cuál es la diferencia", "pregunta", at=clk.t - 20)
    clk.t += 6
    assert slot.peek() is None


# ── is_echo: ¿lo que captó el micro es el profesor sonando por los altavoces? ──

_PROFESOR = ("Entonces la gestión de incidentes busca restaurar el servicio lo antes "
             "posible, mientras que la gestión de problemas investiga la causa raíz.")


def test_el_eco_del_profesor_se_reconoce_aunque_se_transcriba_peor():
    # El micro oye al profesor por el altavoz: mismas palabras, alguna cambiada o perdida.
    assert is_echo("la gestion de incidentes busca restaurar el servicio lo antes posibles",
                   _PROFESOR) is True
    assert is_echo("gestión de problemas investiga la causa", _PROFESOR) is True


def test_lo_que_dice_el_alumno_no_es_eco_aunque_hable_a_la_vez():
    assert is_echo("profesor, una consulta sobre la fecha de entrega del trabajo",
                   _PROFESOR) is False
    # Comparte una palabra del tema, pero la frase es suya.
    assert is_echo("yo creo que el incidente se escala al segundo nivel de soporte",
                   _PROFESOR) is False


def test_sin_nada_del_profesor_no_puede_ser_eco():
    assert is_echo("quería preguntar por la práctica calificada", "") is False


def test_una_muletilla_con_la_clase_sonando_se_da_por_eco():
    # Con menos de dos palabras con contenido no se puede saber de quién es.
    assert is_echo("sí, ya", _PROFESOR) is True
    assert is_echo("bien", _PROFESOR) is True
    assert is_echo("", _PROFESOR) is True
