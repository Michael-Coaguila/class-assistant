"""Tests de la detección heurística de preguntas/conceptos (detector.py)."""

from class_assistant.detector import classify_segment


def test_question_by_punctuation():
    assert classify_segment("¿Qué es una derivada?") == "pregunta"


def test_question_without_marks_by_phrase():
    # Whisper a menudo se come los signos; las frases típicas de aula deben bastar.
    assert classify_segment("a ver quién me dice qué es la fotosíntesis") == "pregunta"


def test_question_by_interrogative_start():
    assert classify_segment("cómo se resuelve esta ecuación") == "pregunta"


def test_concept_introduction():
    assert classify_segment("esto se define como la pendiente de la recta") == "concepto"


def test_plain_statement_is_none():
    assert classify_segment("hoy vamos a continuar con el temario") is None


def test_too_short_is_none():
    assert classify_segment("sí") is None


def test_empty_is_none():
    assert classify_segment("") is None
    assert classify_segment(None) is None
