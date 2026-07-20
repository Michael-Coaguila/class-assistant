"""
course_context.py — Contexto del curso para mejorar transcripción y respuestas.

El contexto ayuda en DOS frentes:
  · STT: `stt_hotwords()` da SOLO los términos técnicos como sesgo del vocabulario
    (hotwords en local, keyterm/prompt en la nube). No se usa como `initial_prompt`
    porque Whisper lo regurgita en los silencios (el TEMA "se decía" solo). `echo_phrases()`
    da las frases que, si aparecen solas, son ese eco del sesgo y hay que descartar.
  · LLM: `llm_context()` arma un bloque (tema + términos + texto pegado + documentos) que
    se inyecta en los prompts del asistente para que responda con precisión.

Persistencia: tema/términos viven en settings (cortos); el material largo (texto pegado +
texto extraído de documentos) se guarda en un JSON aparte junto al ejecutable.

Seguridad de hilos: el hilo principal (GUI) muta el material (add_document/clear/paste/
reload) mientras los workers del LLM lo LEEN en `llm_context()`. Por eso `_docs`/`_pasted`
se protegen con un Lock y se reasignan (no se mutan en sitio).
"""

import json
import logging
import os
import threading

from class_assistant import retrieval
from class_assistant.settings import _data_path

_log = logging.getLogger(__name__)

_MATERIAL_FILE = "class_assistant_course.json"
_STT_PROMPT_CAP = 900        # ~150 tokens, bajo el límite ~224 del initial_prompt de Whisper
_LLM_CONTEXT_CAP = 6000      # tope del bloque que se inyecta al LLM
_DOC_TEXT_CAP = 20000        # texto guardado por documento (acota memoria/disco)
_MAX_DOCS = 25               # nº máximo de documentos guardados
_RETRIEVAL_TOP_K = 6         # fragmentos BM25 por consulta (antes del recorte por chars)


def _extract_text(path: str) -> str:
    """Extrae texto de .txt/.md/.pdf/.docx. Lanza ValueError si el formato no es soportado."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".txt", ".md", ""):
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if ext == ".docx":
        import docx
        doc = docx.Document(path)
        return "\n".join(p.text for p in doc.paragraphs)
    raise ValueError(f"Formato no soportado: {ext or '(sin extensión)'}")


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

    def add_document(self, path: str) -> str:
        """Extrae el texto de un documento y lo añade. Devuelve el nombre; lanza al fallar."""
        name = os.path.basename(path)
        text = (_extract_text(path) or "").strip()   # I/O fuera del lock
        if not text:
            raise ValueError("No se pudo extraer texto (¿PDF escaneado o solo imágenes?).")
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

    def llm_context(self, query=None, max_chars=_LLM_CONTEXT_CAP) -> str:
        """Bloque de contexto para el LLM. Con `query` (la pregunta del alumno o las
        últimas líneas de la clase) y material que NO cabe entero, se seleccionan los
        fragmentos más relevantes por BM25 en vez de truncar los primeros N chars."""
        # Instantánea coherente: fija tema/términos/material UNA vez, para que el GUI no
        # los cambie a mitad de construir el bloque (mezclando valores viejos y nuevos).
        folder, topic, terms = self.folder, self.topic, self.terms
        with self._lock:
            pasted = self._pasted
            docs = list(self._docs)
        chunks = []
        if folder:
            chunks.append(f"Curso: {folder}")
        if topic:
            chunks.append(f"Tema de la clase: {topic}")
        if terms:
            chunks.append(f"Términos clave: {terms}")
        header_len = sum(len(c) + 2 for c in chunks)

        material = []
        if pasted:
            material.append("Notas del curso:\n" + pasted)
        for d in docs:
            material.append(f"Documento «{d['name']}»:\n{d['text']}")
        material_len = sum(len(m) + 2 for m in material)

        if material and header_len + material_len > max_chars and (query or "").strip():
            # Material largo + consulta: retrieval en vez de truncado ciego.
            hits = self._get_index().search(query, top_k=_RETRIEVAL_TOP_K)
            budget = max_chars - header_len
            picked = []
            for h in hits:
                frag = f"{h['source']} (fragmento relevante):\n{h['text']}"
                if budget - len(frag) - 2 < 0:
                    break
                picked.append(frag)
                budget -= len(frag) + 2
            if picked:
                chunks += picked
                chunks.append("[…mostrando solo los fragmentos del material más "
                              "relevantes para la consulta…]")
                return "\n\n".join(chunks).strip()
            # Sin resultados (consulta sin señal): caer al stuffing de siempre.

        chunks += material
        block = "\n\n".join(chunks).strip()
        if len(block) > max_chars:
            block = block[:max_chars] + "\n[…material truncado…]"
        return block

    def has_content(self) -> bool:
        with self._lock:
            material = bool(self._pasted or self._docs)
        return bool(self.folder or self.topic or self.terms or material)
