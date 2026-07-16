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
