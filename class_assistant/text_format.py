"""
text_format.py — Utilidades de texto puras (sin Qt): escapado HTML y markdown mínimo.

Vive aparte de overlay_window para poder probarse sin arrancar PyQt5/qtawesome y para
tener en un solo sitio la lógica delicada de "convertir la respuesta del LLM a HTML seguro".
"""

import re


def esc(text: str) -> str:
    """Escapa los caracteres con significado en HTML. SIEMPRE antes de insertar etiquetas."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ════════════════════════════════════════════════════════════════════════════
#  ★ TU APORTE (modo aprendizaje) — cuánto markdown renderizar en el chat ★
#
#  El LLM responde en markdown (negritas, viñetas, `código`). Sin renderizar, el alumno
#  ve los asteriscos y backticks crudos. Aquí decides QUÉ subconjunto vale la pena
#  convertir a HTML de Qt. Es una decisión de UX (legibilidad ↔ simplicidad), no hay una
#  respuesta única. Considera:
#    · ¿Basta con negrita + viñetas + código en línea, o también títulos, cursiva, enlaces?
#    · SEGURIDAD: escapa SIEMPRE el texto (con esc) ANTES de insertar tus etiquetas, o un
#      "<" del profesor rompería el HTML. Este es el punto delicado del render.
#    · Qt QLabel entiende un HTML limitado (rich text), no CSS completo.
#
#  Abajo hay un punto de partida razonable (negrita, código, viñetas, saltos). AJÚSTALO.
# ════════════════════════════════════════════════════════════════════════════
# Dos paletas: "dark" para la UI (texto claro heredado del widget) y "print" para PDF /
# fondos claros (colores explícitos oscuros sobre blanco). Solo cambian los colores de
# los ELEMENTOS; el color del texto normal lo pone el widget (dark) o el default (print).
_PALETTES = {
    "dark": {"code_bg": "#1b1f28", "code_fg": "#e6e6e6", "sep": "#3a4150",
             "quote_bg": "#262a36", "quote_fg": "#cdd6e0", "th_bg": "#262d3a",
             "th_fg": "#cdd6e0", "td_border": "#3a4150", "head_fg": None},
    "print": {"code_bg": "#f2f2f2", "code_fg": "#111111", "sep": "#bbbbbb",
              "quote_bg": "#f2f2f2", "quote_fg": "#333333", "th_bg": "#e6e6e6",
              "th_fg": "#111111", "td_border": "#bbbbbb", "head_fg": "#111111"},
}


def _inline(html: str, pal) -> str:
    """Marcado en línea sobre texto YA escapado: `código`, **negrita**, *cursiva*."""
    html = re.sub(r"`([^`]+)`",
                  rf'<code style="background:{pal["code_bg"]};'
                  rf' color:{pal["code_fg"]};">\1</code>', html)
    html = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", html)      # antes que la cursiva
    html = re.sub(r"\*([^*\n]+)\*", r"<i>\1</i>", html)
    return html


def _heading(text, level, pal) -> str:
    size = {1: 17, 2: 15}.get(level, 14)
    color = f' color:{pal["head_fg"]};' if pal["head_fg"] else ""
    return (f'<div style="font-size:{size}px;{color} margin-top:10px;"><b>'
            f"{text}</b></div>")


def _table_html(rows, pal) -> str:
    """Tabla markdown (| a | b |) → tabla HTML del subconjunto de Qt. La fila separadora
    |---|---| marca que la primera fila es cabecera."""
    header = None
    body = list(rows)
    if len(body) >= 2 and re.fullmatch(r"[\s|:\-]+", body[1]):
        header = body[0]
        body = body[2:]
    def cells(row):
        return [c.strip() for c in row.strip().strip("|").split("|")]
    out = [f'<table cellspacing="0" cellpadding="5" border="1" width="100%" '
           f'style="border-collapse:collapse; border-color:{pal["td_border"]};">']
    if header is not None:
        out.append("<tr>" + "".join(
            f'<th bgcolor="{pal["th_bg"]}" style="color:{pal["th_fg"]};"><b>'
            f"{_inline(esc(c), pal)}</b></th>" for c in cells(header)) + "</tr>")
    for row in body:
        out.append("<tr>" + "".join(
            f"<td>{_inline(esc(c), pal)}</td>" for c in cells(row)) + "</tr>")
    out.append("</table>")
    return "".join(out)


def md_to_html(text: str, palette: str = "dark") -> str:  # noqa: C901 — un case por construcción de markdown; partirlo no lo haría más claro
    """Convierte markdown a HTML seguro para el subconjunto rich-text de Qt.
    Soporta títulos (#..######), **negrita**, *cursiva*, `código`, bloques ```,
    tablas (| a | b |), citas (>), viñetas (-, *, •), listas numeradas, casillas
    (- [ ] / - [x]) y separadores (---). `palette`: "dark" (UI) o "print" (PDF claro)."""
    pal = _PALETTES.get(palette, _PALETTES["dark"])
    out = []
    code_buf = None      # None = fuera de bloque ```; lista = dentro
    table_buf = []

    def flush_table():
        if table_buf:
            out.append(_table_html(table_buf, pal))
            table_buf.clear()

    for raw in (text or "").split("\n"):
        line = raw.rstrip()
        stripped = line.lstrip()

        # Bloques de código ``` (fórmulas, algoritmos): literales, monoespaciados.
        if stripped.startswith("```"):
            flush_table()
            if code_buf is None:
                code_buf = []
            else:
                body = "<br>".join(esc(ln) or "&nbsp;" for ln in code_buf)
                out.append(f'<table width="100%" cellpadding="7" cellspacing="0">'
                           f'<tr><td bgcolor="{pal["code_bg"]}">'
                           f'<code style="color:{pal["code_fg"]};">{body}</code>'
                           f"</td></tr></table>")
                code_buf = None
            continue
        if code_buf is not None:
            code_buf.append(raw)
            continue

        # Tablas: acumular filas consecutivas que empiezan por |
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            table_buf.append(stripped)
            continue
        flush_table()

        m = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if m:
            out.append(_heading(_inline(esc(m.group(2).strip()), pal),
                                len(m.group(1)), pal))
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            out.append(f'<span style="color:{pal["sep"]};">─────────────</span>')
            continue
        # Cita (>): caja destacada (frases textuales del profesor, ideas clave).
        if stripped.startswith("> ") or stripped == ">":
            quote = stripped[2:] if stripped.startswith("> ") else ""
            out.append(f'<table width="100%" cellpadding="6" cellspacing="0">'
                       f'<tr><td bgcolor="{pal["quote_bg"]}">'
                       f'<i style="color:{pal["quote_fg"]};">'
                       f"{_inline(esc(quote), pal)}</i></td></tr></table>")
            continue
        # Casillas de verificación (pendientes/tareas).
        m = re.match(r"^[-*]\s+\[( |x|X)\]\s+(.*)$", stripped)
        if m:
            mark = "☑" if m.group(1).lower() == "x" else "☐"
            out.append(f"{mark} {_inline(esc(m.group(2)), pal)}")
            continue
        bullet = stripped[:2] in ("- ", "* ", "• ")
        content = stripped[2:] if bullet else line
        html = _inline(esc(content), pal)                      # 1º escapar SIEMPRE
        out.append(("• " + html) if bullet else html)
    flush_table()
    if code_buf is not None:   # ``` sin cerrar: volcar lo acumulado igualmente
        out.append("<br>".join(esc(ln) for ln in code_buf))
    return "<br>".join(out)
