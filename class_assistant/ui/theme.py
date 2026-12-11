"""Estilos Qt compartidos de la interfaz (tema oscuro del overlay)."""

import os
import tempfile

# ── Estilos ────────────────────────────────────────────────────────────────────
_SCROLLBAR = (
    " QScrollBar:vertical { background: transparent; width: 9px; margin: 3px 2px 3px 0; }"
    " QScrollBar::handle:vertical { background: #3a4150; border-radius: 4px; min-height: 26px; }"
    " QScrollBar::handle:vertical:hover { background: #4a5364; }"
    " QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
    " QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
    " QScrollBar:horizontal { height: 0; }")
_BTN_TOP = (
    "QPushButton { background: #2a2e3a; color: #cdd6e0; border: none;"
    " border-radius: 5px; font-size: 13px; }"
    " QPushButton:hover { background: #3a3f4d; }")
_BTN_TOP_ON = (
    "QPushButton { background: #2980B9; color: white; border: none;"
    " border-radius: 5px; font-size: 13px; }")
_BTN_LISTEN_OFF = (
    "QPushButton { background: #27AE60; color: white; border: none;"
    " border-radius: 8px; font-size: 14px; font-weight: bold; }"
    " QPushButton:hover { background: #2ecc71; }")
_BTN_LISTEN_ON = (
    "QPushButton { background: #C0392B; color: white; border: none;"
    " border-radius: 8px; font-size: 14px; font-weight: bold; }"
    " QPushButton:hover { background: #e74c3c; }")
_BTN_PAUSE = (
    "QPushButton { background: #E67E22; color: white; border: none;"
    " border-radius: 8px; font-size: 14px; font-weight: bold; }"
    " QPushButton:hover { background: #f39c12; }")
_BTN_STOP = (
    "QPushButton { background: #3a2226; border: none; border-radius: 8px; }"
    " QPushButton:hover { background: #562e33; }")
_BTN_MIC_OFF = (
    "QPushButton { background: #2a2e3a; color: #cdd6e0; border: none;"
    " border-radius: 8px; font-size: 16px; }"
    " QPushButton:hover { background: #3a3f4d; }")
_BTN_MIC_ON = (
    "QPushButton { background: #8E44AD; color: white; border: none;"
    " border-radius: 8px; font-size: 16px; }")
_BTN_RESCUE = (
    "QPushButton { background: #2a2e3a; color: #ffcc80; border: none;"
    " border-radius: 13px; font-size: 12px; font-weight: bold; }"
    " QPushButton:hover { background: #3a3f4d; }"
    " QPushButton:disabled { color: #8a7a5c; }")
_BTN_FOCUS_OFF = (
    "QPushButton { background: #2a2e3a; color: #cdd6e0; border: none;"
    " border-radius: 13px; font-size: 12px; }"
    " QPushButton:hover { background: #3a3f4d; }")
_BTN_FOCUS_ON = (
    "QPushButton { background: #E67E22; color: white; border: none;"
    " border-radius: 13px; font-size: 12px; font-weight: bold; }")
_BTN_SEND = (
    "QPushButton { background: #2980B9; color: white; border: none;"
    " border-radius: 7px; font-size: 12px; font-weight: bold; padding: 6px 12px; }"
    " QPushButton:hover { background: #3498db; }")
_CHAT_STYLE = (
    "QTextEdit { background: rgba(12,14,20,0.55); color: #e6e6e6;"
    " border: 1px solid #2a2e3a; border-radius: 8px; font-size: 13px; padding: 6px; }"
    + _SCROLLBAR)
_TRANSCRIPT_STYLE = (
    "QTextEdit { background: rgba(30,34,44,0.6); color: #9aa3b0;"
    " border: 1px solid #2a2e3a; border-radius: 8px; font-size: 11px; padding: 4px 6px; }"
    + _SCROLLBAR)
_INPUT_STYLE = (
    "QLineEdit { background: #1b1f29; color: #e6e6e6; border: 1px solid #2a2e3a;"
    " border-radius: 7px; font-size: 13px; padding: 7px 10px; }"
    " QLineEdit:focus { border: 1px solid #2980B9; }")
_MENU_STYLE = (
    "QMenu { background: #1e1e2a; color: white; border: 1px solid #444;"
    " border-radius: 6px; padding: 4px; font-size: 12px; }"
    " QMenu::item { padding: 6px 18px; border-radius: 4px; }"
    " QMenu::item:selected { background: #2980B9; }"
    " QMenu::item:disabled { color: #888; }")
_SLIDER_STYLE = (
    # Ojo (Qt): al estilizar el groove se pierde el centrado vertical por defecto y el
    # asa se corta por arriba. Se centra a mano: alto total 16 = 6 margen + 4 riel + 6,
    # y el asa (12px) desborda -4px a cada lado del riel → 2..14, dentro del widget.
    "QSlider { min-height: 16px; max-height: 16px; background: transparent; }"
    " QSlider::groove:horizontal { background: #2a2e3a; height: 4px; border-radius: 2px;"
    " margin: 6px 0; }"
    " QSlider::sub-page:horizontal { background: #3d5a80; border-radius: 2px;"
    " height: 4px; margin: 6px 0; }"
    " QSlider::handle:horizontal { background: #7fb0ff; width: 12px;"
    " margin: -4px 0; border-radius: 6px; }")
_SETTINGS_STYLE = (
    " QLabel#section { color: #cdd6e0; font-size: 13px; font-weight: bold; background: transparent; }"
    " QLabel#cap { color: #9aa3b0; font-size: 11px; background: transparent; }"
    " QLabel { color: #cdd6e0; background: transparent; }"
    " QComboBox, QLineEdit { background: #11141c; color: #e6e6e6; border: 1px solid #2a2e3a;"
    " border-radius: 7px; padding: 7px 9px; font-size: 12px; }"
    " QLineEdit:focus, QComboBox:focus { border: 1px solid #2980B9; }"
    # Zona de la flecha del desplegable: sin esto Qt pinta ahi su boton nativo, un
    # recuadro que rompe la esquina redondeada de la caja.
    " QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;"
    " width: 26px; border: none; background: transparent; }"
    # Combo editable (curso): su campo de texto interno no lleva caja propia.
    " QComboBox QLineEdit { background: transparent; border: none; padding: 0; }"
    # Campos numéricos: sin esto salen con el aspecto nativo de Windows (fondo blanco y
    # texto negro) en mitad del tema oscuro.
    " QSpinBox { background: #11141c; color: #e6e6e6; border: 1px solid #2a2e3a;"
    " border-radius: 7px; padding: 7px 9px; font-size: 12px; }"
    " QSpinBox:focus { border: 1px solid #2980B9; }"
    " QSpinBox::up-button, QSpinBox::down-button { subcontrol-origin: border; width: 22px;"
    " border: none; background: transparent; }"
    " QSpinBox::up-button { subcontrol-position: top right; margin: 3px 3px 0 0; }"
    " QSpinBox::down-button { subcontrol-position: bottom right; margin: 0 3px 3px 0; }"
    " QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: #2a2e3a;"
    " border-radius: 4px; }"
    " QCheckBox { color: #cdd6e0; font-size: 12px; background: transparent; }"
    " QComboBox QAbstractItemView { background: #1e1e2a; color: #e6e6e6;"
    " selection-background-color: #2980B9; outline: none; }"
    " QScrollArea { background: transparent; border: none; }"
    " QPushButton { background: #2a2e3a; color: #e6e6e6; border: none; border-radius: 8px;"
    " padding: 8px 14px; font-size: 12px; } QPushButton:hover { background: #3a3f4d; }"
    " QPushButton#save { background: #27AE60; color: white; font-weight: 500; }"
    " QPushButton#save:hover { background: #2ecc71; }"
    " QPushButton:disabled { color: #6b7280; }"
    # Acción destructiva (borrar el historial): se distingue del resto.
    " QPushButton#danger { background: transparent; color: #ff8a80;"
    " border: 1px solid #5a2e2e; }"
    " QPushButton#danger:hover { background: #3a2226; }"
    + _SCROLLBAR)

_ARROW_COLOR = "#9aa3b0"
_arrow_style_cache = None


def spin_arrow_style() -> str:
    """Hoja de estilo con las flechas de los QSpinBox y QComboBox. Al estilizar sus
    botones Qt deja de dibujar las flechas nativas, y QSS no sabe pintar triángulos:
    hay que darle una imagen. Se generan una vez (en la carpeta temporal, con variante @2x para pantallas
    escaladas) y se reutilizan. Necesita que exista la QApplication."""
    global _arrow_style_cache
    if _arrow_style_cache is not None:
        return _arrow_style_cache
    from PyQt5.QtCore import QPointF, Qt
    from PyQt5.QtGui import QColor, QPainter, QPixmap, QPolygonF

    folder = os.path.join(tempfile.gettempdir(), "class_assistant_ui")
    os.makedirs(folder, exist_ok=True)
    rules = []
    for name, up in (("up", True), ("down", False)):
        for scale, suffix in ((1, ""), (2, "@2x")):
            w, h = 8 * scale, 5 * scale
            pix = QPixmap(w, h)
            pix.fill(Qt.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(_ARROW_COLOR))
            tip, base = (0.0, float(h)) if up else (float(h), 0.0)
            painter.drawPolygon(QPolygonF([QPointF(w / 2, tip), QPointF(0.0, base),
                                           QPointF(float(w), base)]))
            painter.end()
            pix.save(os.path.join(folder, f"spin_{name}{suffix}.png"))
        path = os.path.join(folder, f"spin_{name}.png").replace("\\", "/")
        rules.append(f" QSpinBox::{name}-arrow {{ image: url({path}); width: 8px; height: 5px; }}")
        if not up:   # la misma flecha sirve para los desplegables
            rules.append(f" QComboBox::down-arrow {{ image: url({path}); width: 8px;"
                         " height: 5px; }")
    _arrow_style_cache = "".join(rules)
    return _arrow_style_cache


_OPACITY_PRESETS = (100, 85, 70, 55, 40)
