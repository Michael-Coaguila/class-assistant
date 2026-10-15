"""Tests del armado de mensajes y el parseo de términos (assistant.py).

No se llama al LLM: se pasa `llm_client=None` (o un LLM falso que registra la
llamada) y se prueban el armado de prompts y las decisiones del asistente.
"""

import pytest

from class_assistant import assistant as assistant_mod
from class_assistant import course_context as cc_mod
from class_assistant.assistant import Assistant
from class_assistant.course_context import CourseContext
from class_assistant.llm_client import AIError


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

    def __init__(self, reply, truncated=False, budget=60_000):
        self._reply = reply
        self._truncated = truncated
        self._budget = budget
        self.last = None
        self.calls = []

    def is_configured(self):
        return True

    def context_budget_chars(self):
        return self._budget

    def _record(self, system, messages, **kw):
        self.last = {"system": system, "messages": messages, **kw}
        self.calls.append(self.last)

    def complete(self, system, messages, max_tokens=400, model=None, deep=False,
                 timeout=None, reasoning=None):
        self._record(system, messages, max_tokens=max_tokens, deep=deep,
                     reasoning=reasoning)
        return self._reply

    def complete_long(self, system, messages, max_tokens=8000, model=None, deep=False,
                      timeout=None, reasoning=None, max_continuations=2):
        self._record(system, messages, max_tokens=max_tokens, deep=deep,
                     reasoning=reasoning, max_continuations=max_continuations)
        return self._reply, self._truncated

    def stream(self, system, messages, max_tokens=400, model=None, deep=False,
               timeout=None, reasoning=None):
        self._record(system, messages, max_tokens=max_tokens, deep=deep,
                     reasoning=reasoning)
        yield self._reply
        return self._truncated


def test_classify_snippet_normaliza_la_salida():
    a = Assistant(_FakeLLM("Pregunta."), course=None)
    assert a.classify_snippet("cómo se resuelve esto", "ctx") == "pregunta"
    a = Assistant(_FakeLLM("«pregunta»"), course=None)
    assert a.classify_snippet("cuál sería la diferencia", "ctx") == "pregunta"


def test_classify_snippet_nada_o_basura_da_vacio():
    # El clasificador es binario: los conceptos los detecta la heurística por frase.
    for reply in ("nada", "NADA.", "no lo sé", "", "concepto"):
        a = Assistant(_FakeLLM(reply), course=None)
        assert a.classify_snippet("frase", "ctx") == ""


def test_classify_snippet_es_barato():
    llm = _FakeLLM("pregunta")
    Assistant(llm, course=None).classify_snippet("frase", "contexto de la clase")
    assert llm.last["max_tokens"] <= 8            # salida de una palabra, no un párrafo
    assert "frase" in llm.last["messages"][0]["content"]


def test_classify_snippet_apaga_el_razonamiento():
    # Con el razonamiento activo, un modelo que "piensa" gasta los 8 tokens pensando
    # y devuelve vacío SIEMPRE: todo caso dudoso se perdía en silencio.
    llm = _FakeLLM("pregunta")
    Assistant(llm, course=None).classify_snippet("frase", "ctx")
    assert llm.last["reasoning"] == "none"


# ── Presupuestos: en vivo sin razonamiento y con margen ──────────────────────

def test_proactivo_va_sin_razonamiento_y_con_margen():
    llm = _FakeLLM("Una derivada mide la tasa de cambio.")
    out = Assistant(llm, course=None).answer_proactive("qué es una derivada", "ctx")
    assert out == "Una derivada mide la tasa de cambio."
    assert llm.last["reasoning"] == "none"
    assert llm.last["max_tokens"] >= 500          # el tope no debe cortar 2-3 frases


def test_proactivo_nada_no_produce_sugerencia():
    for reply in ("NADA", "Nada.", '"NADA"'):
        assert Assistant(_FakeLLM(reply), course=None).answer_proactive("¿no?", "ctx") == ""


def test_chat_rapido_sin_razonamiento_y_a_fondo_con_el():
    llm = _FakeLLM("ok")
    a = Assistant(llm, course=None)
    list(a.stream_reactive("¿qué es X?", "ctx"))
    assert llm.last["reasoning"] == "none" and llm.last["deep"] is False
    list(a.stream_reactive("¿qué es X?", "ctx", deep=True))
    assert llm.last["reasoning"] is None and llm.last["deep"] is True
    # «A fondo» piensa: su tope debe dejar sitio para pensar Y responder.
    assert llm.last["max_tokens"] >= 8000


def test_stream_avisa_cuando_la_respuesta_se_corta():
    cortada = "".join(Assistant(_FakeLLM("La respuesta se", truncated=True), course=None)
                      .stream_reactive("¿qué es X?", "ctx"))
    assert cortada.startswith("La respuesta se")
    assert "cortada" in cortada
    entera = "".join(Assistant(_FakeLLM("Completa."), course=None)
                     .stream_reactive("¿qué es X?", "ctx"))
    assert entera == "Completa."


# ── Resumen: nunca incompleto en silencio ────────────────────────────────────

def test_resumen_usa_respuesta_larga_con_tope_amplio():
    llm = _FakeLLM("# Clase\n\n## Resumen ejecutivo\n…")
    out = Assistant(llm, course=None).answer_summary("Prof: hola")
    assert out.startswith("# Clase")
    assert llm.last["deep"] is True
    assert llm.last["max_tokens"] >= 16000        # 6000 cortaba 13 de 24 resúmenes reales
    assert "max_continuations" in llm.last        # vino por complete_long


def test_resumen_que_sigue_cortado_lo_dice():
    out = Assistant(_FakeLLM("# Clase\n\nmedio", truncated=True),
                    course=None).answer_summary("Prof: hola")
    assert "incompleto" in out


def test_resumen_reintenta_con_tope_menor_si_el_proveedor_lo_rechaza():
    class _Estricto(_FakeLLM):
        def complete_long(self, system, messages, max_tokens=8000, **kw):
            self._record(system, messages, max_tokens=max_tokens, **kw)
            if max_tokens > 8000:
                raise AIError("La API respondió 400. max_tokens is too large", status=400)
            return "resumen", False

    llm = _Estricto("")
    assert Assistant(llm, course=None).answer_summary("Prof: hola") == "resumen"
    assert [c["max_tokens"] for c in llm.calls] == [assistant_mod._MAX_SUMMARY,
                                                    assistant_mod._MAX_SUMMARY_SAFE]


def test_resumen_no_traga_otros_errores():
    class _Caido(_FakeLLM):
        def complete_long(self, *a, **k):
            raise AIError("No se pudo conectar con la API: timeout")

    with pytest.raises(AIError, match="conectar"):
        Assistant(_Caido(""), course=None).answer_summary("Prof: hola")


# ── Documentos del curso en el prompt ────────────────────────────────────────

@pytest.fixture()
def curso(tmp_path, monkeypatch):
    """CourseContext aislado (persiste en tmp_path, jamás en el %APPDATA% real)."""
    monkeypatch.setattr(cc_mod, "_data_path", lambda name: str(tmp_path / name))
    return CourseContext({"course_folder": "Gestión de Servicios", "course_topic": "ITIL 4",
                          "course_terms": "SVS, incidente"})


_DOC = ("Un incidente es una interrupción no planificada de un servicio. "
        "El SLA de resolución es de 4 horas para prioridad alta.")


def test_el_material_completo_va_en_el_system_con_reglas_de_prioridad(curso):
    curso.set_pasted_text(_DOC)
    llm = _FakeLLM("ok")
    list(Assistant(llm, curso).stream_reactive("¿cuál es el SLA?", "ctx"))
    system = llm.last["system"]
    assert _DOC in system                                   # entero, no un retazo
    assert assistant_mod.GROUNDING_DOCS_FIRST in system
    assert system.index(_DOC) < system.index("tutor privado")   # material primero (caché)
    assert _DOC not in llm.last["messages"][-1]["content"]      # y no duplicado en el turno


def test_el_prefijo_del_system_es_identico_entre_modos(curso):
    # La caché de prefijo del proveedor solo acierta si el arranque no cambia.
    curso.set_pasted_text(_DOC)
    llm = _FakeLLM("ok")
    a = Assistant(llm, curso)
    a.answer_proactive("qué es un incidente", "ctx")
    proactivo = llm.last["system"]
    a.answer_catchup("Prof: qué es un incidente")
    rescate = llm.last["system"]
    corte = proactivo.index(assistant_mod.GROUNDING_DOCS_FIRST)
    assert proactivo[:corte] == rescate[:corte]


def test_interruptor_de_prioridad_se_lee_en_cada_respuesta(curso):
    curso.set_pasted_text(_DOC)
    estado = {"on": True}
    llm = _FakeLLM("ok")
    a = Assistant(llm, curso, docs_first=lambda: estado["on"])
    a.answer_proactive("qué es un incidente", "ctx")
    assert assistant_mod.GROUNDING_DOCS_FIRST in llm.last["system"]
    estado["on"] = False                                    # el usuario lo apaga en el menú
    a.answer_proactive("qué es un incidente", "ctx")
    assert assistant_mod.GROUNDING_DOCS_FIRST not in llm.last["system"]
    assert assistant_mod.GROUNDING_SOFT in llm.last["system"]
    assert _DOC in llm.last["system"]                       # el material sigue disponible


def test_sin_documentos_no_hay_reglas_de_documentos(curso):
    llm = _FakeLLM("ok")
    Assistant(llm, curso).answer_proactive("qué es un incidente", "ctx")
    system = llm.last["system"]
    assert "ITIL 4" in system                               # el tema sí da contexto
    assert assistant_mod.GROUNDING_DOCS_FIRST not in system
    assert "No está en tus documentos" not in system


def test_material_que_no_cabe_manda_fragmentos_relevantes_en_el_turno(curso):
    relleno = "\n\n".join(f"Sección {i}: normas administrativas y fechas de entrega {i}."
                          for i in range(400))
    curso.set_pasted_text(relleno + "\n\n" + _DOC)
    llm = _FakeLLM("ok", budget=3000)                       # proveedor de contexto pequeño
    list(Assistant(llm, curso).stream_reactive("¿cuál es el SLA de resolución?", "ctx"))
    turno = llm.last["messages"][-1]["content"]
    assert "SLA de resolución es de 4 horas" in turno       # lo relevante, aunque esté al final
    assert "Sección 3:" not in llm.last["system"]           # el material entero NO se manda
    assert "extenso" in llm.last["system"]                  # pero sí el mapa de documentos


def test_el_resumen_usa_el_material_solo_para_afinar(curso):
    curso.set_pasted_text(_DOC)
    llm = _FakeLLM("# Clase")
    Assistant(llm, curso).answer_summary("Prof: hablamos de incidentes")
    assert assistant_mod.GROUNDING_SUMMARY in llm.last["system"]
    assert assistant_mod.GROUNDING_DOCS_FIRST not in llm.last["system"]


def test_seguimiento_busca_con_la_pregunta_anterior():
    # «¿y por qué?» no trae palabras clave: la consulta arrastra la pregunta previa.
    q = Assistant._chat_query("¿y por qué?", [("¿qué es el SLA?", "Un acuerdo.")])
    assert "SLA" in q and "por qué" in q
    assert Assistant._chat_query("¿qué es X?", None) == "¿qué es X?"


# ── Rescate (manual) y modo focus (automático) ───────────────────────────────

def test_rescate_siempre_responde_sin_opcion_nada():
    llm = _FakeLLM("La fotosíntesis convierte la luz en energía.")
    out = Assistant(llm, course=None).answer_catchup("Prof: qué es la fotosíntesis")
    assert out.startswith("La fotosíntesis")
    assert "NADA" not in llm.last["messages"][0]["content"]     # lo pidió el alumno: responde
    assert llm.last["reasoning"] == "none"


def test_focus_separa_el_contexto_de_lo_nuevo():
    llm = _FakeLLM("Una derivada mide la tasa de cambio.")
    out = Assistant(llm, course=None).answer_focus(
        "Prof: ayer vimos límites", "Prof: alguien sabe qué es una derivada")
    assert out == "Una derivada mide la tasa de cambio."
    msg = llm.last["messages"][0]["content"]
    assert msg.index("ayer vimos límites") < msg.index("LO NUEVO") < msg.index("derivada")
    assert llm.last["system"] == assistant_mod.SYSTEM_PROMPT_FOCUS
    assert llm.last["reasoning"] == "none"


def test_focus_nada_no_produce_tarjeta():
    for reply in ("NADA", "Nada.", "«NADA»"):
        assert Assistant(_FakeLLM(reply), course=None).answer_focus("ctx", "nuevo") == ""


def test_focus_sin_nada_nuevo_ni_llama_al_modelo():
    llm = _FakeLLM("no debería usarse")
    assert Assistant(llm, course=None).answer_focus("contexto", "   ") == ""
    assert llm.calls == []


def test_focus_recuerda_su_ayuda_anterior_para_no_repetirla():
    llm = _FakeLLM("NADA")
    a = Assistant(llm, course=None)
    a.answer_focus("ctx", "Prof: ¿crees o no crees que tendrá éxito?",
                   previous="Sí, puede tener éxito porque…")
    assert "Tu ayuda anterior" in llm.last["messages"][0]["content"]
    assert "Sí, puede tener éxito porque…" in llm.last["messages"][0]["content"]
    a.answer_focus("ctx", "Prof: otra cosa")
    assert "Tu ayuda anterior" not in llm.last["messages"][0]["content"]


# ── Capturas de pantalla: quién ve la imagen y qué pasa si falla ──────────────

class _Vidente(_FakeLLM):
    """LLM falso para capturas: emite `pieces` en streaming o falla como se le diga."""

    def __init__(self, pieces=("ok",), images=True, fail=None, fail_after=0):
        super().__init__("".join(pieces))
        self._pieces = pieces
        self._images = images
        self._fail = fail              # AIError a lanzar
        self._fail_after = fail_after  # nº de trozos emitidos antes de fallar

    def supports_images(self):
        return self._images

    def stream(self, system, messages, max_tokens=400, model=None, deep=False,
               timeout=None, reasoning=None):
        self._record(system, messages, max_tokens=max_tokens, reasoning=reasoning)
        for n, piece in enumerate(self._pieces):
            if self._fail is not None and n >= self._fail_after:
                raise self._fail
            yield piece
        if self._fail is not None and self._fail_after >= len(self._pieces):
            raise self._fail
        return False


_IMG = {"type": "image", "media_type": "image/jpeg", "data": "QUJD"}


def _con_imagen(llm):
    """¿La última petición de `llm` llevaba la imagen adjunta?"""
    content = llm.last["messages"][-1]["content"]
    return isinstance(content, list) and content[-1] is _IMG


def test_la_captura_va_primero_al_llm_principal_si_ve_imagenes():
    main, vision = _Vidente(("La correcta ", "es b).")), _Vidente(("no debería usarse",))
    a = Assistant(main, course=None, vision_llm=vision)
    assert list(a.stream_slide(_IMG, "Prof: lean la pregunta")) == ["La correcta ", "es b)."]
    assert _con_imagen(main) and vision.calls == []
    assert main.last["reasoning"] == "none"       # en vivo: sin pensar


def test_la_captura_va_al_proveedor_de_vision_si_el_principal_no_ve():
    main, vision = _Vidente(images=False), _Vidente(("desde visión",))
    a = Assistant(main, course=None, vision_llm=vision)
    assert a.explain_slide(_IMG, "ctx") == "desde visión"
    assert main.calls == [] and _con_imagen(vision)


def test_si_el_principal_rechaza_la_imagen_responde_vision_y_no_se_reintenta():
    rechazo = AIError("La API respondió 400. image input not supported", status=400)
    main, vision = _Vidente(fail=rechazo), _Vidente(("desde visión",))
    a = Assistant(main, course=None, vision_llm=vision)
    assert a.explain_slide(_IMG, "ctx") == "desde visión"
    assert len(main.calls) == 1
    assert a.explain_slide(_IMG, "ctx") == "desde visión"
    assert len(main.calls) == 1                   # la 2ª captura ya va directa a visión


def test_un_fallo_pasajero_del_principal_no_lo_descarta():
    caida = AIError("No se pudo conectar con la API: timeout")
    main, vision = _Vidente(fail=caida), _Vidente(("desde visión",))
    a = Assistant(main, course=None, vision_llm=vision)
    assert a.explain_slide(_IMG, "ctx") == "desde visión"
    main._fail = None
    assert a.explain_slide(_IMG, "ctx") == "ok"   # a la siguiente vuelve al principal


def test_con_texto_ya_en_pantalla_no_se_cambia_de_modelo():
    # Reintentar con otro modelo duplicaría lo que el alumno ya está leyendo.
    corte = AIError("No se pudo conectar con la API: corte")
    main = _Vidente(("La correcta ", "es b)."), fail=corte, fail_after=1)
    vision = _Vidente(("no debería usarse",))
    a = Assistant(main, course=None, vision_llm=vision)
    got = []
    with pytest.raises(AIError):
        for piece in a.stream_slide(_IMG, "ctx"):
            got.append(piece)
    assert got == ["La correcta "] and vision.calls == []


def test_sin_nadie_que_vea_la_imagen_se_responde_con_el_texto_ocr():
    main = _Vidente(("según el texto",), images=False)
    a = Assistant(main, course=None, vision_llm=None)
    assert a.has_vision() is False
    out = a.explain_slide(_IMG, "ctx", ocr_text="¿Qué es ITIL? a) Un marco b) Un lenguaje")
    assert out == "según el texto"
    assert not _con_imagen(main)                  # solo texto
    assert "¿Qué es ITIL?" in main.last["messages"][-1]["content"]


def test_sin_vision_ni_ocr_el_error_dice_que_hacer():
    a = Assistant(_Vidente(images=False), course=None, vision_llm=None)
    with pytest.raises(AIError, match="proveedor de visión"):
        a.explain_slide(_IMG, "ctx")


def test_la_captura_pide_respuesta_breve_y_con_la_solucion_primero():
    main = _Vidente()
    Assistant(main, course=None).explain_slide(_IMG, "Prof: lean la pregunta", ocr_text="a) b)")
    system = main.last["system"]
    assert "RESPUESTA" in system and "90 palabras" in system
    assert main.last["max_tokens"] <= 1500
    text = main.last["messages"][-1]["content"][0]["text"]
    assert "Prof: lean la pregunta" in text and "a) b)" in text
