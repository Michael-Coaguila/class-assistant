"""Tests del retrieval BM25 (retrieval.py) y su integración en CourseContext.

Los de integración monkeypatchean la ruta del material: CourseContext persiste en
%APPDATA% real y estos tests no deben leer ni pisar el material del usuario.
"""

import pytest

import class_assistant.course_context as cc_mod
from class_assistant.course_context import CourseContext
from class_assistant.retrieval import MaterialIndex, build_index, chunk_text, normalize_tokens

# ── Normalización ─────────────────────────────────────────────────────────────

def test_normalize_quita_tildes_stopwords_y_tokens_cortos():
    assert normalize_tokens("La Máscara de Subred es el número") == \
        ["mascara", "subred", "numero"]


def test_normalize_enie_cae_a_n_en_ambos_lados():
    # NFKD también descompone la ñ; es correcto porque consulta y material pasan
    # por la MISMA normalización (matchean entre sí).
    assert normalize_tokens("el año 2026 de enseñanza") == ["ano", "2026", "ensenanza"]


# ── Chunking ─────────────────────────────────────────────────────────────────

def test_chunk_respeta_parrafos_cortos():
    text = "Primer párrafo.\n\nSegundo párrafo."
    chunks = chunk_text(text, source="doc")
    assert len(chunks) == 1                       # ambos caben en un fragmento
    assert chunks[0]["source"] == "doc"
    assert "Primer párrafo." in chunks[0]["text"]


def test_chunk_parte_texto_largo_con_solape():
    parrafos = [f"El tema {i} trata sobre el concepto número {i} con bastante "
                f"detalle y varios ejemplos para alargar el texto de este párrafo."
                for i in range(20)]
    chunks = chunk_text("\n\n".join(parrafos))
    assert len(chunks) > 3
    assert all(len(c["text"]) < 900 for c in chunks)
    # Solape: la última frase de un fragmento reaparece al inicio del siguiente.
    tail = chunks[0]["text"].split("\n")[-1]
    assert tail and tail in chunks[1]["text"]


def test_chunk_vacio():
    assert chunk_text("") == []
    assert chunk_text(None) == []


# ── Ranking ──────────────────────────────────────────────────────────────────

_MATERIAL = {
    "redes": "La máscara de subred divide la dirección IP en red y host. "
             "VLSM permite subredes de tamaño variable según la necesidad.",
    "cocina": "La paella valenciana lleva arroz, pollo, conejo y garrofón. "
              "Se cocina a fuego lento en paellera ancha.",
    "musica": "El compás de cuatro cuartos es el más común en la música pop. "
              "La armadura indica la tonalidad de la pieza.",
}


def _index():
    chunks = [{"source": k, "text": v} for k, v in _MATERIAL.items()]
    return MaterialIndex(chunks)


def test_search_encuentra_el_fragmento_relevante():
    hits = _index().search("¿qué es la máscara de subred?")
    assert hits and hits[0]["source"] == "redes"


def test_search_con_tildes_distintas():
    # Consulta sin tildes debe encontrar material con tildes (y viceversa).
    hits = _index().search("mascara de subred")
    assert hits and hits[0]["source"] == "redes"


def test_search_sin_senal_devuelve_vacio():
    assert _index().search("zzz qqq xyz") == []
    assert _index().search("") == []


def test_index_vacio_no_crashea():
    assert MaterialIndex([]).search("algo") == []
    assert len(build_index("", [])) == 0


# ── Integración con CourseContext.llm_context(query=...) ─────────────────────

@pytest.fixture()
def ctx_aislado(tmp_path, monkeypatch):
    """CourseContext que persiste en tmp_path (jamás en el %APPDATA% real)."""
    monkeypatch.setattr(cc_mod, "_data_path", lambda name: str(tmp_path / name))
    settings = {"course_folder": "Redes", "course_topic": "Subnetting",
                "course_terms": ""}
    return CourseContext(settings)


def _material_largo():
    """Material que NO cabe en el cap de 6000 chars: el tema relevante va al FINAL,
    donde el stuffing por truncado jamás llegaría."""
    relleno = [f"Sección {i}: generalidades administrativas del curso, fechas de "
               f"entrega, normas de la evaluación número {i} y otros avisos varios."
               for i in range(80)]
    relevante = ("La máscara de subred divide la dirección IP en porción de red y "
                 "porción de host; VLSM asigna subredes de tamaño variable.")
    return "\n\n".join(relleno) + "\n\n" + relevante


def test_query_recupera_lo_relevante_del_final(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    out = ctx_aislado.llm_context(query="¿qué es la máscara de subred?")
    assert "máscara de subred" in out
    assert "fragmento relevante" in out          # vino por retrieval, no por truncado
    assert len(out) <= 6200                      # respeta el cap (+ el aviso final)


def test_sin_query_mantiene_el_stuffing_truncado(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    out = ctx_aislado.llm_context()
    assert "máscara de subred" not in out        # el final quedó truncado (v1)
    assert "material truncado" in out


def test_material_corto_va_entero_aunque_haya_query(ctx_aislado):
    ctx_aislado.set_pasted_text("Nota breve: el examen es el viernes.")
    out = ctx_aislado.llm_context(query="¿qué es la máscara de subred?")
    assert "el examen es el viernes" in out      # cabe entero: sin retrieval
    assert "fragmento relevante" not in out


def test_query_sin_senal_cae_al_stuffing(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    out = ctx_aislado.llm_context(query="zzz qqq")
    assert "material truncado" in out            # fallback, nunca contexto vacío


def test_el_indice_se_invalida_al_cambiar_material(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    assert "máscara" in ctx_aislado.llm_context(query="máscara de subred")
    ctx_aislado.set_pasted_text("Ahora el material habla del protocolo OSPF y sus áreas. "
                                * 200 + "\n\nLa métrica de OSPF se llama costo.")
    out = ctx_aislado.llm_context(query="métrica de OSPF")
    assert "costo" in out
