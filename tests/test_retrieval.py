"""Tests del retrieval BM25 (retrieval.py) y su integración en CourseContext.

Los de integración monkeypatchean la ruta del material: CourseContext persiste en
%APPDATA% real y estos tests no deben leer ni pisar el material del usuario.
"""

import pytest

import class_assistant.course_context as cc_mod
from class_assistant import retrieval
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


# ── Páginas: los fragmentos de un PDF llevan la suya ─────────────────────────

def test_split_pages_separa_por_marca():
    text = "[Página 1]\nIntro del curso.\n\n[Página 2]\nLa máscara de subred."
    assert retrieval.split_pages(text) == [("p. 1", "\nIntro del curso.\n\n"),
                                           ("p. 2", "\nLa máscara de subred.")]
    assert retrieval.split_pages("texto sin marcas") == [(None, "texto sin marcas")]


def test_split_pages_reconoce_diapositivas_y_hojas():
    text = ("Portada sin marca\n[Diapositiva 4]\nPatrón broker\n\n"
            "[Hoja: Notas PC2]\nAlumno | Nota")
    assert [loc for loc, _ in retrieval.split_pages(text)] == [
        None, "diapositiva 4", "hoja Notas PC2"]


def test_los_fragmentos_de_un_excel_citan_su_hoja():
    docs = [{"name": "cronograma.xlsx",
             "text": "[Hoja: Entregas]\nSprint 1 | 2026-10-14 | Login y carga de clases"}]
    hit = retrieval.build_index("", docs).search("sprint login")[0]
    assert hit["source"] == "Documento «cronograma.xlsx», hoja Entregas"


def test_los_fragmentos_de_un_pdf_citan_su_pagina():
    docs = [{"name": "silabo.pdf",
             "text": "[Página 1]\nGeneralidades del curso.\n\n"
                     "[Página 7]\nLa máscara de subred divide la dirección IP."}]
    hit = retrieval.build_index("", docs).search("máscara de subred")[0]
    assert hit["source"] == "Documento «silabo.pdf», p. 7"
    assert "[Página" not in hit["text"]           # la marca va en la fuente, no en el texto


def test_los_fragmentos_guardan_su_posicion():
    index = retrieval.build_index("uno dos tres.\n\n" + "x " * 400 + "\n\ncuatro cinco.", [])
    assert [c["pos"] for c in index._chunks] == list(range(len(index)))


# ── Integración con CourseContext.context_blocks ─────────────────────────────

@pytest.fixture()
def ctx_aislado(tmp_path, monkeypatch):
    """CourseContext que persiste en tmp_path (jamás en el %APPDATA% real)."""
    monkeypatch.setattr(cc_mod, "_data_path", lambda name: str(tmp_path / name))
    settings = {"course_folder": "Redes", "course_topic": "Subnetting",
                "course_terms": ""}
    return CourseContext(settings)


_CHICO = 6000   # presupuesto de un proveedor de contexto pequeño (el material no cabe)


def _material_largo():
    """Material que NO cabe en 6000 chars: el tema relevante va al FINAL, donde un
    truncado de los primeros N caracteres jamás llegaría."""
    relleno = [f"Sección {i}: generalidades administrativas del curso, fechas de "
               f"entrega, normas de la evaluación número {i} y otros avisos varios."
               for i in range(80)]
    relevante = ("La máscara de subred divide la dirección IP en porción de red y "
                 "porción de host; VLSM asigna subredes de tamaño variable.")
    return "\n\n".join(relleno) + "\n\n" + relevante


def test_material_que_cabe_va_entero_y_sin_fragmentos(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    stable, variable = ctx_aislado.context_blocks(query="máscara de subred", budget=300_000)
    assert "Sección 0:" in stable and "Sección 79:" in stable
    assert "máscara de subred" in stable          # TODO el material, también su final
    assert variable == ""
    assert stable.startswith("Curso: Redes")


def test_material_que_no_cabe_recupera_lo_relevante_del_final(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    stable, variable = ctx_aislado.context_blocks(
        query="¿qué es la máscara de subred?", budget=_CHICO)
    assert "máscara de subred" in variable        # vino por retrieval
    assert "máscara de subred" not in stable
    assert len(variable) <= _CHICO


def test_el_mapa_dice_que_documentos_existen(ctx_aislado, tmp_path):
    ctx_aislado.set_pasted_text(_material_largo())
    apuntes = tmp_path / "apuntes.txt"
    apuntes.write_text("El protocolo OSPF usa el costo como métrica. " * 20, encoding="utf-8")
    ctx_aislado.add_document(str(apuntes))
    stable, _ = ctx_aislado.context_blocks(query="máscara", budget=_CHICO)
    assert "«apuntes.txt»" in stable and "Notas del curso" in stable
    assert "El protocolo OSPF" in stable          # arranque del documento, como pista


def test_los_fragmentos_van_en_orden_de_lectura(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    _, variable = ctx_aislado.context_blocks(query="evaluación número fechas", budget=_CHICO)
    import re
    nums = [int(n) for n in re.findall(r"Sección (\d+):", variable)]
    assert len(nums) > 3 and nums == sorted(nums)


def test_sin_query_no_hay_fragmentos_pero_si_mapa(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    stable, variable = ctx_aislado.context_blocks(budget=_CHICO)
    assert variable == "" and "extenso" in stable


def test_query_sin_senal_no_inventa_fragmentos(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    assert ctx_aislado.context_blocks(query="zzz qqq", budget=_CHICO)[1] == ""


def test_sin_material_solo_queda_el_encabezado(ctx_aislado):
    assert ctx_aislado.context_blocks(query="x") == (
        "Curso: Redes\nTema de la clase: Subnetting", "")


def test_el_indice_se_invalida_al_cambiar_material(ctx_aislado):
    ctx_aislado.set_pasted_text(_material_largo())
    assert "máscara" in ctx_aislado.context_blocks(query="máscara de subred",
                                                   budget=_CHICO)[1]
    ctx_aislado.set_pasted_text("Ahora el material habla del protocolo OSPF y sus áreas. "
                                * 200 + "\n\nLa métrica de OSPF se llama costo.")
    out = ctx_aislado.context_blocks(query="métrica de OSPF", budget=_CHICO)[1]
    assert "costo" in out
