"""Tests de la limpieza anti-alucinación (transcript_filter.py)."""

from class_assistant.transcript_filter import _collapse_repeats, clean_transcript


def test_normal_text_passes_through():
    txt = "La derivada mide la tasa de cambio de una función."
    assert clean_transcript(txt) == txt


def test_collapse_single_word_loop():
    # Una palabra repetida >=4 veces se colapsa a una sola copia.
    assert _collapse_repeats("hola hola hola hola hola") == "hola"


def test_collapse_phrase_loop():
    # Una frase de varias palabras repetida >=3 veces se colapsa.
    out = _collapse_repeats("universidad de la universidad de la universidad de la")
    assert out == "universidad de la"


def test_pure_artifact_is_dropped():
    # Un enunciado que es solo artefacto de YouTube se descarta por completo.
    assert clean_transcript("Suscríbete al canal") == ""
    assert clean_transcript("No olvides suscribirte") == ""


def test_trailing_artifact_stripped_but_speech_kept():
    out = clean_transcript("Entonces la fotosíntesis ocurre en los cloroplastos. Suscríbete al canal")
    assert "fotosíntesis" in out
    assert "suscríbete" not in out.lower()


def test_legit_speech_with_embedded_phrase_kept_intact():
    # "gracias por ver el ejemplo" es habla legítima; no debe descartarse.
    txt = "Muchas gracias por ver el ejemplo en la pizarra."
    assert clean_transcript(txt) == txt


def test_empty_returns_empty():
    assert clean_transcript("") == ""
    assert clean_transcript(None) == ""


# ── Eco del sesgo del STT: descartar el tema/término dicho "solo" ───────────────
_ECHO = ["Redes de Computadoras", "Subnetting y VLSM", "TCP", "máscara de subred",
         "Bases de datos", "análisis"]


def test_echo_topic_alone_is_dropped():
    # El TEMA/curso regurgitado como si el profesor lo dijera → descartar (los conectores
    # como "y"/"de" se ignoran en la comparación).
    assert clean_transcript("Subnetting y VLSM", echo_phrases=_ECHO) == ""
    assert clean_transcript("Redes de Computadoras.", echo_phrases=_ECHO) == ""


def test_echo_single_term_alone_is_dropped():
    assert clean_transcript("TCP", echo_phrases=_ECHO) == ""
    assert clean_transcript("máscara de subred", echo_phrases=_ECHO) == ""


def test_echo_accent_insensitive():
    # Whisper acentúa mal: "analisis" (sin tilde) debe reconocerse como el término "análisis".
    assert clean_transcript("analisis", echo_phrases=_ECHO) == ""
    assert clean_transcript("Análisis.", echo_phrases=_ECHO) == ""


def test_common_component_word_of_compound_term_is_kept():
    # Regresión: una palabra frecuente que es PARTE de un término compuesto NO es eco.
    # "Datos" (de "Bases de datos"), "Redes" (de "Redes de Computadoras"), "subred".
    for w in ("Datos", "Redes", "Computadoras", "subred"):
        assert clean_transcript(w, echo_phrases=_ECHO) == w, w


def test_sentence_mentioning_term_is_kept():
    # Habla real que MENCIONA un término no debe borrarse.
    txt = "El subnetting divide una red grande en subredes más pequeñas."
    assert clean_transcript(txt, echo_phrases=_ECHO) == txt
    txt2 = "Entonces TCP garantiza la entrega ordenada de los paquetes."
    assert clean_transcript(txt2, echo_phrases=_ECHO) == txt2


def test_echo_none_is_backward_compatible():
    # Sin echo_phrases el comportamiento es el de antes (no descarta el tema).
    assert clean_transcript("Subnetting y VLSM") == "Subnetting y VLSM"
