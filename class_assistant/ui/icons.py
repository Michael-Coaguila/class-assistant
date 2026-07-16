"""
icons.py — Iconos vectoriales (qtawesome) con el color del tema oscuro.

Uso:
    from class_assistant.icons import icon
    btn.setIcon(icon("fa5s.microphone"))            # color del tema
    btn.setIcon(icon("fa5s.paper-plane", "#ffffff"))  # color concreto

Requiere que exista un QApplication antes de crear cualquier icono (qtawesome lo exige);
por eso se llama en tiempo de construcción de los widgets, no al importar.
"""

import qtawesome as qta

THEME = "#cdd6e0"


def icon(name, color=THEME, **kwargs):
    return qta.icon(name, color=color, **kwargs)


def spin(name, widget, color=THEME):
    """Icono que gira, para estados de 'cargando…'. `widget` es a quién repintar."""
    return qta.icon(name, color=color, animation=qta.Spin(widget))
