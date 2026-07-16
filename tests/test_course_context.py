"""Tests de las salidas de STT de CourseContext: hotwords (sin eco) y echo_phrases."""

from class_assistant.course_context import CourseContext


def _ctx(folder="", topic="", terms=""):
    settings = {"course_folder": folder, "course_topic": topic, "course_terms": terms}
    return CourseContext(settings)


def test_stt_hotwords_are_terms_only_no_topic():
    # hotwords = SOLO los términos; el tema NO va (evita que se regurgite como habla).
    c = _ctx(folder="Redes", topic="Subnetting y VLSM", terms="TCP, VLSM, subnetting")
    assert c.stt_hotwords() == "TCP, VLSM, subnetting"
    assert "Subnetting y VLSM" not in c.stt_hotwords()


def test_stt_hotwords_empty_when_no_terms():
    assert _ctx(topic="Solo tema").stt_hotwords() == ""


def test_echo_phrases_include_folder_topic_and_each_term():
    c = _ctx(folder="Redes", topic="Subnetting", terms="TCP, VLSM")
    assert c.echo_phrases() == ["Redes", "Subnetting", "TCP", "VLSM"]


def test_echo_phrases_skips_empty_fields():
    c = _ctx(folder="", topic="Subnetting", terms=" , VLSM ,")
    assert c.echo_phrases() == ["Subnetting", "VLSM"]      # sin vacíos, recortado
