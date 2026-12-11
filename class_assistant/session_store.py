"""
session_store.py — Guardado y lectura de sesiones de clase (transcripción + preguntas).

Cada sesión es un archivo JSON Lines (`sessions/YYYY-MM-DD_HHMMSS.jsonl`): una entrada
por línea, que se AÑADE al vuelo. Esto hace cada registro O(1) (no reescribimos todo el
archivo en cada línea, como sí conviene en settings.py, que es pequeño). El precio: si la
app cae a mitad de una escritura, solo se corrompe la última línea, que al leer se ignora.

Formato de cada línea (JSON):
  · {"type":"meta","started": <iso>, "topic": <str>}        ← primera línea
  · {"type":"transcript","t": <iso>, "speaker": <str>, "text": <str>}
  · {"type":"qa","t": <iso>, "q": <str>, "a": <str>}
  · {"type":"summary","t": <iso>, "text": <str>}

Funciones de módulo (`list_sessions`, `read_session`, `export_markdown`, `delete_session`)
sirven al explorador de sesiones y al resumen; la clase `SessionStore` es el escritor vivo.
"""

import glob
import hashlib
import json
import logging
import os
import re
import time
import unicodedata
from datetime import datetime

from class_assistant.settings import _data_path

_log = logging.getLogger(__name__)

_SESSIONS_DIRNAME = "sessions"


def slugify(name: str) -> str:
    """Nombre seguro para carpetas y tags jerárquicos de Obsidian: sin acentos ni
    espacios (los tags de Obsidian no admiten espacios), solo [A-Za-z0-9-]. Un nombre
    vacío da "" (sin curso); un nombre no vacío que se reduce a "" (otro alfabeto —
    日本語, Русский — o solo símbolos) recibe un slug DETERMINISTA por hash, para que
    SIEMPRE haya subcarpeta y los tags nunca queden con segmentos vacíos ('curso//tema')."""
    raw = (name or "").strip()
    if not raw:
        return ""
    text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")
    if not text:
        text = "id-" + hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    return text[:60]


def _yaml_str(s: str) -> str:
    """Escalar YAML entre comillas, escapando backslash y comilla (texto libre del
    usuario podría llevar comillas y romper todo el frontmatter)."""
    return '"' + (s or "").replace("\\", "\\\\").replace('"', '\\"') + '"'


def obsidian_frontmatter(course, topic, fecha) -> str:
    """Frontmatter YAML con tags JERÁRQUICOS para que Obsidian anide curso→tema y enlace
    los documentos entre sí ('cerebro' de clases). Los tags van slugificados (sin espacios,
    que Obsidian no admite); curso/tema quedan legibles como campos aparte."""
    course = (course or "").strip()
    topic = (topic or "").strip()
    tags = ["clase"]
    if course:
        cs = slugify(course)
        tags.append(f"curso/{cs}")
        if topic:
            tags.append(f"curso/{cs}/{slugify(topic)}")
    lines = ["---", "tags:"]
    lines += [f"  - {t}" for t in tags]
    if course:
        lines.append(f"curso: {_yaml_str(course)}")
    if topic:
        lines.append(f"tema: {_yaml_str(topic)}")
    lines += [f"fecha: {fecha}", "---", "", ""]
    return "\n".join(lines)


def _sessions_dir(course=None) -> str:
    base = _data_path(_SESSIONS_DIRNAME)
    slug = slugify(course) if course else ""
    return os.path.join(base, slug) if slug else base


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class SessionStore:
    """Escritor de la sesión activa. Se abre perezosamente en el primer registro para no
    crear archivos vacíos si el usuario solo abre la app sin escuchar."""

    def __init__(self, base_dir=None, enabled=True):
        self._base = base_dir or _data_path(_SESSIONS_DIRNAME)
        self._path = None
        self._started = None
        self._enabled = bool(enabled)

    # ── Ciclo de vida ────────────────────────────────────────────────────────────
    def is_open(self) -> bool:
        return self._path is not None

    def set_enabled(self, enabled: bool):
        """Con el guardado desactivado no se abren sesiones NUEVAS. Una sesión ya
        abierta sigue hasta Detener: cortar el archivo a mitad de clase dejaría
        media clase huérfana en disco."""
        self._enabled = bool(enabled)

    @property
    def path(self):
        return self._path

    def start(self, topic="", course="") -> str | None:
        """Abre una sesión nueva (cierra implícitamente la anterior). Se guarda en la
        subcarpeta del curso (sessions/<curso>/) y el nombre incluye fecha_hora_tema para
        que dos clases del mismo día no colisionen. Devuelve la ruta (o None con el
        guardado desactivado en los ajustes)."""
        if not self._enabled:
            return None
        course = (course or "").strip()
        topic = (topic or "").strip()
        folder = os.path.join(self._base, slugify(course)) if course else self._base
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            _log.warning("No se pudo crear la carpeta de sesiones: %s", e)
        self._started = datetime.now()
        stamp = self._started.strftime("%Y-%m-%d_%H%M%S")
        tslug = slugify(topic)
        base_name = f"{stamp}_{tslug}" if tslug else stamp
        path = os.path.join(folder, f"{base_name}.jsonl")
        # Unicidad: Detener+Escuchar dentro del mismo segundo no debe reusar el archivo.
        n = 2
        while os.path.exists(path):
            path = os.path.join(folder, f"{base_name}-{n}.jsonl")
            n += 1
        self._path = path
        self._write({"type": "meta", "started": self._started.isoformat(timespec="seconds"),
                     "topic": topic, "course": course})
        return self._path

    def _ensure(self, topic=""):
        if self._path is None:
            self.start(topic)

    def close(self):
        self._path = None
        self._started = None

    # ── Registro (append O(1)) ───────────────────────────────────────────────────
    def log_transcript(self, speaker, text):
        text = (text or "").strip()
        if not text:
            return
        self._ensure()
        self._write({"type": "transcript", "t": _now_iso(),
                     "speaker": speaker or "", "text": text})

    def log_qa(self, question, answer):
        answer = (answer or "").strip()
        if not answer:
            return
        self._ensure()
        self._write({"type": "qa", "t": _now_iso(),
                     "q": (question or "").strip(), "a": answer})

    def log_summary(self, text):
        text = (text or "").strip()
        if not text:
            return
        self._ensure()
        self._write({"type": "summary", "t": _now_iso(), "text": text})

    def _write(self, obj):
        if self._path is None:
            return
        try:
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001
            _log.warning("No se pudo escribir en la sesión: %s", e)


# ── Anexado a una sesión YA CERRADA ────────────────────────────────────────────────
# Tras Detener (fin de la clase) el usuario puede seguir preguntando o pedir el resumen;
# esos eventos pertenecen a ESA clase. Usar log_* del SessionStore cerrado abriría una
# sesión fantasma nueva (por _ensure), así que se anexa directamente al archivo.
def append_event(path, obj) -> bool:
    if not path or not os.path.exists(path):
        return False
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        return True
    except Exception as e:  # noqa: BLE001
        _log.warning("No se pudo anexar a la sesión %s: %s", path, e)
        return False


def append_summary(path, text) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    return append_event(path, {"type": "summary", "t": _now_iso(), "text": text})


def append_qa(path, question, answer) -> bool:
    answer = (answer or "").strip()
    if not answer:
        return False
    return append_event(path, {"type": "qa", "t": _now_iso(),
                               "q": (question or "").strip(), "a": answer})


def append_transcript(path, speaker, text) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    return append_event(path, {"type": "transcript", "t": _now_iso(),
                               "speaker": speaker or "", "text": text})


# ── Lectura / listado / exportación (para el explorador y el resumen) ─────────────
def list_sessions(base_dir=None):
    """Lista las sesiones (más recientes primero) con metadatos ligeros. Recorre las
    subcarpetas de curso; el curso sale de la meta o, si falta, del nombre de la carpeta."""
    d = base_dir or _data_path(_SESSIONS_DIRNAME)
    out = []
    for path in glob.glob(os.path.join(d, "**", "*.jsonl"), recursive=True):
        try:
            meta = _read_meta(path)
            parent = os.path.basename(os.path.dirname(path))
            folder = "" if os.path.normpath(os.path.dirname(path)) == os.path.normpath(d) \
                else parent
            out.append({
                "path": path,
                "name": os.path.splitext(os.path.basename(path))[0],
                "started": meta.get("started", ""),
                "topic": meta.get("topic", ""),
                "course": meta.get("course") or folder,
                "size": os.path.getsize(path),
            })
        except Exception as e:  # noqa: BLE001
            _log.warning("No se pudo leer la sesión %s: %s", path, e)
    # Orden: por hora de inicio (o nombre) desc; más recientes primero.
    out.sort(key=lambda s: (s["started"] or s["name"]), reverse=True)
    return out


def _iter_events(path):
    """Itera las entradas válidas de un .jsonl, saltando líneas corruptas (última línea
    truncada por una caída, p. ej.)."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:  # noqa: BLE001
                continue


def _read_meta(path) -> dict:
    for ev in _iter_events(path):
        if ev.get("type") == "meta":
            return ev
        break   # meta es siempre la primera línea; si no está, no seguimos buscando
    return {}


def read_session(path) -> dict:
    """Devuelve {'meta': {...}, 'events': [...]} con todas las entradas de la sesión."""
    meta: dict = {}
    events: list = []
    for ev in _iter_events(path):
        if ev.get("type") == "meta" and not meta:
            meta = ev
        else:
            events.append(ev)
    return {"meta": meta, "events": events}


def transcript_text(path) -> str:
    """Reconstruye la transcripción (líneas 'Hablante: texto') para pasarla al LLM."""
    lines = []
    for ev in _iter_events(path):
        if ev.get("type") == "transcript":
            sp = ev.get("speaker") or ""
            lines.append(f"{sp}: {ev['text']}" if sp else ev["text"])
    return "\n".join(lines)


def latest_without_summary(max_age_days, min_lines, base_dir=None, now=None):
    """La clase más reciente con contenido, si aún NO tiene resumen (para ofrecerlo al
    día siguiente). Devuelve su entrada de `list_sessions` o None.

    Las sesiones casi vacías (pruebas de micro, arranques en falso) se saltan: no deben
    tapar a la clase real que quedó sin resumir. Solo se mira la última con contenido —
    si esa ya tiene resumen no se ofrece nada, aunque haya otras más viejas sin él."""
    now = now or datetime.now()
    for s in list_sessions(base_dir):
        try:
            started = datetime.fromisoformat(s["started"])
        except (TypeError, ValueError):
            continue
        if (now - started).days > max_age_days:
            return None   # vienen de más nueva a más vieja: el resto es aún más antiguo
        lines, has_summary = 0, False
        for ev in _iter_events(s["path"]):
            if ev.get("type") == "transcript":
                lines += 1
            elif ev.get("type") == "summary":
                has_summary = True
        if lines >= min_lines:
            return None if has_summary else s
    return None


def export_markdown(path, out_path):
    """Vuelca la sesión a un .md legible (transcripción + preguntas + resumen), con
    frontmatter de Obsidian derivado de la meta (curso/tema/fecha + tags jerárquicos)."""
    data = read_session(path)
    meta = data["meta"]
    # Curso: de la meta o, si falta (sesiones viejas), del nombre de la carpeta.
    course = meta.get("course") or os.path.basename(os.path.dirname(path))
    if os.path.normpath(os.path.dirname(path)) == os.path.normpath(
            _data_path(_SESSIONS_DIRNAME)):
        course = meta.get("course", "")   # sesión plana en la raíz: sin curso
    fecha = (meta.get("started", "") or "")[:10]
    front = obsidian_frontmatter(course, meta.get("topic", ""), fecha)
    md = [front.rstrip("\n"), "", f"# Sesión de clase — {meta.get('started', '')}"]
    if meta.get("topic"):
        md.append(f"**Tema:** {meta['topic']}\n")
    summaries = [e for e in data["events"] if e.get("type") == "summary"]
    if summaries:
        md.append("## Resumen\n")
        for s in summaries:
            md.append(s["text"] + "\n")
    md.append("## Transcripción\n")
    for e in data["events"]:
        if e.get("type") == "transcript":
            sp = e.get("speaker") or ""
            md.append(f"- **{sp}:** {e['text']}" if sp else f"- {e['text']}")
        elif e.get("type") == "qa":
            md.append(f"\n> **Pregunta:** {e.get('q', '')}\n>\n> **Respuesta:** {e.get('a', '')}\n")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    return out_path


def delete_session(path):
    try:
        os.remove(path)
        return True
    except Exception as e:  # noqa: BLE001
        _log.warning("No se pudo borrar la sesión %s: %s", path, e)
        return False


# ── Búsqueda en el historial (fase 4; reusa el BM25 del retrieval) ─────────────────
def search_sessions(query, base_dir=None, top_k=10) -> list:
    """Busca en TODO el historial (transcripciones, preguntas y resúmenes) y devuelve
    las sesiones ordenadas por relevancia, cada una con su pasaje más relevante:
    [{...metadatos de list_sessions..., "snippet": str}]. Local y sin red (BM25)."""
    from class_assistant import retrieval

    sessions = list_sessions(base_dir)
    chunks = []
    for s in sessions:
        try:
            for ev in _iter_events(s["path"]):
                kind = ev.get("type")
                if kind == "transcript" or kind == "summary":
                    text = (ev.get("text") or "").strip()
                elif kind == "qa":
                    text = f"{ev.get('q', '')} {ev.get('a', '')}".strip()
                else:
                    continue
                if text:
                    chunks.append({"source": s["path"], "text": text})
        except OSError as e:
            _log.warning("No se pudo leer %s al buscar: %s", s["path"], e)
    hits = retrieval.MaterialIndex(chunks).search(query, top_k=top_k * 3)
    by_path = {s["path"]: s for s in sessions}
    out, seen = [], set()
    for h in hits:
        path = h["source"]
        if path in seen:
            continue
        seen.add(path)
        result = dict(by_path[path])
        result["snippet"] = h["text"][:200]
        out.append(result)
        if len(out) >= top_k:
            break
    return out


# ── Retención y borrado del historial (fase 2) ─────────────────────────────────────
def _remove_empty_course_dirs(base):
    """Quita las subcarpetas de curso que quedaron vacías tras borrar sesiones."""
    for entry in glob.glob(os.path.join(base, "*")):
        if os.path.isdir(entry):
            try:
                os.rmdir(entry)   # solo cae si está vacía; con contenido lanza y se ignora
            except OSError:
                pass


def purge_old_sessions(retention_days, base_dir=None) -> int:
    """Borra las sesiones más viejas que `retention_days` (0/None = conservar todo).

    Se compara el mtime (no la meta): sobrevive a archivos con la primera línea
    corrupta y refleja la última escritura real. Devuelve cuántas se borraron."""
    days = int(retention_days or 0)
    if days <= 0:
        return 0
    base = base_dir or _data_path(_SESSIONS_DIRNAME)
    cutoff = time.time() - days * 86400
    removed = 0
    for path in glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        except OSError as e:
            _log.warning("No se pudo purgar la sesión %s: %s", path, e)
    _remove_empty_course_dirs(base)
    if removed:
        _log.warning("Retención: %d clase(s) con más de %d días borradas.", removed, days)
    return removed


def purge_per_settings(settings, base_dir=None) -> int:
    """Purga de arranque: aplica la retención que el USUARIO configuró. Si los ajustes
    no salieron de su archivo (se cargó un respaldo viejo o los valores por defecto) no
    se borra nada: el 2026-10-13 unos ajustes reiniciados por error traían la retención
    por defecto de entonces (90 días) y la app borró 30 clases al arrancar."""
    if not getattr(settings, "loaded_from_file", False):
        return 0
    return purge_old_sessions(settings.get("session_retention_days", 0), base_dir)


def delete_all_sessions(base_dir=None) -> int:
    """Borra TODO el historial de clases (los .md exportados no se tocan).
    Devuelve cuántos archivos se borraron."""
    base = base_dir or _data_path(_SESSIONS_DIRNAME)
    removed = 0
    for path in glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True):
        try:
            os.remove(path)
            removed += 1
        except OSError as e:
            _log.warning("No se pudo borrar la sesión %s: %s", path, e)
    _remove_empty_course_dirs(base)
    return removed
