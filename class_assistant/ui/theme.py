"""Estilos Qt compartidos de la interfaz (tema oscuro del overlay)."""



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
    " QComboBox QAbstractItemView { background: #1e1e2a; color: #e6e6e6;"
    " selection-background-color: #2980B9; outline: none; }"
    " QScrollArea { background: transparent; border: none; }"
    " QPushButton { background: #2a2e3a; color: #e6e6e6; border: none; border-radius: 8px;"
    " padding: 8px 14px; font-size: 12px; } QPushButton:hover { background: #3a3f4d; }"
    " QPushButton#save { background: #27AE60; color: white; font-weight: 500; }"
    " QPushButton#save:hover { background: #2ecc71; }"
    + _SCROLLBAR)

_OPACITY_PRESETS = (100, 85, 70, 55, 40)
