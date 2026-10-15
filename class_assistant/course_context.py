"""
course_context.py — Contexto del curso para mejorar transcripción y respuestas.

El contexto ayuda en DOS frentes:
  · STT: `stt_hotwords()` da SOLO los términos técnicos como sesgo del vocabulario
    (hotwords en local, keyterm/prompt en la nube). No se usa como `initial_prompt`
    porque Whisper lo regurgita en los silencios (el TEMA "se decía" solo). `echo_phrases()`
    da las frases que, si aparecen solas, son ese eco del sesgo y hay que descartar.
  · LLM: `context_blocks()` entrega el material para los prompts del asistente: ENTERO
    si cabe en el presupuesto del proveedor (lo normal: así el modelo conoce todos los
    documentos, no retazos) o, si no cabe, un mapa de los documentos + los fragmentos
    más relevantes por BM25.

Persistencia: tema/términos viven en settings (cortos); el material largo (texto pegado +
texto extraído de documentos) se guarda en un JSON aparte junto al ejecutable.

Seguridad de hilos: el hilo principal (GUI) muta el material (add_document/clear/paste/
reload) mientras los workers del LLM lo LEEN en `context_blocks()`. Por eso
`_docs`/`_pasted` se protegen con un Lock y se reasignan (no se mutan en sitio).
"""

import json
import logging
import os
import posixpath
import tempfile
import threading
import zipfile

from class_assistant import ocr, office_convert, retrieval
from class_assistant.settings import _data_path

_log = logging.getLogger(__name__)

_MATERIAL_FILE = "class_assistant_course.json"
_STT_PROMPT_CAP = 900        # ~150 tokens, bajo el límite ~224 del initial_prompt de Whisper
_LEGACY_DOC_CAP = 20000      # recorte por documento de versiones anteriores (ver abajo)
_DOC_TEXT_CAP = 1_500_000    # texto guardado por documento (~600 páginas; acota disco)
_MAX_DOCS = 25               # nº máximo de documentos guardados
_DEFAULT_BUDGET = 60_000     # presupuesto de material si el llamador no da el suyo
_FRAGMENTS_CAP = 40_000      # tope de fragmentos BM25 por consulta cuando el material no cabe
_FRAGMENTS_POOL = 400        # candidatos BM25 a considerar antes de recortar por caracteres
_MAP_PREVIEW = 240           # caracteres del arranque de cada documento en el mapa


# Una página de PDF o una diapositiva con menos texto que esto se considera "sin
# texto" (escaneada, o una foto con un título): se intenta leer por OCR.
_MIN_PAGE_CHARS = 25
_MIN_SLIDE_CHARS = 80
# Imágenes de una diapositiva que merece la pena pasar por OCR: formatos que Windows
# decodifica y con peso suficiente para no ser un logotipo o un icono.
_OCR_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff")
_OCR_IMAGE_MIN_BYTES = 15_000
# Límites de lo que un documento de Office (un zip) puede ocupar DESCOMPRIMIDO. Un
# archivo bajado de internet puede ser un «zip bomb»: pocos KB que se expanden a GB y
# agotan la memoria al leerlos. Los documentos reales de clase quedan muy por debajo.
_ZIP_TOTAL_MAX = 400 * 1024 * 1024    # todo el contenido
_ZIP_XML_MAX = 50 * 1024 * 1024       # una parte XML (una diapositiva, una hoja)
_ZIP_IMAGE_MAX = 20 * 1024 * 1024     # una imagen que se pasaría por OCR
_ZIP_RATIO_MAX = 200                  # compresión máxima creíble por miembro grande


def _extract_text(path: str, progress=None) -> str:
    """Extrae el texto de un documento del curso: PDF, Word, PowerPoint, Excel
    (también en sus formatos antiguos .doc/.ppt/.xls, que se convierten con el Office
    instalado) y texto plano (.txt/.md/.csv). Lo que no tiene texto —un PDF escaneado,
    una diapositiva que es una foto— se lee por OCR. `progress(mensaje)` informa de
    los pasos lentos. Lanza ValueError si el formato no es soportado."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".txt", ".md", ".markdown", ".csv", ""):
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    if ext in (".pptx", ".xlsx", ".xlsm", ".docx"):
        _check_office_zip(path)   # antes de que ningún lector descomprima nada
    if ext == ".pptx":
        return _extract_pptx(path)
    if ext in (".xlsx", ".xlsm"):
        return _extract_xlsx(path)
    if office_convert.can_convert(ext):
        if progress is not None:
            progress("convirtiendo con Office…")
        with tempfile.TemporaryDirectory(prefix="class_assistant_") as tmp:
            return _extract_text(office_convert.convert(path, tmp), progress)
    if ext == ".pdf":
        return _extract_pdf(path, progress)
    if ext == ".docx":
        return _extract_docx(path)
    if ext in _OCR_IMAGE_EXTS:
        # Una foto de la pizarra o una captura suelta: su texto, por OCR.
        with open(path, "rb") as f:
            return ocr.ocr_image_bytes(f.read())
    raise ValueError(f"Formato no soportado: {ext or '(sin extensión)'}")


def _extract_pdf(path: str, progress=None) -> str:
    """Texto de un PDF con marca de página delante de cada una (permite citar
    «documento, p. N»). Las páginas sin texto (escaneadas) se leen por OCR."""
    from pypdf import PdfReader

    texts = {n: (page.extract_text() or "").strip()
             for n, page in enumerate(PdfReader(path).pages, start=1)}
    scanned = [n for n, text in texts.items() if len(text) < _MIN_PAGE_CHARS]
    if scanned and ocr.is_available():
        def report(done, total):
            if progress is not None:
                progress(f"leyendo páginas escaneadas (OCR) {done}/{total}…")
        for n, text in ocr.ocr_pdf_pages(path, scanned, progress=report).items():
            if len(text) > len(texts[n]):
                texts[n] = text
    return "\n\n".join(f"{retrieval.PAGE_MARK.format(n=n)}\n{text}"
                       for n, text in texts.items() if text)


def _extract_docx(path: str) -> str:
    """Párrafos Y tablas de un .docx, en el orden del documento. `doc.paragraphs` solo
    ve los párrafos sueltos: las tablas (rúbricas, cronogramas, cuadros comparativos
    — justo lo que más se pregunta) quedaban fuera."""
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = docx.Document(path)
    out = []
    for el in doc.element.body.iterchildren():
        kind = el.tag.rsplit("}", 1)[-1]
        if kind == "p":
            out.append(Paragraph(el, doc).text)
        elif kind == "tbl":
            for row in Table(el, doc).rows:
                cells: list = []
                for cell in row.cells:   # una celda combinada se repite: no duplicarla
                    text = " ".join(cell.text.split())
                    if not cells or cells[-1] != text:
                        cells.append(text)
                out.append(" | ".join(cells))
    return "\n".join(out)


_NS_DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_NS_SLIDES = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_NS_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _check_office_zip(path: str):
    """Rechaza un documento de Office cuyo contenido descomprimido sea desmesurado
    (zip bomb) o que no sea un zip válido. Lanza ValueError con un motivo legible."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except zipfile.BadZipFile as e:
        raise ValueError("el archivo está dañado o no es un documento de Office") from e
    total = sum(i.file_size for i in infos)
    if total > _ZIP_TOTAL_MAX:
        raise ValueError("el documento es demasiado grande para leerlo "
                         f"({total // (1024 * 1024)} MB descomprimido)")
    for i in infos:
        if (i.file_size > 1024 * 1024 and i.compress_size
                and i.file_size / i.compress_size > _ZIP_RATIO_MAX):
            raise ValueError("el documento tiene un contenido comprimido anómalo y no se "
                             "abrirá (posible archivo malicioso)")


def _zip_xml(z, part):
    """Parte XML de un zip de Office. defusedxml y no xml.etree: un documento bajado
    del aula virtual es entrada no confiable (entidades externas, "billion laughs").
    Con tope de tamaño: una parte desmesurada se rechaza antes de leerla."""
    from defusedxml import ElementTree
    if z.getinfo(part).file_size > _ZIP_XML_MAX:
        raise ValueError(f"una parte del documento es demasiado grande ({part})")
    return ElementTree.fromstring(z.read(part))


def _zip_target(base_dir: str, target: str) -> str:
    """Ruta dentro del zip del Target de una relación (relativo o absoluto)."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _pptx_text(el) -> str:
    """Texto de un elemento: sus tramos (<a:t>) unidos, con los espacios normalizados."""
    return " ".join("".join(t.text or "" for t in el.iter(_NS_DRAWING + "t")).split())


def _pptx_lines(root) -> list:
    """Un renglón por párrafo y, para las tablas, uno por FILA con las celdas
    separadas por «|» (sin esto un cuadro comparativo sale como una lista de celdas
    sueltas y se pierde qué va con qué)."""
    in_table = {p for tbl in root.iter(_NS_DRAWING + "tbl")
                for p in tbl.iter(_NS_DRAWING + "p")}
    out = []
    for el in root.iter():
        if el.tag == _NS_DRAWING + "tbl":
            for row in el.iter(_NS_DRAWING + "tr"):
                cells = [_pptx_text(c) for c in row.iter(_NS_DRAWING + "tc")]
                if any(cells):
                    out.append(" | ".join(cells))
        elif el.tag == _NS_DRAWING + "p" and el not in in_table:
            line = _pptx_text(el)
            if line:
                out.append(line)
    return out


def _pptx_notes(z, names, part: str) -> str:
    """Notas del orador de una diapositiva ("" si no tiene): suelen traer la
    explicación que la diapositiva omite."""
    rel_part = posixpath.join(posixpath.dirname(part), "_rels",
                              posixpath.basename(part) + ".rels")
    if rel_part not in names:
        return ""
    for rel in _zip_xml(z, rel_part):
        if (rel.get("Type") or "").endswith("/notesSlide"):
            notes_part = _zip_target(posixpath.dirname(part), rel.get("Target") or "")
            if notes_part in names:
                # El número de diapositiva viaja en las notas como un renglón suelto.
                return " ".join(x for x in _pptx_lines(_zip_xml(z, notes_part))
                                if not x.isdigit())
    return ""


def _pptx_image_text(z, names, part: str) -> list:
    """Texto (OCR) de las imágenes de una diapositiva casi sin texto: la típica
    captura de pantalla o foto de pizarra pegada como imagen."""
    rel_part = posixpath.join(posixpath.dirname(part), "_rels",
                              posixpath.basename(part) + ".rels")
    if rel_part not in names or not ocr.is_available():
        return []
    out = []
    for rel in _zip_xml(z, rel_part):
        if not (rel.get("Type") or "").endswith("/image"):
            continue
        image = _zip_target(posixpath.dirname(part), rel.get("Target") or "")
        if image not in names or not image.lower().endswith(_OCR_IMAGE_EXTS):
            continue
        if not _OCR_IMAGE_MIN_BYTES <= z.getinfo(image).file_size <= _ZIP_IMAGE_MAX:
            continue
        text = " ".join(ocr.ocr_image_bytes(z.read(image)).split())
        if len(text) >= _MIN_PAGE_CHARS:
            out.append("Texto en imagen: " + text)
    return out


def _extract_pptx(path: str) -> str:
    """Texto de cada diapositiva de un .pptx (títulos, viñetas, tablas y notas del
    orador), en el orden de la presentación y con marca de diapositiva para citar.

    Sin python-pptx a propósito: un .pptx es un zip de XML y aquí solo hace falta el
    texto; python-pptx arrastraría Pillow (binario) al instalador."""
    slides = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        rels = {r.get("Id"): r.get("Target")
                for r in _zip_xml(z, "ppt/_rels/presentation.xml.rels")}
        # El orden REAL es el de presentation.xml: los archivos slideN.xml conservan
        # su número aunque el profesor reordene las diapositivas.
        order = [rels.get(s.get(_NS_REL_ID))
                 for s in _zip_xml(z, "ppt/presentation.xml").iter(_NS_SLIDES + "sldId")]
        for n, target in enumerate((t for t in order if t), start=1):
            part = _zip_target("ppt", target)
            if part not in names:
                continue
            body = _pptx_lines(_zip_xml(z, part))
            if sum(len(line) for line in body) < _MIN_SLIDE_CHARS:
                body += _pptx_image_text(z, names, part)
            notes = _pptx_notes(z, names, part)
            if notes:
                body.append("Notas del orador: " + notes)
            if body:
                slides.append(retrieval.SLIDE_MARK.format(n=n) + "\n" + "\n".join(body))
    return "\n\n".join(slides)


def _cell_text(value) -> str:
    """Valor de una celda de Excel como texto legible."""
    import datetime

    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        # Una fecha sin hora no debe leerse "2026-10-14 00:00:00".
        midnight = value.time() == datetime.time(0, 0)
        return value.date().isoformat() if midnight else value.isoformat(sep=" ",
                                                                         timespec="minutes")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def _extract_xlsx(path: str) -> str:
    """Hojas de un Excel como tablas de texto (una fila por línea, celdas separadas
    por «|»), con marca de hoja para citar. `data_only`: el RESULTADO de las fórmulas
    que Excel guardó, no la fórmula; openpyxl además convierte las fechas, que en el
    archivo son números de serie."""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = []
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                cells = [_cell_text(v) for v in row]
                while cells and not cells[-1]:
                    cells.pop()           # columnas vacías a la derecha
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                sheets.append(retrieval.SHEET_MARK.format(name=ws.title) + "\n"
                              + "\n".join(rows))
        return "\n\n".join(sheets)
    finally:
        wb.close()


class CourseContext:
    def __init__(self, settings):
        self._settings = settings
        self._path = _data_path(_MATERIAL_FILE)
        self._lock = threading.Lock()
        self._pasted = ""
        self._docs = []   # [{"name": str, "text": str}]
        self._index = None   # índice BM25 perezoso; None = pendiente de (re)construir
        self._load()

    # ── Persistencia del material largo ──────────────────────────────────────────
    def _load(self):
        pasted = ""
        docs: list = []
        try:
            with open(self._path, encoding="utf-8") as f:
                data = json.load(f)
            pasted = data.get("pasted") or ""
            docs = data.get("docs") or []
        except FileNotFoundError:
            pass
        except Exception as e:  # noqa: BLE001
            _log.warning("No se pudo cargar el material del curso: %s", e)
            return
        with self._lock:
            self._pasted = pasted
            self._docs = docs
            self._index = None   # el material cambió: reindexar en el próximo uso

    def _save(self):
        with self._lock:
            data = {"pasted": self._pasted, "docs": list(self._docs)}
        try:
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self._path)
        except Exception as e:  # noqa: BLE001
            _log.warning("No se pudo guardar el material del curso: %s", e)

    def reload(self):
        self._load()

    # ── Curso, tema y términos (en settings) ─────────────────────────────────────
    @property
    def folder(self) -> str:
        """Curso al que pertenece la clase (la 'carpeta'). Vacío = sin curso."""
        return (self._settings.get("course_folder", "") or "").strip()

    @property
    def topic(self) -> str:
        return (self._settings.get("course_topic", "") or "").strip()

    @property
    def terms(self) -> str:
        return (self._settings.get("course_terms", "") or "").strip()

    # ── Material largo ───────────────────────────────────────────────────────────
    def pasted_text(self) -> str:
        with self._lock:
            return self._pasted

    def set_pasted_text(self, text: str):
        with self._lock:
            self._pasted = (text or "").strip()
            self._index = None
        self._save()

    def doc_names(self):
        with self._lock:
            return [d["name"] for d in self._docs]

    def doc_sizes(self) -> dict:
        """{nombre: caracteres de texto extraído} (para mostrarlo en la UI)."""
        with self._lock:
            return {d["name"]: len(d.get("text", "")) for d in self._docs}

    def legacy_truncated_docs(self) -> list:
        """Documentos que una versión anterior guardó RECORTADOS a 20 000 caracteres
        (solo se conservó el principio). El archivo original no se guarda, así que
        solo el usuario puede recuperar el resto volviendo a adjuntarlos."""
        with self._lock:
            return [d["name"] for d in self._docs
                    if len(d.get("text", "")) == _LEGACY_DOC_CAP]

    def add_document(self, path: str, progress=None) -> str:
        """Extrae el texto de un documento y lo añade. Devuelve el nombre; lanza al
        fallar. Puede tardar (conversión con Office, OCR de un PDF escaneado):
        `progress(mensaje)` informa del paso en curso."""
        name = os.path.basename(path)
        text = (_extract_text(path, progress) or "").strip()   # I/O fuera del lock
        if not text:
            raise ValueError("no se pudo extraer texto, ni siquiera por OCR (¿imágenes "
                             "sin texto legible?).")
        text = text[:_DOC_TEXT_CAP]
        with self._lock:
            # De-duplicar por nombre + reasignar la lista (no append in-place) para no
            # romper un recorrido concurrente en un worker.
            docs = [d for d in self._docs if d["name"] != name]
            docs.append({"name": name, "text": text})
            self._docs = docs[-_MAX_DOCS:]
            self._index = None
        self._save()
        return name

    def remove_document(self, name: str):
        with self._lock:
            self._docs = [d for d in self._docs if d["name"] != name]
            self._index = None
        self._save()

    def clear_documents(self):
        with self._lock:
            self._docs = []
            self._index = None
        self._save()

    # ── Salidas para STT y LLM ───────────────────────────────────────────────────
    def stt_hotwords(self) -> str:
        """Vocabulario técnico para sesgar el reconocimiento (hotwords/keyterm/prompt).
        SOLO los términos (no una frase): así el biasing no se regurgita como habla."""
        return self.terms[:_STT_PROMPT_CAP]

    def echo_phrases(self):
        """Frases del contexto que, si aparecen SOLAS como enunciado, son eco del sesgo
        del STT (no habla real) y hay que descartar: el curso, el tema y cada término."""
        out = []
        if self.folder:
            out.append(self.folder)
        if self.topic:
            out.append(self.topic)
        out += [t.strip() for t in self.terms.split(",") if t.strip()]
        return out

    def _get_index(self):
        """Índice BM25 del material, construido perezosamente y cacheado. La
        construcción ocurre FUERA del lock (puede tardar con PDFs grandes); si dos
        workers indexan a la vez, gana el último — mismo resultado, trabajo doble
        una única vez."""
        with self._lock:
            if self._index is not None:
                return self._index
            pasted = self._pasted
            docs = list(self._docs)
        index = retrieval.build_index(pasted, docs)
        with self._lock:
            self._index = index
        return index

    def context_blocks(self, query=None, budget=_DEFAULT_BUDGET):
        """Material del curso para un prompt → (estable, variable).

        · `estable`: lo que NO cambia de una petición a otra — curso, tema, términos
          y, si cabe en `budget`, TODO el material tal cual. Va al principio del
          system prompt: como el arranque de cada petición es idéntico, los
          proveedores con caché de prefijo (DeepSeek) lo cobran casi a cero.
        · `variable`: solo cuando el material NO cabe. `estable` lleva entonces un
          mapa de los documentos y aquí van los fragmentos más relevantes para
          `query` (BM25), en el orden del documento. Sin `query` queda vacío.

        Bloques vacíos = "". El llamador decide cómo envolverlos."""
        folder, topic, terms = self.folder, self.topic, self.terms
        with self._lock:
            pasted = self._pasted
            docs = list(self._docs)
        head = [line for line in (
            f"Curso: {folder}" if folder else "",
            f"Tema de la clase: {topic}" if topic else "",
            f"Términos clave: {terms}" if terms else "") if line]
        blocks = ["\n".join(head)] if head else []

        material = []
        if pasted:
            material.append("=== Notas del curso ===\n" + pasted)
        for d in docs:
            material.append(f"=== Documento «{d['name']}» ===\n{d['text']}")
        if not material:
            return "\n\n".join(blocks), ""
        if sum(len(m) + 2 for m in material) <= budget:
            return "\n\n".join(blocks + material), ""

        # No cabe: mapa (para que el modelo sepa QUÉ documentos existen aunque no los
        # vea enteros) + fragmentos relevantes para la consulta.
        doc_map = ["El material es extenso: aquí solo ves fragmentos. Documentos:"]
        if pasted:
            doc_map.append(f"- Notas del curso ({len(pasted):,} caracteres)")
        for d in docs:
            preview = " ".join(d["text"][:_MAP_PREVIEW * 2].split())[:_MAP_PREVIEW]
            doc_map.append(f"- «{d['name']}» ({len(d['text']):,} caracteres). "
                           f"Empieza: {preview}…")
        stable = "\n\n".join(blocks + ["\n".join(doc_map)])

        variable = ""
        if (query or "").strip():
            room = min(budget, _FRAGMENTS_CAP)
            picked = []
            for h in self._get_index().search(query, top_k=_FRAGMENTS_POOL):
                cost = len(h["source"]) + len(h["text"]) + 6
                if room - cost < 0:
                    break
                picked.append(h)
                room -= cost
            picked.sort(key=lambda h: h.get("pos", 0))   # orden de lectura, no de ranking
            variable = "\n\n".join(f"[{h['source']}]\n{h['text']}" for h in picked)
        return stable, variable

    def has_material(self) -> bool:
        """¿Hay documentos o notas pegadas? (el tema y los términos no cuentan)."""
        with self._lock:
            return bool(self._pasted or self._docs)

    def has_content(self) -> bool:
        return bool(self.folder or self.topic or self.terms or self.has_material())
