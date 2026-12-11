"""Tests de CourseContext: salidas de STT (hotwords sin eco, echo_phrases) y la
extracción y guardado de los documentos del curso."""

import pytest

import class_assistant.course_context as cc_mod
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


# ── Documentos: se guardan ENTEROS y con lo que el alumno va a preguntar ──────

@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    """CourseContext aislado (persiste en tmp_path, jamás en el %APPDATA% real)."""
    monkeypatch.setattr(cc_mod, "_data_path", lambda name: str(tmp_path / name))
    return CourseContext({"course_folder": "", "course_topic": "", "course_terms": ""})


def test_un_documento_largo_se_guarda_entero(ctx, tmp_path):
    # Antes se cortaba a 20 000 caracteres: del sílabo solo quedaba el principio.
    doc = tmp_path / "silabo.txt"
    doc.write_text("palabra " * 10_000 + "EL DATO DEL FINAL", encoding="utf-8")
    ctx.add_document(str(doc))
    assert ctx.doc_sizes()["silabo.txt"] > 80_000
    assert "EL DATO DEL FINAL" in ctx.context_blocks(budget=300_000)[0]
    assert ctx.legacy_truncated_docs() == []


def test_detecta_documentos_recortados_por_versiones_anteriores(ctx):
    ctx._docs = [{"name": "viejo.pdf", "text": "x" * 20_000},
                 {"name": "nuevo.pdf", "text": "x" * 20_001}]
    assert ctx.legacy_truncated_docs() == ["viejo.pdf"]


def test_docx_incluye_las_tablas_en_orden(tmp_path):
    import docx
    path = tmp_path / "rubrica.docx"
    d = docx.Document()
    d.add_paragraph("Criterios de evaluación")
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Criterio", "Peso"
    table.cell(1, 0).text, table.cell(1, 1).text = "Exposición", "40 %"
    d.add_paragraph("Fecha de entrega: viernes")
    d.save(str(path))
    text = cc_mod._extract_text(str(path))
    assert "Exposición | 40 %" in text            # las tablas antes se perdían enteras
    assert text.index("Criterios") < text.index("Exposición") < text.index("Fecha de entrega")


def test_pdf_marca_cada_pagina(tmp_path, monkeypatch):
    class _Page:
        def __init__(self, text):
            self._text = text

        def extract_text(self):
            return self._text

    class _Reader:
        def __init__(self, path):
            self.pages = [_Page("Portada"), _Page(""), _Page("Definición de incidente")]

    import pypdf
    monkeypatch.setattr(pypdf, "PdfReader", _Reader)
    text = cc_mod._extract_text(str(tmp_path / "x.pdf"))
    assert text == "[Página 1]\nPortada\n\n[Página 3]\nDefinición de incidente"


def test_documento_sin_texto_falla_con_mensaje(ctx, tmp_path):
    vacio = tmp_path / "escaneado.txt"
    vacio.write_text("   ", encoding="utf-8")
    with pytest.raises(ValueError, match="extraer texto"):
        ctx.add_document(str(vacio))


def test_has_material_distingue_documentos_de_tema(ctx):
    assert ctx.has_material() is False
    ctx.set_pasted_text("apuntes")
    assert ctx.has_material() is True


# ── PowerPoint y Excel ───────────────────────────────────────────────────────

_PPTX_NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
_REL_NS = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _slide_xml(*paragraphs):
    """Diapositiva mínima: cada párrafo es una lista de tramos (<a:t>)."""
    body = "".join("<a:p>" + "".join(f"<a:r><a:t>{run}</a:t></a:r>" for run in runs)
                   + "</a:p>" for runs in paragraphs)
    return f"<p:sld {_PPTX_NS}><p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>"


def _make_pptx(path):
    """.pptx mínimo hecho a mano: dos diapositivas REORDENADAS (la presentación
    muestra primero slide2.xml) y notas del orador en una de ellas."""
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ppt/presentation.xml",
                   f'<p:presentation {_PPTX_NS}><p:sldIdLst>'
                   '<p:sldId id="257" r:id="rId3"/><p:sldId id="256" r:id="rId2"/>'
                   '</p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels",
                   f'<Relationships {_REL_NS}>'
                   f'<Relationship Id="rId2" Type="{_REL_TYPE}/slide" Target="slides/slide1.xml"/>'
                   f'<Relationship Id="rId3" Type="{_REL_TYPE}/slide" Target="slides/slide2.xml"/>'
                   '</Relationships>')
        z.writestr("ppt/slides/slide1.xml",
                   _slide_xml(["Gestión de ", "incidentes"], ["Restaurar el servicio"]))
        z.writestr("ppt/slides/slide2.xml", _slide_xml(["ITIL 4: prácticas"]))
        z.writestr("ppt/slides/_rels/slide1.xml.rels",
                   f'<Relationships {_REL_NS}><Relationship Id="rId1" '
                   f'Type="{_REL_TYPE}/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
                   '</Relationships>')
        z.writestr("ppt/notesSlides/notesSlide1.xml",
                   _slide_xml(["El SLA es de 4 horas"], ["2"]))


def test_pptx_extrae_diapositivas_en_el_orden_de_la_presentacion(tmp_path):
    path = tmp_path / "clase.pptx"
    _make_pptx(path)
    assert cc_mod._extract_text(str(path)) == (
        "[Diapositiva 1]\nITIL 4: prácticas\n\n"
        "[Diapositiva 2]\nGestión de incidentes\nRestaurar el servicio\n"
        "Notas del orador: El SLA es de 4 horas")


def test_pptx_las_tablas_salen_por_filas():
    from defusedxml import ElementTree
    cell = "<a:tc><a:txBody><a:p><a:r><a:t>{}</a:t></a:r></a:p></a:txBody></a:tc>"
    table = "<a:tbl>" + "".join(
        "<a:tr>" + "".join(cell.format(c) for c in row) + "</a:tr>"
        for row in (("Patrón", "Ventaja"), ("Capas", "Mantenibilidad"))) + "</a:tbl>"
    root = ElementTree.fromstring(
        f"<p:sld {_PPTX_NS}><p:cSld><p:spTree><a:p><a:r><a:t>Comparación</a:t></a:r></a:p>"
        f"{table}</p:spTree></p:cSld></p:sld>")
    assert cc_mod._pptx_lines(root) == ["Comparación", "Patrón | Ventaja",
                                        "Capas | Mantenibilidad"]


def test_xlsx_extrae_hojas_como_tablas(tmp_path):
    import datetime

    import openpyxl
    path = tmp_path / "cronograma.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Entregas"
    ws.append(["Sprint", "Fecha", "Puntos", "Avance"])
    ws.append([1, datetime.datetime(2026, 10, 14), 13.0, 0.75])
    ws.append([None, None, None, None])                    # fila vacía: se omite
    ws.append(["Total", None, 13, None])                   # celdas vacías a la derecha
    wb.create_sheet("Vacía")
    wb.create_sheet("Equipo").append(["Scrum Master", "Eliana"])
    wb.save(str(path))
    assert cc_mod._extract_text(str(path)) == (
        "[Hoja: Entregas]\n"
        "Sprint | Fecha | Puntos | Avance\n"
        "1 | 2026-10-14 | 13 | 0.75\n"                    # fecha legible, 13.0 → 13
        "Total |  | 13\n\n"
        "[Hoja: Equipo]\nScrum Master | Eliana")


def test_csv_y_markdown_se_leen_como_texto(tmp_path):
    for name, content in (("notas.csv", "alumno,nota\nAna,18"), ("apuntes.md", "# Tema\ntexto")):
        f = tmp_path / name
        f.write_text(content, encoding="utf-8")
        assert cc_mod._extract_text(str(f)) == content


def test_office_antiguo_se_convierte_y_se_lee(tmp_path, monkeypatch):
    # .doc/.ppt/.xls: Office los guarda en formato actual y se leen como siempre.
    # (La conversión real por COM se sustituye: en el test no se abre Office.)
    pptx = tmp_path / "moderno.pptx"
    _make_pptx(pptx)
    seen = {}

    def fake_convert(path, out_dir):
        seen["path"], seen["out_dir"] = path, out_dir
        return str(pptx)

    monkeypatch.setattr(cc_mod.office_convert, "convert", fake_convert)
    steps = []
    text = cc_mod._extract_text(str(tmp_path / "clase_vieja.ppt"), steps.append)
    assert "[Diapositiva 1]\nITIL 4: prácticas" in text
    assert seen["path"].endswith("clase_vieja.ppt") and seen["out_dir"]
    assert steps == ["convirtiendo con Office…"]


def test_office_antiguo_sin_office_explica_la_salida_manual(tmp_path, monkeypatch):
    def sin_office(path, out_dir):
        raise ValueError("no se pudo convertir el .xls automáticamente (no se encontró "
                         "Microsoft Office): ábrelo y guárdalo como .xlsx")

    monkeypatch.setattr(cc_mod.office_convert, "convert", sin_office)
    with pytest.raises(ValueError, match="guárdalo como .xlsx"):
        cc_mod._extract_text(str(tmp_path / "notas.xls"))


# ── Documentos sin texto: OCR ────────────────────────────────────────────────

class _FakePdf:
    """PdfReader falso: una página por texto dado ("" = página escaneada)."""

    def __init__(self, *texts):
        self._texts = texts

    def __call__(self, path):
        return self

    @property
    def pages(self):
        return [type("P", (), {"extract_text": lambda self, t=t: t})() for t in self._texts]


def test_pdf_escaneado_se_lee_por_ocr_solo_donde_falta_texto(tmp_path, monkeypatch):
    import pypdf
    con_texto = "Página con texto normal, de la que pypdf ya saca el contenido."
    monkeypatch.setattr(pypdf, "PdfReader", _FakePdf(con_texto, "", "   "))
    monkeypatch.setattr(cc_mod.ocr, "is_available", lambda: True)
    pedidas = {}

    def fake_ocr(path, pages, lang="es", progress=None):
        pedidas["pages"] = list(pages)
        progress(1, 2)
        return {2: "Texto leído de la página escaneada"}   # la 3 no tenía nada legible

    monkeypatch.setattr(cc_mod.ocr, "ocr_pdf_pages", fake_ocr)
    steps = []
    text = cc_mod._extract_text(str(tmp_path / "x.pdf"), steps.append)
    assert pedidas["pages"] == [2, 3]              # la 1 ya tenía texto: no se toca
    assert text == (f"[Página 1]\n{con_texto}\n\n"
                    "[Página 2]\nTexto leído de la página escaneada")
    assert steps == ["leyendo páginas escaneadas (OCR) 1/2…"]


def test_pdf_escaneado_sin_motor_ocr_no_rompe(tmp_path, monkeypatch):
    import pypdf
    monkeypatch.setattr(pypdf, "PdfReader", _FakePdf("", ""))
    monkeypatch.setattr(cc_mod.ocr, "is_available", lambda: False)
    assert cc_mod._extract_text(str(tmp_path / "x.pdf")) == ""


def _pptx_con_imagen(path, slide_paragraphs, image_bytes):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ppt/presentation.xml",
                   f'<p:presentation {_PPTX_NS}><p:sldIdLst><p:sldId id="256" r:id="rId2"/>'
                   '</p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels",
                   f'<Relationships {_REL_NS}><Relationship Id="rId2" '
                   f'Type="{_REL_TYPE}/slide" Target="slides/slide1.xml"/></Relationships>')
        z.writestr("ppt/slides/slide1.xml", _slide_xml(*slide_paragraphs))
        z.writestr("ppt/slides/_rels/slide1.xml.rels",
                   f'<Relationships {_REL_NS}><Relationship Id="rId1" '
                   f'Type="{_REL_TYPE}/image" Target="../media/image1.png"/></Relationships>')
        z.writestr("ppt/media/image1.png", image_bytes)


def test_diapositiva_que_es_una_imagen_se_lee_por_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(cc_mod.ocr, "is_available", lambda: True)
    monkeypatch.setattr(cc_mod.ocr, "ocr_image_bytes",
                        lambda data, lang="es": "Diagrama del patrón\nbroker con tres nodos")
    path = tmp_path / "foto.pptx"
    _pptx_con_imagen(path, [["Clase 5"]], b"x" * 20_000)
    assert cc_mod._extract_text(str(path)) == (
        "[Diapositiva 1]\nClase 5\nTexto en imagen: Diagrama del patrón broker con tres nodos")


def test_diapositiva_con_texto_o_con_un_logo_no_gasta_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(cc_mod.ocr, "is_available", lambda: True)

    def no_deberia(data, lang="es"):
        raise AssertionError("no debía llamarse al OCR")

    monkeypatch.setattr(cc_mod.ocr, "ocr_image_bytes", no_deberia)
    con_texto = tmp_path / "texto.pptx"
    _pptx_con_imagen(con_texto, [["Una diapositiva con bastante texto propio: "
                                  "definición, ejemplo y conclusión del tema de hoy."]],
                     b"x" * 20_000)
    assert "Texto en imagen" not in cc_mod._extract_text(str(con_texto))
    logo = tmp_path / "logo.pptx"
    _pptx_con_imagen(logo, [["Clase 5"]], b"x" * 500)     # imagen diminuta: un logotipo
    assert cc_mod._extract_text(str(logo)) == "[Diapositiva 1]\nClase 5"


def test_formato_desconocido_se_rechaza(tmp_path):
    with pytest.raises(ValueError, match="no soportado"):
        cc_mod._extract_text(str(tmp_path / "video.mp4"))


def test_una_imagen_suelta_se_lee_por_ocr(tmp_path, monkeypatch):
    foto = tmp_path / "pizarra.jpg"
    foto.write_bytes(b"bytes de la foto")
    monkeypatch.setattr(cc_mod.ocr, "ocr_image_bytes",
                        lambda data, lang="es": "Fórmula del costo total" if data else "")
    assert cc_mod._extract_text(str(foto)) == "Fórmula del costo total"


def test_un_pptx_adjunto_llega_al_prompt_con_sus_marcas(ctx, tmp_path):
    path = tmp_path / "clase.pptx"
    _make_pptx(path)
    assert ctx.add_document(str(path)) == "clase.pptx"
    stable, _ = ctx.context_blocks(budget=300_000)
    assert "=== Documento «clase.pptx» ===" in stable
    assert "[Diapositiva 2]\nGestión de incidentes" in stable



# ── Documentos maliciosos o desmesurados ──────────────────────────────────────

def test_un_zip_bomb_se_rechaza_antes_de_descomprimirlo(tmp_path, monkeypatch):
    import zipfile
    monkeypatch.setattr(cc_mod, "_ZIP_TOTAL_MAX", 1024 * 1024)    # 1 MB para el test
    path = tmp_path / "trampa.pptx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ppt/presentation.xml", "0" * (3 * 1024 * 1024))   # 3 MB de ceros
    with pytest.raises(ValueError, match="demasiado grande|anómalo"):
        cc_mod._extract_text(str(path))


def test_compresion_anomala_se_rechaza(tmp_path):
    import zipfile
    path = tmp_path / "raro.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "0" * (5 * 1024 * 1024))     # ratio ~1000:1
    with pytest.raises(ValueError, match="anómalo"):
        cc_mod._extract_text(str(path))


def test_un_documento_de_office_que_no_es_zip_se_rechaza(tmp_path):
    path = tmp_path / "falso.xlsx"
    path.write_bytes(b"esto no es un zip")
    with pytest.raises(ValueError, match="dañado"):
        cc_mod._extract_text(str(path))


def test_un_documento_normal_pasa_los_limites(tmp_path):
    path = tmp_path / "clase.pptx"
    _make_pptx(path)
    assert "[Diapositiva 1]" in cc_mod._extract_text(str(path))


def test_un_doc_que_no_es_ole_no_se_abre_con_office(tmp_path, monkeypatch):
    # Un HTML o RTF renombrado a .doc: Office lo abriría con otro motor.
    from class_assistant import office_convert
    fake = tmp_path / "tarea.doc"
    fake.write_text("<html><body>hola</body></html>", encoding="utf-8")
    abierto = []
    monkeypatch.setattr(office_convert, "_word", lambda *a: abierto.append(a))
    with pytest.raises(ValueError, match="no es un .doc de Office válido"):
        office_convert.convert(str(fake), str(tmp_path))
    assert abierto == []


def test_la_firma_ole_se_reconoce(tmp_path):
    from class_assistant import office_convert
    real = tmp_path / "real.xls"
    real.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 100)
    assert office_convert.is_ole_file(str(real)) is True
    assert office_convert.is_ole_file(str(tmp_path / "no_existe.doc")) is False
