"""Tests del contexto rodante de la clase (transcript_buffer.py)."""

import time

from class_assistant.transcript_buffer import TranscriptBuffer


def test_add_and_recent_text_labels_speaker():
    b = TranscriptBuffer()
    b.add_final("hola clase", speaker="Prof")
    assert b.recent_text() == "Prof: hola clase"


def test_ignores_empty_lines():
    b = TranscriptBuffer()
    b.add_final("   ", speaker="Prof")
    assert b.recent_text() == ""


def test_recent_text_orders_oldest_first():
    b = TranscriptBuffer()
    b.add_final("uno", speaker="Prof")
    b.add_final("dos", speaker="Prof")
    assert b.recent_text() == "Prof: uno\nProf: dos"


def test_char_cap_keeps_most_recent():
    # Tope "blando": recent_text recorre de lo más nuevo a lo más viejo y para en cuanto
    # el acumulado alcanza el tope (incluyendo la línea que lo cruza). Con tope 6 y líneas
    # de 4 chars, entran las dos más nuevas y la más vieja se descarta.
    b = TranscriptBuffer(max_chars=6)
    b.add_final("aaaa", speaker=None)   # más vieja
    b.add_final("bbbb", speaker=None)
    b.add_final("cccc", speaker=None)   # más nueva
    out = b.recent_text()
    assert "cccc" in out
    assert "aaaa" not in out


def test_seconds_window_filters_old_lines():
    b = TranscriptBuffer()
    b._lines.append((time.time() - 100, "Prof: viejo"))
    b.add_final("nuevo", speaker="Prof")
    assert b.recent_text(seconds=30) == "Prof: nuevo"


def test_clear_empties_buffer():
    b = TranscriptBuffer()
    b.add_final("algo", speaker="Prof")
    b.clear()
    assert b.recent_text() == ""


# ── split_at: lo anterior (contexto) y lo nuevo, para el modo focus ───────────

def _buffer_con_tiempos(*items):
    """Buffer con líneas en instantes fijos: (segundo, texto)."""
    b = TranscriptBuffer()
    b._lines = [(float(t), f"Prof: {text}") for t, text in items]
    return b


def test_split_at_separa_lo_ya_visto_de_lo_nuevo():
    b = _buffer_con_tiempos((100, "uno"), (110, "dos"), (120, "tres"), (130, "cuatro"))
    prior, new = b.split_at(2)
    assert prior == "Prof: uno\nProf: dos"
    assert new == "Prof: tres\nProf: cuatro"


def test_position_marca_el_punto_actual():
    b = TranscriptBuffer()
    b.add_final("antes", speaker="Prof")
    mark = b.position()
    b.add_final("después", speaker="Prof")       # aunque llegue en el mismo instante
    assert b.split_at(mark) == ("Prof: antes", "Prof: después")


def test_split_at_limita_el_contexto_anterior_en_el_tiempo():
    b = _buffer_con_tiempos((10, "muy viejo"), (100, "reciente"), (120, "nuevo"))
    prior, new = b.split_at(2, before_seconds=45)
    assert prior == "Prof: reciente" and new == "Prof: nuevo"


def test_split_at_sin_nada_nuevo():
    b = TranscriptBuffer()
    b.add_final("uno", speaker="Prof")
    assert b.split_at(b.position()) == ("Prof: uno", "")
    assert b.split_at(99)[1] == ""               # una marca pasada de rosca no rompe


def test_recent_said_by_filtra_por_hablante_y_ventana():
    b = TranscriptBuffer()
    now = time.time()
    b._lines = [(now - 120, "Prof: muy viejo"), (now - 10, "Prof: qué es TCP"),
                (now - 8, "Tú: una duda"), (now - 2, "Prof: es un protocolo")]
    assert b.recent_said_by("Prof", 25) == "qué es TCP\nes un protocolo"
    assert b.recent_said_by("Tú", 25) == "una duda"
