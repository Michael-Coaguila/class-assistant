"""Comportamiento de ventana del overlay (extraído de overlay.py).

Mixin para el QWidget de nivel superior: pintado del marco redondeado,
arrastre desde la barra de título, redimensionado (lo dispara ResizeHandle
llamando a _start/_do/_end_resize del padre), control de opacidad (menú
contextual y pie del menú ⋯), plegado a icono flotante y el estilo
WS_EX_TOOLWINDOW de Win32. Espera del anfitrión: `_settings`, `_controls`
(con drag_zone_contains), `_resize_handle` y `_listening`.
"""

import logging

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QColor, QPainter, QPainterPath
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QMenu, QSlider, QWidget, QWidgetAction

from class_assistant.ui.icons import icon
from class_assistant.ui.theme import _MENU_STYLE, _OPACITY_PRESETS, _SLIDER_STYLE
from class_assistant.ui.widgets import CollapsedIcon

_log = logging.getLogger(__name__)

try:
    import win32con
    import win32gui
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False


class WindowFrameMixin:
    """Eventos de ventana del overlay (QWidget top-level sin bordes)."""

    def _init_window_frame(self):
        """Estado de arrastre/redimensionado/plegado; llamar en __init__ del anfitrión."""
        self._collapsed_icon = None
        self._drag_pos = None
        self._resizing = False
        self._resize_start = QPoint()
        self._resize_start_size = (0, 0)

    # ── Plegar / desplegar ──────────────────────────────────────────────────────
    def _collapse(self):
        if self._collapsed_icon is None:
            self._collapsed_icon = CollapsedIcon()
            self._collapsed_icon.expand_requested.connect(self._expand_from_icon)
        self._collapsed_icon.set_listening(self._listening)
        self._collapsed_icon.move(self.x() + 8, self.y() + 8)
        self._collapsed_icon.show()
        self.hide()

    def _expand_from_icon(self):
        if self._collapsed_icon is not None:
            self.move(self._collapsed_icon.x() - 8, self._collapsed_icon.y() - 8)
            self._collapsed_icon.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    # ── Opacidad ────────────────────────────────────────────────────────────────
    def contextMenuEvent(self, event):
        # Clic derecho: atajo rápido de opacidad (además del icono ◐)
        menu = QMenu(self)
        menu.setStyleSheet(_MENU_STYLE)
        header = menu.addAction("Opacidad")
        header.setEnabled(False)
        menu.addSeparator()
        cur = round(self.windowOpacity() * 100)
        for pct in _OPACITY_PRESETS:
            mark = "●  " if abs(pct - cur) < 3 else "     "
            act = menu.addAction(f"{mark}{pct}%")
            act.triggered.connect(lambda _checked=False, p=pct: self._set_opacity_pct(p))
        menu.exec_(event.globalPos())

    def _set_opacity_pct(self, pct):
        op = max(0.30, min(1.0, pct / 100.0))
        self.setWindowOpacity(op)
        self._settings.set_opacity(op)

    def _opacity_widget_action(self, menu):
        """Pie del menú: control de opacidad centrado, como sección propia (no imita a
        los ítems: al no sombrearse con el hover, fingir serlo se veía forzado)."""
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 8, 14, 8)
        h.setSpacing(8)
        h.addStretch(1)
        ic = QLabel()
        ic.setPixmap(icon("fa5s.adjust", "#9aa3b0").pixmap(13, 13))
        ic.setStyleSheet("background: transparent;")
        h.addWidget(ic)
        lbl = QLabel("Opacidad")
        lbl.setStyleSheet("color: #9aa3b0; background: transparent; font-size: 11px;")
        h.addWidget(lbl)
        sld = QSlider(Qt.Horizontal)
        sld.setRange(30, 100)
        sld.setValue(round(self.windowOpacity() * 100))
        sld.setFixedWidth(96)
        sld.setStyleSheet(_SLIDER_STYLE)
        val = QLabel(f"{sld.value()}%")
        val.setFixedWidth(32)
        val.setStyleSheet("color: #cdd6e0; background: transparent; font-size: 11px;")
        sld.valueChanged.connect(
            lambda v: (self._set_opacity_pct(v), val.setText(f"{v}%")))
        h.addWidget(sld)
        h.addWidget(val)
        h.addStretch(1)
        wa = QWidgetAction(menu)
        wa.setDefaultWidget(row)
        return wa

    # ── Pintado / resize / arrastre / Win32 ─────────────────────────────────────
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        rect = self.rect().adjusted(4, 4, -4, -4)
        path.addRoundedRect(float(rect.x()), float(rect.y()),
                            float(rect.width()), float(rect.height()), 12.0, 12.0)
        painter.fillPath(path, QColor(20, 22, 30, 235))
        painter.setPen(QColor(80, 84, 96, 120))
        painter.drawPath(path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_resize_handle"):
            self._resize_handle.move(self.width() - 26, self.height() - 26)
            self._resize_handle.raise_()

    def _start_resize(self, global_pos):
        self._resizing = True
        self._resize_start = global_pos
        self._resize_start_size = (self.width(), self.height())

    def _do_resize(self, global_pos):
        if not self._resizing:
            return
        delta = global_pos - self._resize_start
        self.resize(max(self.minimumWidth(), self._resize_start_size[0] + delta.x()),
                    max(self.minimumHeight(), self._resize_start_size[1] + delta.y()))

    def _end_resize(self):
        if self._resizing:
            self._settings.save_window_size(self.width(), self.height())
            self._resizing = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and \
                self._controls.drag_zone_contains(event.pos()):
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton and self._drag_pos is not None:
            self.move(event.globalPos() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        if self._drag_pos is not None:
            self._settings.save_window_pos(self.x(), self.y())
            self._drag_pos = None

    def showEvent(self, event):
        if self._collapsed_icon is not None and self._collapsed_icon.isVisible():
            self._collapsed_icon.hide()
        super().showEvent(event)
        if WIN32_AVAILABLE:
            try:
                hwnd = int(self.winId())
                style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE,
                                       style | win32con.WS_EX_TOOLWINDOW)
            except Exception as e:
                _log.warning("showEvent Win32: %s", e)
