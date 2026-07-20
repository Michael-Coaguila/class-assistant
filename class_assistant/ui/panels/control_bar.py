"""Barra de controles del overlay (extraída de overlay.py).

Agrupa las tres filas superiores: cabecera (título · píldora REC · menú ⋯ ·
plegar · ocultar), fila hero (Escuchar/Pausar · Detener · micrófono) y barra
de herramientas (Rescate · Modo focus · captura de diapositiva). Solo emite
señales de clic; el estado (máquina idle/listening/paused, toggles) vive en el
overlay, que fija los visuales vía apply_state/set_mic/set_focus/…
"""

from PyQt5.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from class_assistant.ui.icons import icon
from class_assistant.ui.theme import (
    _BTN_FOCUS_OFF,
    _BTN_FOCUS_ON,
    _BTN_LISTEN_OFF,
    _BTN_MIC_OFF,
    _BTN_MIC_ON,
    _BTN_PAUSE,
    _BTN_RESCUE,
    _BTN_STOP,
    _BTN_TOP,
)


class ControlBar(QWidget):
    """Controles superiores del overlay; emite clics, sin lógica de sesión."""

    menu_clicked = pyqtSignal()
    collapse_clicked = pyqtSignal()
    hide_clicked = pyqtSignal()
    listen_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()
    mic_clicked = pyqtSignal()
    rescue_clicked = pyqtSignal()
    focus_clicked = pyqtSignal()
    slide_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dot_on = True
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)   # mismo espaciado que tenía el layout raíz del overlay

        self._top_bar = QWidget(self)
        top = QHBoxLayout(self._top_bar)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)

        cap = QLabel()
        cap.setPixmap(icon("fa5s.graduation-cap", "#7fb0ff").pixmap(16, 16))
        cap.setStyleSheet("background: transparent;")
        top.addWidget(cap)
        title = QLabel("Asistente de clase")
        title.setToolTip("Arrastra esta barra para mover la ventana")
        title.setStyleSheet(
            "color: #cdd6e0; font-size: 12px; font-weight: 500; background: transparent;")
        top.addWidget(title)

        # Píldora "● REC": indicador de grabación (reemplaza al punto suelto de la fila hero)
        self._rec_pill = QWidget()
        self._rec_pill.setStyleSheet("QWidget { background: #2a1c1c; border-radius: 9px; }")
        pl = QHBoxLayout(self._rec_pill)
        pl.setContentsMargins(8, 2, 8, 2)
        pl.setSpacing(4)
        self._rec_dot = QLabel("●")
        self._rec_dot.setStyleSheet("color: #e74c3c; font-size: 9px; background: transparent;")
        pl.addWidget(self._rec_dot)
        self._rec_lbl = QLabel("REC")   # muta a "PAUSA" en el estado pausado
        self._rec_lbl.setStyleSheet(
            "color: #ff8a80; font-size: 10px; font-weight: 600; background: transparent;")
        pl.addWidget(self._rec_lbl)
        self._rec_pill.setVisible(False)
        top.addWidget(self._rec_pill)
        top.addStretch(1)

        # Barra mínima: menú ⋯ (todo lo esporádico vive ahí, con texto) · plegar · cerrar
        self._menu_btn = self._mini_button("fa5s.ellipsis-h", "Más opciones",
                                           self.menu_clicked.emit)
        top.addWidget(self._menu_btn)
        top.addWidget(self._mini_button("fa5s.window-minimize", "Plegar a un icono flotante",
                                        self.collapse_clicked.emit))
        top.addWidget(self._mini_button("fa5s.times", "Ocultar (Ctrl+Shift+A para volver)",
                                        self.hide_clicked.emit))
        root.addWidget(self._top_bar)

        # Fila hero (el estado de grabación lo indica la píldora REC de la cabecera)
        listen_row = QHBoxLayout()
        listen_row.setSpacing(8)
        self._listen_btn = QPushButton("  Escuchar")
        self._listen_btn.setIcon(icon("fa5s.play", "#ffffff"))
        self._listen_btn.setMinimumHeight(40)
        self._listen_btn.setFocusPolicy(Qt.NoFocus)
        self._listen_btn.setStyleSheet(_BTN_LISTEN_OFF)
        self._listen_btn.clicked.connect(self.listen_clicked.emit)
        listen_row.addWidget(self._listen_btn, 1)
        # Detener (fin de LA CLASE): cuadrado de icono, gemelo del botón de micrófono,
        # para que la fila se lea como un set consistente. Visible con grabación activa.
        self._stop_btn = QPushButton()
        self._stop_btn.setIcon(icon("fa5s.stop", "#ff8a80"))
        self._stop_btn.setIconSize(QSize(15, 15))
        self._stop_btn.setFixedSize(44, 40)
        self._stop_btn.setFocusPolicy(Qt.NoFocus)
        self._stop_btn.setToolTip("Detener la clase: cierra la sesión y ofrece el resumen")
        self._stop_btn.setStyleSheet(_BTN_STOP)
        self._stop_btn.clicked.connect(self.stop_clicked.emit)
        self._stop_btn.setVisible(False)
        listen_row.addWidget(self._stop_btn)
        self._mic_btn = QPushButton()
        self._mic_btn.setIcon(icon("fa5s.microphone", "#cdd6e0"))
        self._mic_btn.setIconSize(QSize(18, 18))
        self._mic_btn.setFixedSize(44, 40)
        self._mic_btn.setFocusPolicy(Qt.NoFocus)
        self._mic_btn.setToolTip("Activar mi micrófono (transcribe tu voz como 'Tú')")
        self._mic_btn.setStyleSheet(_BTN_MIC_OFF)
        self._mic_btn.clicked.connect(self.mic_clicked.emit)
        listen_row.addWidget(self._mic_btn)
        root.addLayout(listen_row)

        # Rescate + modo focus: solo tienen sentido con transcripción en marcha, así que
        # la fila entera aparece al Escuchar y desaparece al Detener (menos ruido en reposo).
        self._tools_bar = QWidget()
        tools_row = QHBoxLayout(self._tools_bar)
        tools_row.setContentsMargins(0, 0, 0, 0)
        tools_row.setSpacing(8)
        self._rescue_btn = QPushButton("  Rescate")
        self._rescue_btn.setIcon(icon("fa5s.life-ring", "#ffcc80"))
        self._rescue_btn.setMinimumHeight(28)
        self._rescue_btn.setFocusPolicy(Qt.NoFocus)
        self._rescue_btn.setToolTip("Analiza los últimos ~30 s y dime qué preguntó el profe")
        self._rescue_btn.setStyleSheet(_BTN_RESCUE)
        self._rescue_btn.clicked.connect(self.rescue_clicked.emit)
        tools_row.addWidget(self._rescue_btn, 1)
        self._focus_btn = QPushButton("  Modo focus")
        self._focus_btn.setIcon(icon("fa5s.bullseye", "#cdd6e0"))
        self._focus_btn.setMinimumHeight(28)
        self._focus_btn.setFocusPolicy(Qt.NoFocus)
        self._focus_btn.setToolTip("Vigila todo lo que dice el profe y sugiere solo")
        self._focus_btn.setStyleSheet(_BTN_FOCUS_OFF)
        self._focus_btn.clicked.connect(self.focus_clicked.emit)
        tools_row.addWidget(self._focus_btn, 1)
        # Captura de diapositiva: la app se oculta un instante, fotografía la pantalla y
        # la IA explica la diapositiva automáticamente (visión).
        self._slide_btn = QPushButton()
        self._slide_btn.setIcon(icon("fa5s.camera", "#9ad29a"))
        self._slide_btn.setIconSize(QSize(14, 14))
        self._slide_btn.setFixedSize(40, 28)
        self._slide_btn.setFocusPolicy(Qt.NoFocus)
        self._slide_btn.setToolTip("Capturar la diapositiva del profe (te la explico)")
        self._slide_btn.setStyleSheet(_BTN_FOCUS_OFF)
        self._slide_btn.clicked.connect(self.slide_clicked.emit)
        tools_row.addWidget(self._slide_btn)
        self._tools_bar.setVisible(False)
        root.addWidget(self._tools_bar)

        # Parpadeo del punto rojo de la píldora REC mientras se graba
        self._blink = QTimer(self)
        self._blink.setInterval(600)
        self._blink.timeout.connect(self._toggle_dot)

    def _mini_button(self, icon_name, tooltip, slot):
        b = QPushButton()
        b.setIcon(icon(icon_name))
        b.setIconSize(QSize(15, 15))
        b.setFixedSize(26, 24)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip(tooltip)
        b.setStyleSheet(_BTN_TOP)
        b.clicked.connect(slot)
        return b

    # ── API para el overlay ─────────────────────────────────────────────────────
    def apply_state(self, state: str):
        """Visuales del estado de grabación ('idle' | 'listening' | 'paused'):
        botón hero, píldora REC/PAUSA, visibilidad de Detener/herramientas y blink."""
        listening = state == "listening"
        paused = state == "paused"
        # Detener y las herramientas existen mientras hay clase (grabando o en pausa);
        # Rescate sigue siendo útil en pausa (analiza el buffer ya transcrito).
        self._stop_btn.setVisible(listening or paused)
        self._tools_bar.setVisible(listening or paused)
        self._rec_pill.setVisible(listening or paused)
        if listening:
            self._listen_btn.setText("  Pausar")
            self._listen_btn.setIcon(icon("fa5s.pause", "#ffffff"))
            self._listen_btn.setStyleSheet(_BTN_PAUSE)
            self._rec_pill.setStyleSheet("QWidget { background: #2a1c1c; border-radius: 9px; }")
            self._rec_lbl.setText("REC")
            self._rec_lbl.setStyleSheet(
                "color: #ff8a80; font-size: 10px; font-weight: 600; background: transparent;")
            self._rec_dot.setStyleSheet(
                "color: #e74c3c; font-size: 9px; background: transparent;")
            self._blink.start()
        elif paused:
            self._listen_btn.setText("  Reanudar")
            self._listen_btn.setIcon(icon("fa5s.play", "#ffffff"))
            self._listen_btn.setStyleSheet(_BTN_LISTEN_OFF)
            self._blink.stop()
            self._rec_pill.setStyleSheet("QWidget { background: #2a2418; border-radius: 9px; }")
            self._rec_lbl.setText("PAUSA")
            self._rec_lbl.setStyleSheet(
                "color: #ffcc80; font-size: 10px; font-weight: 600; background: transparent;")
            self._rec_dot.setStyleSheet(
                "color: #E67E22; font-size: 9px; background: transparent;")
        else:
            self._listen_btn.setText("  Escuchar")
            self._listen_btn.setIcon(icon("fa5s.play", "#ffffff"))
            self._listen_btn.setStyleSheet(_BTN_LISTEN_OFF)
            self._blink.stop()

    def set_mic(self, on: bool):
        self._mic_btn.setStyleSheet(_BTN_MIC_ON if on else _BTN_MIC_OFF)
        self._mic_btn.setIcon(icon("fa5s.microphone", "#ffffff" if on else "#cdd6e0"))

    def set_focus_mode(self, on: bool):
        self._focus_btn.setStyleSheet(_BTN_FOCUS_ON if on else _BTN_FOCUS_OFF)
        self._focus_btn.setIcon(icon("fa5s.bullseye", "#ffffff" if on else "#cdd6e0"))
        self._focus_btn.setText("  Focus activo" if on else "  Modo focus")

    def set_rescue_enabled(self, on: bool):
        self._rescue_btn.setEnabled(on)
        self._rescue_btn.setText("  Rescate" if on else "  Analizando…")

    def menu_global_pos(self):
        """Punto global donde anclar el menú ⋯ (bajo su botón)."""
        return self._menu_btn.mapToGlobal(self._menu_btn.rect().bottomLeft()) + QPoint(0, 4)

    def drag_zone_contains(self, parent_pos):
        """¿El punto (en coordenadas del overlay) cae sobre la barra de título?"""
        return self._top_bar.geometry().contains(self.mapFromParent(parent_pos))

    def _toggle_dot(self):
        self._dot_on = not self._dot_on
        col = "#e74c3c" if self._dot_on else "#5c2620"
        self._rec_dot.setStyleSheet(f"color: {col}; font-size: 9px; background: transparent;")
