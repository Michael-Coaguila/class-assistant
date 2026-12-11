"""Widgets utilitarios reutilizables (labels, chips, asa de redimensionado…)."""

import logging

from PyQt5.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QTextDocument,
)
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QScroller,
    QWidget,
)

from class_assistant.ui.icons import icon

_log = logging.getLogger(__name__)


def _enable_hfw(widget):
    """Activa heightForWidth en la política de tamaño del widget.

    Sin esto, un layout vertical pregunta al hijo su `sizeHint().height()` (calculado a
    un ancho mayor, con menos líneas) en vez de `heightForWidth(anchoReal)`, y una etiqueta
    con ajuste de línea recibe MENOS altura de la que necesita → se corta. Hay que activarlo
    en TODA la cadena (etiqueta → burbuja → fila → contenido) o se rompe en el primer eslabón
    que no lo reenvíe."""
    sp = widget.sizePolicy()
    sp.setHeightForWidth(True)
    widget.setSizePolicy(sp)


class _WrapLabel(QLabel):
    """Etiqueta con ajuste de línea que SE MIDE a sí misma.

    `QScrollArea` (con widgetResizable) no respeta el `heightForWidth` de su contenido:
    lo dimensiona por `sizeHint`, así que una etiqueta con varias líneas recibe menos
    altura de la que necesita y se corta (con alineación centrada, por arriba y por abajo).
    La solución robusta es que la etiqueta exija su propia altura: al cambiar de ancho,
    fija su `minimumHeight` = `heightForWidth(ancho)`. Combinada con
    `layout.setSizeConstraint(SetMinimumSize)` en el contenedor, esos mínimos se suman y
    el contenido del scroll crece lo suficiente (y aparece la barra) en vez de comprimirse."""

    def __init__(self, text=""):
        super().__init__(text)
        self._ideal_width = None   # ancho del texto sin partir (caché; depende del texto)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    def sizeHint(self):
        # El ancho preferido de un QLabel con ajuste de línea es un ancho "agradable"
        # (unas 380 px para un párrafo), no el que el texto pide. En una burbuja eso la
        # dejaba estrecha y alta aunque hubiera sitio. Aquí se pide el ancho del texto
        # SIN partir: una respuesta corta da una burbuja pequeña y una larga crece hasta
        # el tope que le ponga su contenedor.
        hint = super().sizeHint()
        return QSize(max(hint.width(), self._unwrapped_width()), hint.height())

    def _unwrapped_width(self) -> int:
        if self._ideal_width is None:
            self.ensurePolished()   # la fuente viene de la hoja de estilo
            doc = QTextDocument()
            doc.setDefaultFont(self.font())
            doc.setDocumentMargin(0)
            text = self.text()
            rich = (self.textFormat() == Qt.RichText
                    or (self.textFormat() == Qt.AutoText and Qt.mightBeRichText(text)))
            if rich:
                doc.setHtml(text)
            else:
                doc.setPlainText(text)
            margins = self.contentsMargins()
            self._ideal_width = (int(doc.idealWidth()) + margins.left() + margins.right()
                                 + 2 * self.margin() + 2)
        return self._ideal_width

    def minimumSizeHint(self):
        # No dejar que el token más largo sin espacios (una URL, ruta o identificador)
        # imponga el ancho mínimo: ese suelo se propaga al contenido del scroll y, como
        # widgetResizable no encoge por debajo del mínimo, empujaría el panel más ancho
        # que el viewport y recortaría por la derecha (sin barra horizontal visible).
        # Solo conservamos la componente de altura.
        return QSize(0, super().minimumSizeHint().height())

    def _sync_height(self):
        w = self.width()
        if w <= 0:
            return
        # QLabel.heightForWidth() nunca devuelve menos que el mínimo vigente, así que
        # hay que soltarlo antes de medir: si no, la altura solo sabe CRECER y al
        # ensanchar la ventana (menos líneas) la caja se queda alta, con un hueco debajo.
        current = self.minimumHeight()
        super().setMinimumHeight(0)
        h = self.heightForWidth(w)
        super().setMinimumHeight(h if h > 0 else current)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_height()

    def setText(self, text):
        super().setText(text)
        self._ideal_width = None
        self.updateGeometry()
        self._sync_height()  # el streaming cambia el texto sin redimensionar

    def setTextFormat(self, fmt):
        super().setTextFormat(fmt)
        self._ideal_width = None


class _ElideLabel(QLabel):
    """QLabel que elide su texto (…) y NO impone un ancho mínimo grande. Un texto largo sin
    espacios (nombre de archivo, término técnico) no puede partirse por palabras, así que de
    otro modo fijaría un ancho mínimo enorme y desbordaría el panel por la derecha. Aquí el
    mínimo es 0 y el ancho preferido se acota, de modo que se cine al espacio disponible."""

    MAX_HINT = 300   # tope del ancho preferido (px); por encima, elide

    def __init__(self, text="", mode=Qt.ElideMiddle):
        super().__init__()
        self._full = text or ""
        self._mode = mode
        self.setToolTip(self._full)
        super().setText(self._full)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        h = super().sizeHint().height()
        return QSize(min(self.fontMetrics().horizontalAdvance(self._full) + 2, self.MAX_HINT), h)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self.updateGeometry()
        self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        super().setText(self.fontMetrics().elidedText(self._full, self._mode, max(0, self.width())))


class _ClickCard(QFrame):
    """Tarjeta clicable (toda su superficie emite `clicked`)."""

    clicked = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


def _enable_kinetic_scroll(textedit):
    """Permite desplazar arrastrando el CONTENIDO (ratón o táctil), no solo con la barrita
    lateral — clave en pantallas táctiles donde 'jalar' la pantalla debe deslizar."""
    vp = textedit.viewport()
    vp.setAttribute(Qt.WA_AcceptTouchEvents, True)
    try:
        QScroller.grabGesture(vp, QScroller.LeftMouseButtonGesture)
    except Exception:
        pass


class _TouchLineEdit(QLineEdit):
    """QLineEdit que activa la ventana al recibir foco, para que el teclado táctil de
    Windows (incluida la escritura por deslizamiento) apunte correctamente a este campo."""

    def focusInEvent(self, event):
        super().focusInEvent(event)
        win = self.window()
        win.activateWindow()
        win.raise_()


# ── Asa de redimensionado (reutilizada de overlay.py) ───────────────────────────
class ResizeHandle(QLabel):
    def __init__(self, parent):
        super().__init__("⊿", parent)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.SizeFDiagCursor)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("color: #667; font-size: 14px; background: transparent;")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.parent()._start_resize(event.globalPos())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton:
            self.parent()._do_resize(event.globalPos())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.parent()._end_resize()
        super().mouseReleaseEvent(event)


# ── Base de diálogo oscuro (sin marco, redondeado, arrastrable, con × propia) ───

class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Horizontal)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, rect, test):
        x, y, line_h = rect.x(), rect.y(), 0
        sp = self.spacing()
        for it in self._items:
            w, h = it.sizeHint().width(), it.sizeHint().height()
            if x + w > rect.right() and line_h > 0:
                x, y, line_h = rect.x(), y + line_h + sp, 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), it.sizeHint()))
            x += w + sp
            line_h = max(line_h, h)
        return y + line_h - rect.y()


# ── Chip de término (con × para quitar) ─────────────────────────────────────────
class _Chip(QFrame):
    removed = pyqtSignal(str)

    def __init__(self, text):
        super().__init__()
        self._text = text
        self.setStyleSheet("QFrame { background: #23262f; border-radius: 11px; }")
        h = QHBoxLayout(self)
        h.setContentsMargins(11, 3, 5, 3)
        h.setSpacing(4)
        lbl = _ElideLabel(text, Qt.ElideRight)   # un término largo no debe ensanchar el panel
        lbl.setStyleSheet("color: #cdd6e0; background: transparent; font-size: 12px;")
        h.addWidget(lbl)
        x = QPushButton()
        x.setIcon(icon("fa5s.times", "#9aa3b0"))
        x.setIconSize(QSize(9, 9))
        x.setFixedSize(16, 16)
        x.setFocusPolicy(Qt.NoFocus)
        x.setStyleSheet("QPushButton { border: none; background: transparent; }"
                        " QPushButton:hover { background: #3a3f4d; border-radius: 8px; }")
        x.clicked.connect(lambda: self.removed.emit(self._text))
        h.addWidget(x)


class CollapsedIcon(QWidget):
    expand_requested = pyqtSignal()
    SIZE = 56

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Abrir el asistente (arrastra para mover)")
        self._press = None
        self._drag = None
        self._moved = False
        self._listening = False
        self._hover = False
        # Icono vectorial nítido (el emoji dibujado con drawText se ve plano y borroso)
        self._cap_pix = icon("fa5s.graduation-cap", "#ffffff").pixmap(24, 24)
        # Semitransparente en reposo: se nota (no se pierde) pero no tapa lo de debajo;
        # al pasar el ratón recupera opacidad completa.
        self.setWindowOpacity(0.72)

    def set_listening(self, on: bool):
        self._listening = on
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.setWindowOpacity(1.0)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.setWindowOpacity(0.72)
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.SIZE
        path = QPainterPath()
        path.addRoundedRect(2.0, 2.0, float(s - 4), float(s - 4), 16.0, 16.0)
        # Degradado diagonal (más vivo que el vertical) que se aclara al pasar el ratón.
        grad = QLinearGradient(0, 0, s, s)
        grad.setColorAt(0.0, QColor("#6b9ce8" if self._hover else "#5a8bd8"))
        grad.setColorAt(0.5, QColor("#3b5fb2"))
        grad.setColorAt(1.0, QColor("#1e2a4e"))
        p.fillPath(path, QBrush(grad))
        # Brillo especular arriba: da volumen sin sombras (que Qt no pinta gratis).
        hl = QPainterPath()
        hl.addRoundedRect(4.0, 4.0, float(s - 8), (s - 8) * 0.42, 12.0, 12.0)
        p.fillPath(hl, QColor(255, 255, 255, 24))
        p.setPen(QColor(255, 255, 255, 70))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        # Birrete vectorial centrado, nítido a cualquier DPI.
        p.drawPixmap((s - 24) // 2, (s - 24) // 2 + 1, self._cap_pix)
        if self._listening:
            # Punto de grabación con anillo oscuro (se lee mejor sobre el degradado).
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#14161e"))
            p.drawEllipse(s - 23, 5, 16, 16)
            p.setBrush(QColor("#e74c3c"))
            p.drawEllipse(s - 20, 8, 10, 10)
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.pos()
            self._drag = e.globalPos() - self.frameGeometry().topLeft()
            self._moved = False

    def mouseMoveEvent(self, e):
        if e.buttons() == Qt.LeftButton and self._drag is not None:
            if (e.pos() - self._press).manhattanLength() > 6:
                self._moved = True
            if self._moved:
                self.move(e.globalPos() - self._drag)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            if not self._moved:
                self.expand_requested.emit()
            self._press = self._drag = None
            self._moved = False
