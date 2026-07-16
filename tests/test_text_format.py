"""Tests del render de markdown mínimo y el escapado HTML (text_format.py)."""

from class_assistant.text_format import esc, md_to_html


def test_esc_escapes_html_metacharacters():
    assert esc("a < b & c > d") == "a &lt; b &amp; c &gt; d"


def test_bold_renders():
    assert md_to_html("Hola **mundo**") == "Hola <b>mundo</b>"


def test_inline_code_renders():
    out = md_to_html("Usa `x = 1`")
    assert "<code" in out and "x = 1</code>" in out


def test_bullets_normalize_to_dot():
    assert md_to_html("- uno\n* dos\n• tres") == "• uno<br>• dos<br>• tres"


def test_newlines_become_br():
    assert md_to_html("a\nb") == "a<br>b"


def test_user_text_is_escaped_before_tags_injected():
    # Un "<" del profesor no debe romper el HTML, pero la negrita SÍ debe renderizarse.
    out = md_to_html("2 < 3 y a>b con **negrita**")
    assert "2 &lt; 3 y a&gt;b" in out
    assert "<b>negrita</b>" in out
    # No debe quedar ningún "<" crudo del texto original (solo el de nuestras etiquetas).
    assert "< 3" not in out


def test_empty_and_none_safe():
    assert md_to_html("") == ""
    assert md_to_html(None) == ""


# ── Markdown enriquecido: tablas, bloques de código, citas, casillas, paletas ────
def test_md_table_renders_html_table_with_header():
    from class_assistant.text_format import md_to_html
    h = md_to_html("| Concepto | Definición |\n|---|---|\n| SLA | Acuerdo de nivel |")
    assert "<table" in h and "<th" in h and "<td>" in h
    assert "SLA" in h and "Acuerdo de nivel" in h
    assert "|" not in h.replace("&#124;", "")  # sin pipes crudos


def test_md_fenced_code_block_is_literal_and_mono():
    from class_assistant.text_format import md_to_html
    h = md_to_html("```\nE = m*c**2\n# esto no es titulo\n```")
    assert "<code" in h
    assert "E = m*c**2" in h
    assert "font-size:17px" not in h  # el # dentro del bloque NO es título


def test_md_blockquote_becomes_highlight_box():
    from class_assistant.text_format import md_to_html
    h = md_to_html("> La derivada es la pendiente")
    assert "La derivada es la pendiente" in h
    assert "<table" in h and "<i" in h   # caja con cursiva
    assert "&gt;" not in h.split("La derivada")[0][-20:]


def test_md_checkboxes():
    from class_assistant.text_format import md_to_html
    h = md_to_html("- [ ] leer capítulo 3\n- [x] entregar tarea")
    assert "☐ leer capítulo 3" in h and "☑ entregar tarea" in h


def test_md_print_palette_uses_light_colors():
    from class_assistant.text_format import md_to_html
    dark = md_to_html("`x`\n> cita", palette="dark")
    light = md_to_html("`x`\n> cita", palette="print")
    assert "#1b1f28" in dark and "#1b1f28" not in light
    assert "#f2f2f2" in light


def test_md_unclosed_code_block_does_not_crash():
    from class_assistant.text_format import md_to_html
    h = md_to_html("```\nsin cierre")
    assert "sin cierre" in h
