"""Tests del guardado/lectura de sesiones (session_store.py), sobre un directorio temporal."""

import os

from class_assistant import session_store
from class_assistant.session_store import (
    SessionStore,
    delete_session,
    export_markdown,
    list_sessions,
    read_session,
    transcript_text,
)


def test_lazy_open_only_on_first_record(tmp_path):
    s = SessionStore(base_dir=str(tmp_path))
    assert s.is_open() is False
    # Un texto vacío no debe abrir la sesión (no crear archivos por ruido).
    s.log_transcript("Prof", "   ")
    assert s.is_open() is False
    s.log_transcript("Prof", "hola clase")
    assert s.is_open() is True
    assert os.path.exists(s.path)


def test_roundtrip_events(tmp_path):
    s = SessionStore(base_dir=str(tmp_path))
    s.start(topic="Redes")
    s.log_transcript("Prof", "qué es TCP")
    s.log_qa("¿y UDP?", "Un protocolo sin conexión.")
    data = read_session(s.path)
    assert data["meta"]["topic"] == "Redes"
    types = [e["type"] for e in data["events"]]
    assert types == ["transcript", "qa"]


def test_transcript_text_reconstructs_lines(tmp_path):
    s = SessionStore(base_dir=str(tmp_path))
    s.start()
    s.log_transcript("Prof", "uno")
    s.log_transcript("Tú", "dos")
    assert transcript_text(s.path) == "Prof: uno\nTú: dos"


def test_corrupt_last_line_is_skipped(tmp_path):
    s = SessionStore(base_dir=str(tmp_path))
    s.start()
    s.log_transcript("Prof", "buena")
    # Simular una caída a mitad de escritura: una línea truncada al final.
    with open(s.path, "a", encoding="utf-8") as f:
        f.write('{"type":"transcript","text":"a media')
    data = read_session(s.path)
    # La línea válida sigue; la corrupta se ignora sin romper la lectura.
    assert any(e.get("text") == "buena" for e in data["events"])


def test_list_sessions_newest_first(tmp_path):
    # Escribir dos archivos con nombres controlados (sin start(), que usaría la hora real).
    for name, topic in [("2026-06-01_100000", "vieja"), ("2026-07-01_100000", "nueva")]:
        s = SessionStore(base_dir=str(tmp_path))
        s._path = os.path.join(str(tmp_path), f"{name}.jsonl")
        s._write({"type": "meta", "started": name, "topic": topic})
    names = [s["name"] for s in list_sessions(base_dir=str(tmp_path))]
    assert names == ["2026-07-01_100000", "2026-06-01_100000"]


def test_export_markdown_and_delete(tmp_path):
    s = SessionStore(base_dir=str(tmp_path))
    s.start(topic="Bio")
    s.log_transcript("Prof", "la fotosíntesis")
    s.log_qa("¿dónde ocurre?", "En los cloroplastos.")
    s.log_summary("Se habló de fotosíntesis.")
    out = os.path.join(str(tmp_path), "export.md")
    export_markdown(s.path, out)
    text = open(out, encoding="utf-8").read()
    assert "## Resumen" in text and "fotosíntesis" in text and "cloroplastos" in text
    assert delete_session(s.path) is True
    assert not os.path.exists(s.path)


# ── Anexado post-cierre (Detener → resumen/Q&A sin sesión fantasma) ──────────────
def test_append_to_closed_session_does_not_create_ghost(tmp_path):
    import glob
    st = session_store.SessionStore(base_dir=str(tmp_path))
    st.start(topic="Clase")
    path = st.path
    st.log_transcript("Prof", "hola")
    st.close()
    assert session_store.append_summary(path, "# Resumen") is True
    assert session_store.append_qa(path, "¿post-clase?", "respuesta") is True
    kinds = [e.get("type") for e in session_store.read_session(path)["events"]]
    assert "summary" in kinds and "qa" in kinds
    assert len(glob.glob(str(tmp_path / "*.jsonl"))) == 1   # sin sesión fantasma


def test_append_to_missing_path_returns_false(tmp_path):
    assert session_store.append_summary(str(tmp_path / "no.jsonl"), "x") is False
    assert session_store.append_summary(None, "x") is False


def test_start_twice_same_second_uses_distinct_files(tmp_path):
    st = session_store.SessionStore(base_dir=str(tmp_path))
    st.start(topic="A")
    p1 = st.path
    st.close()
    st.start(topic="B")
    assert st.path != p1


# ── Carpetas por curso + slug + frontmatter de Obsidian ─────────────────────────
def test_slugify_ascii_no_spaces():
    from class_assistant.session_store import slugify
    assert slugify("Redes de Computadoras") == "Redes-de-Computadoras"
    assert slugify("Programación I: Árboles") == "Programacion-I-Arboles"
    assert slugify("  ") == ""


def test_start_with_course_creates_subfolder(tmp_path):
    import os
    st = session_store.SessionStore(base_dir=str(tmp_path))
    p = st.start(topic="Subnetting", course="Redes de Computadoras")
    assert os.path.dirname(p).endswith(os.path.join("Redes-de-Computadoras"))
    assert "Subnetting" in os.path.basename(p)
    st.log_transcript("Prof", "hola")
    st.close()
    sessions = session_store.list_sessions(base_dir=str(tmp_path))
    assert len(sessions) == 1
    assert sessions[0]["course"] == "Redes de Computadoras"
    assert sessions[0]["topic"] == "Subnetting"


def test_list_sessions_flat_old_session_has_empty_course(tmp_path):
    # sesión "vieja" plana en la raíz
    st = session_store.SessionStore(base_dir=str(tmp_path))
    st.start(topic="X")   # sin course → raíz
    st.log_transcript("Prof", "y")
    st.close()
    s = session_store.list_sessions(base_dir=str(tmp_path))[0]
    assert s["course"] == ""


def test_obsidian_frontmatter_nested_tags():
    from class_assistant.session_store import obsidian_frontmatter
    fm = obsidian_frontmatter("Redes de Computadoras", "Subnetting", "2026-07-07")
    assert fm.startswith("---\n")
    assert "  - clase" in fm
    assert "  - curso/Redes-de-Computadoras" in fm
    assert "  - curso/Redes-de-Computadoras/Subnetting" in fm
    assert 'curso: "Redes de Computadoras"' in fm    # legible, con espacios
    assert 'tema: "Subnetting"' in fm
    assert "fecha: 2026-07-07" in fm


def test_obsidian_frontmatter_without_course_only_clase_tag():
    from class_assistant.session_store import obsidian_frontmatter
    fm = obsidian_frontmatter("", "", "2026-07-07")
    assert "  - clase" in fm and "curso/" not in fm
    assert "curso:" not in fm and "tema:" not in fm


def test_export_markdown_includes_frontmatter(tmp_path):
    st = session_store.SessionStore(base_dir=str(tmp_path))
    p = st.start(topic="Subnetting", course="Redes")
    st.log_transcript("Prof", "una IP tiene 32 bits")
    st.close()
    out = str(tmp_path / "export.md")
    session_store.export_markdown(p, out)
    content = open(out, encoding="utf-8").read()
    assert content.startswith("---\n")
    assert "curso/Redes/Subnetting" in content
    assert "32 bits" in content


# ── Casos límite de slugify/frontmatter (revisión adversarial) ──────────────────
def test_slugify_non_ascii_gets_deterministic_fallback():
    from class_assistant.session_store import slugify
    a = slugify("日本語")
    b = slugify("日本語")
    assert a and a == b and a.startswith("id-")      # no vacío, determinista
    assert slugify("###") .startswith("id-")
    assert slugify("Русский") != slugify("中文")     # cursos distintos → slugs distintos


def test_start_non_ascii_course_still_creates_subfolder(tmp_path):
    import os
    st = session_store.SessionStore(base_dir=str(tmp_path))
    p = st.start(topic="レッスン", course="日本語")
    st.close()
    # el .jsonl NO queda en la raíz: hay una subcarpeta real
    assert os.path.normpath(os.path.dirname(p)) != os.path.normpath(str(tmp_path))
    subs = [d for d in os.listdir(str(tmp_path)) if os.path.isdir(tmp_path / d)]
    assert subs and subs[0].startswith("id-")


def test_obsidian_frontmatter_no_empty_tag_segments():
    from class_assistant.session_store import obsidian_frontmatter
    fm = obsidian_frontmatter("日本語", "レッスン", "2026-07-07")
    assert "curso//" not in fm and "  - curso/\n" not in fm
    assert "  - clase" in fm


def test_obsidian_frontmatter_escapes_quotes_and_backslash():
    from class_assistant.session_store import obsidian_frontmatter
    q, bs = chr(34), chr(92)                       # " y \  (sin ambigüedad de escapes)
    course = "Redes " + q + "avanzadas" + q        # Redes "avanzadas"
    topic = "C" + bs + "ruta"                      # C\ruta  (un backslash)
    fm = obsidian_frontmatter(course, topic, "2026-07-07")
    # comilla → \" ; backslash → \\
    assert "curso: " + q + "Redes " + bs + q + "avanzadas" + bs + q + q in fm
    assert "tema: " + q + "C" + bs + bs + "ruta" + q in fm
    import yaml  # PyYAML está instalado (dependencia de PyQt tooling); round-trip real
    meta = yaml.safe_load(fm.split("---")[1])
    assert meta["curso"] == course and meta["tema"] == topic


# ── Retención y borrado del historial (fase 2) ─────────────────────────────────────

def _sesion_con_mtime(tmp_path, rel, age_days):
    """Crea un .jsonl con la antigüedad pedida (mtime manipulado)."""
    import time
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"type":"meta","started":"2020-01-01T00:00:00"}\n', encoding="utf-8")
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))
    return p


def test_purge_borra_solo_las_viejas_y_las_carpetas_vacias(tmp_path):
    vieja = _sesion_con_mtime(tmp_path, "redes/2020-01-01_000000.jsonl", age_days=120)
    nueva = _sesion_con_mtime(tmp_path, "2026-07-01_100000.jsonl", age_days=5)
    n = session_store.purge_old_sessions(90, base_dir=str(tmp_path))
    assert n == 1
    assert not vieja.exists()
    assert not vieja.parent.exists()   # la carpeta del curso quedó vacía → fuera
    assert nueva.exists()


def test_purge_cero_conserva_todo(tmp_path):
    vieja = _sesion_con_mtime(tmp_path, "2020-01-01_000000.jsonl", age_days=2000)
    assert session_store.purge_old_sessions(0, base_dir=str(tmp_path)) == 0
    assert session_store.purge_old_sessions(None, base_dir=str(tmp_path)) == 0
    assert vieja.exists()


def test_delete_all_sessions_arrasa_el_historial(tmp_path):
    _sesion_con_mtime(tmp_path, "redes/a.jsonl", age_days=1)
    _sesion_con_mtime(tmp_path, "b.jsonl", age_days=1)
    assert session_store.delete_all_sessions(base_dir=str(tmp_path)) == 2
    assert list_sessions(base_dir=str(tmp_path)) == []


def test_store_desactivado_no_escribe_nada(tmp_path):
    s = SessionStore(base_dir=str(tmp_path), enabled=False)
    assert s.start(topic="Redes") is None
    s.log_transcript("Prof", "hola clase")     # _ensure tampoco debe abrir nada
    s.log_qa("¿qué es TCP?", "Un protocolo.")
    assert s.is_open() is False
    assert list(tmp_path.iterdir()) == []      # ni un archivo creado


def test_store_reactivado_vuelve_a_guardar(tmp_path):
    s = SessionStore(base_dir=str(tmp_path), enabled=False)
    s.log_transcript("Prof", "no se guarda")
    s.set_enabled(True)
    s.log_transcript("Prof", "esto sí")
    assert s.is_open() is True
    assert transcript_text(s.path) == "Prof: esto sí"


# ── Búsqueda en el historial (fase 4) ──────────────────────────────────────────────

def test_search_sessions_encuentra_la_clase_correcta(tmp_path):
    redes = SessionStore(base_dir=str(tmp_path))
    redes.start(topic="Subnetting", course="Redes")
    redes.log_transcript("Prof", "la máscara de subred divide la dirección en red y host")
    redes.close()
    cocina = SessionStore(base_dir=str(tmp_path))
    cocina.start(topic="Paella", course="Cocina")
    cocina.log_transcript("Prof", "el arroz se sofríe antes de añadir el caldo")
    cocina.close()

    hits = session_store.search_sessions("mascara de subred", base_dir=str(tmp_path))
    assert hits and hits[0]["topic"] == "Subnetting"
    assert "subred" in hits[0]["snippet"]


def test_search_sessions_dedup_por_sesion_y_busca_en_qa(tmp_path):
    s = SessionStore(base_dir=str(tmp_path))
    s.start(topic="Grafos")
    s.log_transcript("Prof", "hoy veremos recorridos de grafos")
    s.log_qa("¿qué es Dijkstra?", "Un algoritmo de caminos mínimos con pesos positivos.")
    s.log_transcript("Prof", "Dijkstra no admite pesos negativos")
    s.close()

    hits = session_store.search_sessions("dijkstra caminos minimos", base_dir=str(tmp_path))
    assert len(hits) == 1                       # una sesión, aunque matchean varias líneas
    assert "Dijkstra" in hits[0]["snippet"] or "caminos" in hits[0]["snippet"]


def test_search_sessions_sin_resultados(tmp_path):
    assert session_store.search_sessions("nada", base_dir=str(tmp_path)) == []


# ── Resumen diferido: la última clase con contenido que quedó sin resumir ─────

def _clase(tmp_path, name, started, lines, summary=False):
    """Escribe una sesión mínima con `lines` líneas de transcripción."""
    import json
    path = tmp_path / f"{name}.jsonl"
    events = [{"type": "meta", "started": started, "topic": name, "course": "Redes"}]
    events += [{"type": "transcript", "speaker": "Prof", "text": f"línea {i}"}
               for i in range(lines)]
    if summary:
        events.append({"type": "summary", "text": "# Resumen"})
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events),
                    encoding="utf-8")
    return str(path)


def _ahora():
    from datetime import datetime
    return datetime(2026, 10, 13, 9, 0)


def test_pendiente_es_la_ultima_clase_sin_resumen(tmp_path):
    _clase(tmp_path, "lunes", "2026-10-05T19:00:00", 80, summary=True)
    ayer = _clase(tmp_path, "ayer", "2026-10-12T19:00:00", 80)
    found = session_store.latest_without_summary(7, 20, base_dir=str(tmp_path), now=_ahora())
    assert found["path"] == ayer and found["topic"] == "ayer"


def test_si_la_ultima_ya_tiene_resumen_no_se_ofrece_nada(tmp_path):
    _clase(tmp_path, "vieja", "2026-10-10T19:00:00", 80)             # sin resumen, pero…
    _clase(tmp_path, "ayer", "2026-10-12T19:00:00", 80, summary=True)  # …la última sí tiene
    assert session_store.latest_without_summary(
        7, 20, base_dir=str(tmp_path), now=_ahora()) is None


def test_una_prueba_de_microfono_no_tapa_a_la_clase_real(tmp_path):
    ayer = _clase(tmp_path, "ayer", "2026-10-12T19:00:00", 80)
    _clase(tmp_path, "prueba", "2026-10-13T08:55:00", 2)             # más nueva, casi vacía
    found = session_store.latest_without_summary(7, 20, base_dir=str(tmp_path), now=_ahora())
    assert found["path"] == ayer


def test_una_clase_antigua_no_se_ofrece(tmp_path):
    _clase(tmp_path, "hace_un_mes", "2026-09-10T19:00:00", 80)
    assert session_store.latest_without_summary(
        7, 20, base_dir=str(tmp_path), now=_ahora()) is None


def test_sin_sesiones_no_hay_pendiente(tmp_path):
    assert session_store.latest_without_summary(7, 20, base_dir=str(tmp_path)) is None


# ── Purga de arranque: solo con los ajustes del propio usuario ────────────────

class _Ajustes(dict):
    """Ajustes falsos: un dict con el indicador de origen de Settings."""

    def __init__(self, loaded_from_file, **values):
        super().__init__(**values)
        self.loaded_from_file = loaded_from_file


def test_purga_de_arranque_respeta_la_retencion_del_usuario(tmp_path):
    vieja = _sesion_con_mtime(tmp_path, "vieja.jsonl", age_days=120)
    nueva = _sesion_con_mtime(tmp_path, "nueva.jsonl", age_days=5)
    ajustes = _Ajustes(True, session_retention_days=90)
    assert session_store.purge_per_settings(ajustes, base_dir=str(tmp_path)) == 1
    assert not os.path.exists(vieja) and os.path.exists(nueva)


def test_purga_de_arranque_no_borra_con_ajustes_que_no_son_del_usuario(tmp_path):
    # El incidente: ajustes reiniciados (respaldo viejo / por defecto) con retención 90.
    vieja = _sesion_con_mtime(tmp_path, "vieja.jsonl", age_days=120)
    ajustes = _Ajustes(False, session_retention_days=90)
    assert session_store.purge_per_settings(ajustes, base_dir=str(tmp_path)) == 0
    assert os.path.exists(vieja)


def test_purga_de_arranque_con_conservar_todo(tmp_path):
    vieja = _sesion_con_mtime(tmp_path, "vieja.jsonl", age_days=400)
    assert session_store.purge_per_settings(
        _Ajustes(True, session_retention_days=0), base_dir=str(tmp_path)) == 0
    assert os.path.exists(vieja)
