"""retrieval.py — Búsqueda local en el material del curso (BM25, fase 3).

Hasta ahora el material entraba al LLM por "stuffing": los primeros 6000
caracteres y el resto truncado. Con material largo (un sílabo + 2 PDFs) eso
significa responder con el índice del documento en vez del capítulo relevante.

Aquí se trocea el material en fragmentos (~500 caracteres, por párrafos, con una
frase de solape para no cortar ideas) y se rankean con BM25 (rank-bm25: puro
Python, cero peso en el instalador) usando como consulta la pregunta del alumno
o las últimas líneas de la clase. La normalización es deliberadamente simple
para español: minúsculas, sin tildes y sin palabras vacías frecuentes.
"""

import re
import unicodedata

_CHUNK_TARGET = 500     # tamaño objetivo por fragmento (caracteres)
_CHUNK_MAX = 800        # tope duro: un párrafo enorme se parte por frases

# Palabras vacías mínimas del español: las justas para que BM25 no rankee por
# "de/la/que". Una lista larga no mejora el ranking y sí arriesga borrar señal.
_STOPWORDS = frozenset(
    ("a al algo como con cual cuando de del donde el ella ellas ellos en entre era eran "
     "es esa ese eso esta este esto hay la las le les lo los mas más mi muy no nos o os "
     "para pero por que qué se sin sobre son su sus también te tiene tienen tu un una "
     "unas unos y ya").split())


def normalize_tokens(text: str) -> list:
    """Minúsculas, sin tildes (NFKD; la ñ también cae a n — da igual: consulta y
    material se normalizan IGUAL), tokens alfanuméricos, sin stopwords ni tokens de
    1 carácter. "Máscara de subred" → ["mascara", "subred"]."""
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return [t for t in re.split(r"[^a-z0-9]+", text)
            if len(t) > 1 and t not in _STOPWORDS]


def _sentences(text: str) -> list:
    """Corte por frases tosco pero suficiente para el solape (., ?, !, saltos)."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_text(text: str, source: str = "") -> list:
    """Trocea un texto en fragmentos [{"source", "text"}] de ~_CHUNK_TARGET chars.

    Se agrupan párrafos completos mientras quepan; un párrafo que excede el tope
    se parte por frases. Cada fragmento arrastra la última frase del anterior
    (solape) para que una idea cortada siga encontrable desde ambos lados."""
    text = (text or "").strip()
    if not text:
        return []
    # Párrafos por líneas en blanco; los PDF suelen venir con saltos simples, así
    # que un "párrafo" gigante sin líneas en blanco se subdivide por frases abajo.
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    units = []
    for p in paragraphs:
        if len(p) <= _CHUNK_MAX:
            units.append(p)
        else:
            acc = ""
            for s in _sentences(p):
                if acc and len(acc) + len(s) + 1 > _CHUNK_TARGET:
                    units.append(acc)
                    acc = s
                else:
                    acc = f"{acc} {s}".strip()
            if acc:
                units.append(acc)

    chunks, acc = [], ""
    for u in units:
        if acc and len(acc) + len(u) + 1 > _CHUNK_TARGET:
            chunks.append(acc)
            tail = _sentences(acc)
            acc = (tail[-1] + "\n" if tail else "") + u   # solape: última frase
        else:
            acc = f"{acc}\n{u}".strip() if acc else u
    if acc:
        chunks.append(acc)
    return [{"source": source, "text": c} for c in chunks]


class MaterialIndex:
    """Índice BM25 sobre los fragmentos del material. Inmutable: el material
    cambia poco y CourseContext lo reconstruye (perezosamente) al cambiar."""

    def __init__(self, chunks: list):
        self._chunks = list(chunks)
        self._bm25 = None
        tokenized = [normalize_tokens(c["text"]) for c in self._chunks]
        self._token_sets = [set(t) for t in tokenized]
        # BM25Okapi divide por el nº de documentos: no acepta corpus vacío.
        if any(tokenized):
            from rank_bm25 import BM25Okapi
            self._bm25 = BM25Okapi(tokenized)

    def __len__(self):
        return len(self._chunks)

    def search(self, query: str, top_k: int = 6) -> list:
        """Fragmentos relevantes para la consulta, mejores primero.

        Un fragmento califica por score BM25 > 0 o, como respaldo, por compartir
        algún token con la consulta: con corpus diminutos (2 docs) el IDF de un
        término presente en la mitad de ellos es exactamente 0 y el score solo
        no basta. Sin ningún solape, no hay resultados (nunca ruido)."""
        tokens = normalize_tokens(query)
        if self._bm25 is None or not tokens:
            return []
        scores = self._bm25.get_scores(tokens)
        qset = set(tokens)
        candidates = [i for i in range(len(scores))
                      if scores[i] > 0 or (qset & self._token_sets[i])]
        candidates.sort(key=lambda i: (scores[i], len(qset & self._token_sets[i])),
                        reverse=True)
        return [self._chunks[i] for i in candidates[:top_k]]


# Marca que course_context inserta al extraer un PDF, delante del texto de cada página.
PAGE_MARK = "[Página {n}]"
# Ídem para las diapositivas de un PowerPoint y las hojas de un Excel.
SLIDE_MARK = "[Diapositiva {n}]"
SHEET_MARK = "[Hoja: {name}]"
_MARK_RE = re.compile(r"^\[(Página|Diapositiva) (\d+)\]\s*$|^\[Hoja: (.+?)\]\s*$", re.M)


def _location(mark) -> str:
    """Cómo se cita el tramo que abre una marca: «p. 3», «diapositiva 3», «hoja Notas»."""
    if mark.group(3):
        return f"hoja {mark.group(3)}"
    return f"{'p.' if mark.group(1) == 'Página' else 'diapositiva'} {mark.group(2)}"


def split_pages(text: str) -> list:
    """Parte un texto por sus marcas de página/diapositiva/hoja en
    [(ubicación|None, texto)]. Sin marcas (Word, TXT, notas pegadas) devuelve un
    único tramo sin ubicación."""
    text = text or ""
    out: list = []
    location, start = None, 0
    for mark in _MARK_RE.finditer(text):
        if text[start:mark.start()].strip():
            out.append((location, text[start:mark.start()]))
        location, start = _location(mark), mark.end()
    if text[start:].strip():
        out.append((location, text[start:]))
    return out


def build_index(pasted: str, docs: list) -> MaterialIndex:
    """Índice del material completo: texto pegado + documentos [{"name","text"}].

    Los fragmentos de un PDF no cruzan páginas y llevan la suya en `source`, para
    que el LLM pueda citar «documento, p. N». Cada fragmento guarda además su
    posición (`pos`) en el material: así los elegidos se pueden presentar en el
    orden del documento y no en el del ranking."""
    chunks = chunk_text(pasted, source="Notas del curso")
    for d in docs:
        name = f"Documento «{d.get('name', '')}»"
        for location, text in split_pages(d.get("text", "")):
            chunks += chunk_text(text, source=f"{name}, {location}" if location else name)
    for pos, c in enumerate(chunks):
        c["pos"] = pos
    return MaterialIndex(chunks)
