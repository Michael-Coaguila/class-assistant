"""Tests de la detección heurística de preguntas/conceptos (detector.py)."""

from class_assistant.detector import classify_segment


def test_question_by_punctuation():
    assert classify_segment("¿Qué es una derivada?") == "pregunta"


def test_question_without_marks_by_phrase():
    # Whisper a menudo se come los signos; las frases típicas de aula deben bastar.
    assert classify_segment("a ver quién me dice qué es la fotosíntesis") == "pregunta"


def test_ask_phrase_sigue_siendo_pregunta_segura():
    # "cómo se resuelve" está en las frases de aula: señal FUERTE, sin pasar por el LLM.
    assert classify_segment("cómo se resuelve esta ecuación") == "pregunta"


def test_interrogative_start_is_dudoso():
    # Señal débil: arranque interrogativo sin frase de aula puede ser pregunta o
    # narración ("cuánto les decía…"). El LLM rápido lo confirma (Etapa 2).
    assert classify_segment("cuánto vale la pendiente en ese punto") == "dudoso"


def test_tag_ending_is_dudoso():
    assert classify_segment("esto converge a cero verdad") == "dudoso"


def test_concept_introduction():
    assert classify_segment("esto se define como la pendiente de la recta") == "concepto"


def test_plain_statement_is_none():
    assert classify_segment("hoy vamos a continuar con el temario") is None


def test_too_short_is_none():
    assert classify_segment("sí") is None


def test_empty_is_none():
    assert classify_segment("") is None
    assert classify_segment(None) is None


def test_sin_tildes_tambien_detecta():
    # Whisper a veces omite tildes: la detección no debe depender de ellas.
    assert classify_segment("cuanto vale la pendiente en ese punto") == "dudoso"
    assert classify_segment("alguien sabe que es la fotosintesis") == "pregunta"


# ── Muletillas y logística: llevan "?" pero el profesor no espera respuesta ──
# (en 9 000 líneas de clases reales, un tercio de las líneas con "?" eran solo esto)

def test_muletillas_con_signos_no_disparan():
    for line in ("y eso es la arquitectura dirigida por eventos, ¿ya?",
                 "Entonces el servicio uno le avisa al servicio dos. ¿No?",
                 "¿Por qué? Porque el correo es una herramienta general.",
                 "Ya, listo. ¿Qué pasa?"):
        assert classify_segment(line) is None, line


def test_logistica_no_dispara():
    for line in ("¿Me escuchan bien? ¿Se ve mi pantalla?",
                 "Y esa sería la vista de instalación. ¿Hasta acá alguna pregunta?",
                 "¿Quién va a exponer, José?"):
        assert classify_segment(line) is None, line


def test_pregunta_con_contenido_al_final_es_segura():
    assert classify_segment(
        "Arquitectura de la pizarra, ¿estamos de acuerdo? ¿Conoces algún ejemplo real "
        "donde se aplique Blackboard?") == "pregunta"
    assert classify_segment("¿Quién se vería más beneficiado con esa base?") == "pregunta"


def test_pregunta_que_el_profesor_sigue_respondiendo_es_dudosa():
    # Tras la pregunta siguió hablando: probablemente se contestó él mismo → decide el LLM.
    assert classify_segment(
        "¿Qué es lo que está pasando? Que entre cada llamada hay un tiempo de ejecución, "
        "un consumo.") == "dudoso"


def test_whisper_sin_signo_de_apertura():
    assert classify_segment("y entonces qué propones tú como arquitecto?") == "pregunta"


# ── Sin signos: la pregunta puede no estar al principio del enunciado ────────

def test_relleno_antes_del_interrogativo():
    assert classify_segment("a ver entonces cuál sería la diferencia entre incidente "
                            "y problema") == "dudoso"
    assert classify_segment("bueno, y cómo se calcula el costo total") == "dudoso"


def test_pregunta_en_la_segunda_frase_del_enunciado():
    assert classify_segment("Ya vimos el patrón broker. Cuál es su principal "
                            "desventaja") == "dudoso"


def test_que_relativo_a_mitad_de_frase_no_dispara():
    # "que" como relativo/conjunción dentro de la frase NO es un interrogativo.
    assert classify_segment("eso es lo que impide diagnosticar las causas raíz") is None
    assert classify_segment("si no tiene que soltar rápido el broker es efectivo") is None


def test_imperativos_de_aula():
    assert classify_segment("denme un ejemplo de arquitectura en capas") == "pregunta"
    assert classify_segment("explíquenme la diferencia con el patrón anterior") == "pregunta"
