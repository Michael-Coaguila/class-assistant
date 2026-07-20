"""Tests del armado de mensajes y el parseo de términos (assistant.py).

No se llama al LLM: se pasa `llm_client=None` y se prueban solo las piezas puras
(_build_messages, _parse_terms), que no tocan la red.
"""

from class_assistant.assistant import Assistant


def _mk():
    return Assistant(llm_client=None, course=None)


def test_build_messages_single_turn_has_only_current_question():
    a = _mk()
    msgs = a._build_messages("¿Qué es X?", "Prof: hablamos de X", history=None)
    assert len(msgs) == 1
    assert msgs[0]["role"] == "user"
    assert "¿Qué es X?" in msgs[0]["content"]
    assert "Prof: hablamos de X" in msgs[0]["content"]


def test_build_messages_includes_history_as_raw_turns():
    a = _mk()
    history = [("¿Qué es una derivada?", "La tasa de cambio."),
               ("¿Y la integral?", "El área bajo la curva.")]
    msgs = a._build_messages("¿Y por qué?", "contexto", history=history)
    roles = [m["role"] for m in msgs]
    assert roles == ["user", "assistant", "user", "assistant", "user"]
    # Los turnos viejos van EN CRUDO (sin el bloque de contexto de clase), solo el actual
    # reinyecta el contexto reciente.
    assert msgs[0]["content"] == "¿Qué es una derivada?"
    assert msgs[1]["content"] == "La tasa de cambio."
    assert "contexto" in msgs[-1]["content"]


def test_build_messages_skips_empty_history_entries():
    a = _mk()
    history = [("", "respuesta huérfana"), ("pregunta", "")]
    msgs = a._build_messages("actual", "ctx", history=history)
    # Entradas vacías no deben producir mensajes con content vacío.
    assert all(m["content"] for m in msgs)


def test_parse_terms_splits_and_dedupes():
    out = Assistant._parse_terms("TCP/IP, Scrum, scrum, Kubernetes\nITIL")
    assert "TCP/IP" in out and "Scrum" in out and "Kubernetes" in out and "ITIL" in out
    # 'scrum' duplicado (case-insensitive) no se repite.
    assert sum(1 for t in out if t.lower() == "scrum") == 1


def test_parse_terms_strips_bullets_and_numbering():
    out = Assistant._parse_terms("1. Redes\n- Routers\n• Switches")
    assert out == ["Redes", "Routers", "Switches"]


def test_parse_terms_empty():
    assert Assistant._parse_terms("") == []
    assert Assistant._parse_terms(None) == []


# ── Diapositivas: el turno actual va multimodal, el historial queda en texto ─────
_SLIDE = {"type": "image", "media_type": "image/jpeg", "data": "QUJD"}


def test_build_messages_with_slide_makes_only_last_turn_multimodal():
    a = _mk()
    history = [("pregunta vieja", "respuesta vieja")]
    msgs = a._build_messages("¿qué dice la diapositiva?", "ctx", history=history,
                             slide=_SLIDE)
    assert isinstance(msgs[0]["content"], str)      # historial en texto puro
    assert isinstance(msgs[1]["content"], str)
    last = msgs[-1]["content"]
    assert isinstance(last, list) and len(last) == 2
    assert last[0]["type"] == "text" and "¿qué dice la diapositiva?" in last[0]["text"]
    assert last[1] is _SLIDE


def test_build_messages_without_slide_stays_plain_text():
    a = _mk()
    msgs = a._build_messages("hola", "ctx", history=None, slide=None)
    assert isinstance(msgs[-1]["content"], str)


# ── classify_snippet (Etapa 2 del detector) ──────────────────────────────────

class _FakeLLM:
    """LLM falso: devuelve una respuesta fija y registra la última llamada."""

    def __init__(self, reply):
        self._reply = reply
        self.last = None

    def is_configured(self):
        return True

    def complete(self, system, messages, max_tokens=400, model=None, deep=False,
                 timeout=None):
        self.last = {"system": system, "messages": messages, "max_tokens": max_tokens}
        return self._reply


def test_classify_snippet_normaliza_la_salida():
    a = Assistant(_FakeLLM("Pregunta."), course=None)
    assert a.classify_snippet("cómo se resuelve esto", "ctx") == "pregunta"
    a = Assistant(_FakeLLM("  concepto"), course=None)
    assert a.classify_snippet("esto se denomina x", "ctx") == "concepto"


def test_classify_snippet_nada_o_basura_da_vacio():
    for reply in ("nada", "NADA.", "no lo sé", ""):
        a = Assistant(_FakeLLM(reply), course=None)
        assert a.classify_snippet("frase", "ctx") == ""


def test_classify_snippet_es_barato():
    llm = _FakeLLM("pregunta")
    Assistant(llm, course=None).classify_snippet("frase", "contexto de la clase")
    assert llm.last["max_tokens"] <= 8            # salida de una palabra, no un párrafo
    assert "frase" in llm.last["messages"][0]["content"]
