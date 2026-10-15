"""Panel de chat del overlay (extraído de overlay.py).

QScrollArea con las burbujas y tarjetas de la conversación: pregunta del
usuario, respuesta del asistente en streaming (markdown al terminar), tarjetas
de sugerencia/rescate/resumen/diapositiva/error, tarjetas de carga con
spinner, la oferta de resumen tras Detener, el estado vacío con la tarjeta de
contexto clicable y el scroll inteligente (pegado abajo + botón ⬇).

Se comunica con el overlay por señales: `context_clicked` (abrir el diálogo de
contexto), `summary_offer_accepted` (el usuario aceptó la oferta de resumen) y
`summary_card_clicked` (reabrir el último resumen).
"""

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from class_assistant.text_format import md_to_html as _md_to_html
from class_assistant.ui.icons import icon, spin
from class_assistant.ui.theme import _BTN_SEND, _SCROLLBAR
from class_assistant.ui.widgets import (
    _ClickCard,
    _ElideLabel,
    _enable_hfw,
    _enable_kinetic_scroll,
    _WrapLabel,
)

# Las burbujas (pregunta / respuesta) ocupan como mucho esta parte del ancho del chat:
# se distinguen de las tarjetas, que van a todo el ancho, y dejan ver de quién es cada una.
_BUBBLE_WIDTH_RATIO = 0.88
_BUBBLE_MIN_WIDTH = 200


class ChatPanel(QScrollArea):
    """Chat de burbujas/tarjetas con streaming y scroll inteligente."""

    context_clicked = pyqtSignal()          # tarjeta de contexto → abrir el diálogo
    summary_offer_accepted = pyqtSignal()   # "Crear resumen" en la oferta tras Detener
    summary_card_clicked = pyqtSignal()     # tarjeta "Resumen listo" → reabrir el repaso

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._summary_offer = None      # tarjeta "¿quieres un resumen?" tras detener (una a la vez)
        self._summary_loading = None    # tarjeta "generando resumen…" (una a la vez)
        self._slide_loading = None      # tarjeta "analizando diapositiva…" (una a la vez)
        self._ctx_bodies = []           # cuerpos de las tarjetas de contexto vivas (refresco)
        self._stream_label = None
        self._stream_copy_btn = None
        self._stream_raw = ""
        self._stream_row = None
        self._slide_stream = None       # (etiqueta, botón copiar, texto) de la captura en curso
        self._bubbles = []              # burbujas vivas: su ancho máximo sigue al del chat

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        # La barra horizontal está oculta por estilo (height:0); desactivarla de verdad
        # evita que el área entre en modo "necesita scroll horizontal" y recorte sin nada
        # con qué desplazarse.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }" + _SCROLLBAR)
        self._chat_content = QWidget()
        self._chat_content.setStyleSheet("background: transparent;")
        _enable_hfw(self._chat_content)
        self._chat_v = QVBoxLayout(self._chat_content)
        self._chat_v.setContentsMargins(2, 2, 6, 2)
        self._chat_v.setSpacing(8)
        self._chat_v.setAlignment(Qt.AlignTop)
        # El contenido debe crecer hasta sumar la altura real de los mensajes (y mostrar
        # barra de scroll), en vez de comprimirlos: ver _WrapLabel.
        self._chat_v.setSizeConstraint(QLayout.SetMinimumSize)
        self._build_placeholder()
        self.setWidget(self._chat_content)
        self.viewport().setStyleSheet("background: transparent;")
        _enable_kinetic_scroll(self)

        # Scroll inteligente: pegado abajo mientras el usuario no suba; si sube a leer,
        # el contenido nuevo NO roba el scroll y aparece un botón flotante ⬇ para volver.
        self._stick_to_bottom = True
        sb = self.verticalScrollBar()
        sb.valueChanged.connect(self._on_chat_scrolled)
        sb.rangeChanged.connect(self._on_chat_range)
        self._jump_btn = QPushButton(self)
        self._jump_btn.setIcon(icon("fa5s.arrow-down", "#e6e6e6"))
        self._jump_btn.setIconSize(QSize(13, 13))
        self._jump_btn.setFixedSize(32, 32)
        self._jump_btn.setCursor(Qt.PointingHandCursor)
        self._jump_btn.setFocusPolicy(Qt.NoFocus)
        self._jump_btn.setToolTip("Ir al último mensaje")
        self._jump_btn.setStyleSheet(
            "QPushButton { background: #2f3542; border: 1px solid #4a5364;"
            " border-radius: 16px; }"
            " QPushButton:hover { background: #3d4454; }")
        self._jump_btn.clicked.connect(self._jump_to_latest)
        self._jump_btn.hide()
        self._jump_btn.raise_()

    # ── Estado vacío + tarjeta de contexto ──────────────────────────────────────
    def _make_context_card(self):
        """Tarjeta clicable con el contexto actual de la clase. Se usa en el estado vacío
        y como fila del chat (tras detener/resumir, para preparar el siguiente tema). El
        cuerpo se registra en `_ctx_bodies` para refrescarlas todas al cambiar el contexto."""
        card = _ClickCard()
        card.setStyleSheet(
            "QFrame { background: #1e222c; border: 1px solid #2a2e3a; border-radius: 10px; }"
            " QFrame:hover { border: 1px solid #3d5a80; }")
        ch = QHBoxLayout(card)
        ch.setContentsMargins(11, 9, 10, 9)
        ch.setSpacing(9)
        ci = QLabel()
        ci.setPixmap(icon("fa5s.book", "#7fb0ff").pixmap(15, 15))
        ci.setStyleSheet("background: transparent; border: none;")
        ch.addWidget(ci)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        ct = QLabel("Contexto de la clase")
        ct.setStyleSheet("color: #9aa3b0; background: transparent; border: none;"
                         " font-size: 10px; font-weight: 600;")
        col.addWidget(ct)
        body = _ElideLabel("", Qt.ElideRight)
        col.addWidget(body)
        ch.addLayout(col, 1)
        cv = QLabel()
        cv.setPixmap(icon("fa5s.chevron-right", "#5c6370").pixmap(11, 11))
        cv.setStyleSheet("background: transparent; border: none;")
        ch.addWidget(cv)
        card.clicked.connect(self.context_clicked.emit)
        self._ctx_bodies.append(body)
        return card

    def refresh_context_card(self):
        """Actualiza TODAS las tarjetas de contexto vivas (tema actual o invitación).
        Las que ya fueron destruidas (su fila se borró) se purgan del registro."""
        topic = (self._settings.get("course_topic", "") or "").strip()
        text = topic or "Sin configurar — toca para añadir tema y términos"
        color = "#e6e6e6" if topic else "#8a93a0"
        alive = []
        for body in self._ctx_bodies:
            try:
                body.setText(text)
                body.setStyleSheet(f"color: {color}; background: transparent;"
                                   " border: none; font-size: 12px;")
                alive.append(body)
            except RuntimeError:
                pass   # el QLabel de C++ ya no existe (la fila fue eliminada)
        self._ctx_bodies = alive

    def _add_context_row(self):
        """Inserta una tarjeta de contexto como fila del chat. Hoy sin usar: se reservó
        para el flujo multi-clase (cambiar de curso a mitad de uso), aún no construido.
        Detener la escucha NO amerita mostrarla: la conversación sigue viva."""
        self._add_row(self._make_context_card(), full=True)
        self.refresh_context_card()

    def _build_placeholder(self):
        """Estado vacío del chat: pista + tarjeta de contexto clicable. La tarjeta hace
        VISIBLE el contexto justo cuando toca prepararlo (antes de empezar o al iniciar
        una conversación nueva); desaparece con el primer mensaje."""
        self._chat_placeholder = QWidget()
        _enable_hfw(self._chat_placeholder)
        ph = QVBoxLayout(self._chat_placeholder)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(10)
        hint = _WrapLabel("Pulsa Escuchar y pregunta lo que quieras sobre la clase.")
        hint.setStyleSheet("color: #6b7280; background: transparent; font-size: 12px;")
        _enable_hfw(hint)
        ph.addWidget(hint)
        self._ctx_card = self._make_context_card()
        ph.addWidget(self._ctx_card)
        self._chat_v.addWidget(self._chat_placeholder)
        self.refresh_context_card()

    def clear_chat(self):
        """Vacía todas las burbujas/tarjetas y restaura el estado inicial (pista +
        tarjeta de contexto). Deja los refs de streaming/ofertas en limpio."""
        while self._chat_v.count():
            it = self._chat_v.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._chat_placeholder = None
        self._ctx_bodies = []
        self._summary_offer = None
        self._summary_loading = None
        self._slide_loading = None
        self._stream_label = None
        self._stream_copy_btn = None
        self._stream_raw = ""
        self._stream_row = None
        self._slide_stream = None       # (etiqueta, botón copiar, texto) de la captura en curso
        self._bubbles = []
        self._stick_to_bottom = True
        self._jump_btn.hide()
        self._build_placeholder()

    def _drop_placeholder(self):
        if self._chat_placeholder is not None:
            self._chat_v.removeWidget(self._chat_placeholder)
            self._chat_placeholder.hide()
            self._chat_placeholder.deleteLater()
            self._chat_placeholder = None
            # su tarjeta de contexto muere con él; refresh_context_card purga el registro

    # ── Filas, burbujas y tarjetas ──────────────────────────────────────────────
    def _add_row(self, widget, right=False, full=False):
        self._drop_placeholder()
        if full:
            self._chat_v.addWidget(widget)
        else:
            row = QWidget()
            _enable_hfw(row)
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            if right:
                h.addStretch(1)
                h.addWidget(widget)
            else:
                h.addWidget(widget)
                h.addStretch(1)
            self._chat_v.addWidget(row)
        self._scroll_chat()

    def _bubble_max_width(self) -> int:
        return max(_BUBBLE_MIN_WIDTH, int(self.viewport().width() * _BUBBLE_WIDTH_RATIO))

    def _track_bubble(self, bubble):
        """El ancho máximo de una burbuja era fijo (300 px): con la ventana ancha se
        quedaba estrecha junto a tarjetas a todo el ancho. Ahora sigue al del chat."""
        bubble.setMaximumWidth(self._bubble_max_width())
        self._bubbles.append(bubble)

    def _bubble(self, text, bg, fg, sender=None, sender_color=None):
        b = QWidget()
        b.setStyleSheet(f"QWidget {{ background: {bg}; border-radius: 12px; }}")
        self._track_bubble(b)
        _enable_hfw(b)
        v = QVBoxLayout(b)
        v.setContentsMargins(11, 7, 11, 8)
        v.setSpacing(2)
        if sender:
            s = QLabel(sender)
            s.setStyleSheet(f"color: {sender_color}; background: transparent; font-size: 11px;")
            v.addWidget(s)
        t = _WrapLabel(text)
        t.setStyleSheet(f"color: {fg}; background: transparent; font-size: 13px;")
        _enable_hfw(t)
        v.addWidget(t)
        return b, t

    def _card(self, text, bg, accent, icon_name, label, copy_text=None):
        """Tarjeta con cabecera (icono + etiqueta) y cuerpo en markdown renderado. Si se
        pasa `copy_text`, añade un botón de copiar en la cabecera (útil para el resumen)."""
        return self._card_parts(text, bg, accent, icon_name, label, copy_text)[0]

    def _card_parts(self, text, bg, accent, icon_name, label, copy_text=None):
        """Como `_card`, devolviendo también su etiqueta de texto y su botón de copiar
        (None si no lleva): los necesita quien va rellenando la tarjeta en streaming."""
        copy_btn = None
        c = QWidget()
        c.setStyleSheet(f"QWidget {{ background: {bg}; border-radius: 11px; }}")
        _enable_hfw(c)
        v = QVBoxLayout(c)
        v.setContentsMargins(11, 8, 11, 9)
        v.setSpacing(3)
        hd = QHBoxLayout()
        hd.setContentsMargins(0, 0, 0, 0)
        hd.setSpacing(5)
        ic = QLabel()
        ic.setPixmap(icon(icon_name, accent).pixmap(14, 14))
        ic.setStyleSheet("background: transparent;")
        hd.addWidget(ic)
        lb = QLabel(label)
        lb.setStyleSheet(f"color: {accent}; background: transparent; font-size: 11px;"
                         " font-weight: 500;")
        hd.addWidget(lb)
        hd.addStretch(1)
        if copy_text is not None:
            copy_btn = self._copy_button(copy_text)
            hd.addWidget(copy_btn)
        v.addLayout(hd)
        t = _WrapLabel("")
        t.setTextFormat(Qt.RichText)
        t.setText(_md_to_html(text))     # las tarjetas (sugerencia/rescate/resumen) usan markdown
        t.setStyleSheet("color: #e6e6e6; background: transparent; font-size: 13px;")
        _enable_hfw(t)
        v.addWidget(t)
        return c, t, copy_btn

    def _assistant_bubble(self):
        """Burbuja del asistente con cabecera (etiqueta + botón copiar). Devuelve
        (burbuja, etiqueta, boton_copiar). El botón copia el texto CRUDO (markdown), no el
        HTML renderizado; su texto se guarda en `copy_btn._raw`."""
        b = QWidget()
        b.setStyleSheet("QWidget { background: #262a36; border-radius: 12px; }")
        self._track_bubble(b)
        _enable_hfw(b)
        v = QVBoxLayout(b)
        v.setContentsMargins(11, 7, 11, 8)
        v.setSpacing(2)
        hd = QHBoxLayout()
        hd.setContentsMargins(0, 0, 0, 0)
        hd.setSpacing(5)
        s = QLabel("Asistente")
        s.setStyleSheet("color: #7fb0ff; background: transparent; font-size: 11px;")
        hd.addWidget(s)
        hd.addStretch(1)
        copy_btn = self._copy_button("")
        copy_btn.setToolTip("Copiar respuesta")
        hd.addWidget(copy_btn)
        v.addLayout(hd)
        t = _WrapLabel("")
        t.setStyleSheet("color: #e6e6e6; background: transparent; font-size: 13px;")
        t.setTextFormat(Qt.RichText)
        _enable_hfw(t)
        v.addWidget(t)
        return b, t, copy_btn

    def _copy_button(self, raw=""):
        """Botón pequeño de copiar reutilizable; guarda el texto crudo en `b._raw`."""
        b = QPushButton()
        b.setIcon(icon("fa5s.copy", "#8a93a0"))
        b.setIconSize(QSize(12, 12))
        b.setFixedSize(20, 18)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip("Copiar")
        b.setStyleSheet("QPushButton { background: transparent; border: none; }"
                        " QPushButton:hover { background: #333a47; border-radius: 4px; }")
        b._raw = raw
        b.clicked.connect(lambda: self._copy_text(b, b._raw))
        return b

    def _copy_text(self, btn, text):
        QApplication.clipboard().setText(text or "")
        btn.setIcon(icon("fa5s.check", "#9ad29a"))   # confirmación breve
        QTimer.singleShot(1200, lambda: btn.setIcon(icon("fa5s.copy", "#8a93a0")))

    # ── Pregunta y respuesta (streaming) ────────────────────────────────────────
    def add_user_question(self, text: str):
        b, _ = self._bubble(text, "#2980B9", "#ffffff")
        self._add_row(b, right=True)

    def answer_start(self):
        b, lbl, copy_btn = self._assistant_bubble()
        self._stream_label = lbl
        self._stream_copy_btn = copy_btn
        self._stream_raw = ""
        lbl.setTextFormat(Qt.PlainText)   # texto crudo mientras llega (sin parpadeo de HTML)
        self._add_row(b, right=False)
        self._stream_row = b.parentWidget()   # la fila, para retirarla si no llega nada

    def answer_append(self, chunk: str):
        if self._stream_label is None:
            return
        self._stream_raw += chunk
        self._stream_copy_btn._raw = self._stream_raw
        self._stream_label.setText(self._stream_raw)
        self._scroll_chat()

    def answer_finish(self, full: str = ""):
        if self._stream_label is None:
            return
        raw = (full or self._stream_raw or "").strip() or "(respuesta vacía)"
        self._stream_copy_btn._raw = raw
        self._stream_label.setTextFormat(Qt.RichText)   # ya completo → render markdown
        self._stream_label.setText(_md_to_html(raw))
        self._scroll_chat()
        self._stream_label = self._stream_copy_btn = None
        self._stream_raw = ""

    def answer_fail(self, msg: str):
        # Si ya llegó texto parcial, lo consolidamos (mejor algo que nada) y avisamos.
        if self._stream_label is not None and self._stream_raw.strip():
            self.answer_finish(self._stream_raw)
        else:
            # No llegó nada: retirar la burbuja recién creada. Sin esto quedaba un
            # cuadro vacío en el chat encima del aviso de error.
            row = self._stream_row
            if self._stream_label is not None and row is not None:
                self._chat_v.removeWidget(row)
                row.hide()
                row.deleteLater()
            self._stream_label = self._stream_copy_btn = None
            self._stream_raw = ""
        self._stream_row = None
        self.show_toast(msg)

    def answer_set(self, text: str):
        """Respuesta completa de una vez (compatibilidad; también renderiza markdown)."""
        b, lbl, copy_btn = self._assistant_bubble()
        raw = (text or "").strip()
        copy_btn._raw = raw
        lbl.setText(_md_to_html(raw))
        self._add_row(b, right=False)

    # ── Tarjetas informativas ───────────────────────────────────────────────────
    def show_proactive(self, text: str):
        self._add_row(self._card(text, "#1e2a20", "#9ad29a", "fa5s.lightbulb", "Sugerencia",
                                 copy_text=(text or "").strip()), full=True)

    def show_catchup(self, text: str):
        self._add_row(self._card(text, "#2a2218", "#ffcc80", "fa5s.life-ring", "Rescate",
                                 copy_text=(text or "").strip()), full=True)

    def show_toast(self, message: str, level: str = "error"):
        if level == "error":
            self._add_row(self._card(message, "#2a1c1c", "#ff8a80",
                                     "fa5s.exclamation-circle", "Error"), full=True)
        else:
            self._add_row(self._card(message, "#2a2218", "#ffcc80",
                                     "fa5s.exclamation-triangle", "Aviso"), full=True)

    # ── Tarjetas de carga (resumen / diapositiva) ────────────────────────────────
    def _loading_card(self, accent, label, text):
        """Tarjeta con spinner para trabajos del LLM en curso. Devuelve el widget ya
        añadido al chat (el llamador guarda la ref para poder retirarla)."""
        card = QWidget()
        card.setStyleSheet("QWidget { background: #20262e; border-radius: 11px; }")
        _enable_hfw(card)
        v = QVBoxLayout(card)
        v.setContentsMargins(11, 8, 11, 10)
        v.setSpacing(4)
        hd = QHBoxLayout()
        hd.setContentsMargins(0, 0, 0, 0)
        hd.setSpacing(6)
        spinner = QPushButton()      # botón plano: qtawesome solo anima iconos de botones
        spinner.setEnabled(False)
        spinner.setFixedSize(18, 18)
        spinner.setIconSize(QSize(13, 13))
        spinner.setStyleSheet("QPushButton { background: transparent; border: none; }")
        spinner.setIcon(spin("fa5s.spinner", spinner, accent))
        hd.addWidget(spinner)
        lb = QLabel(label)
        lb.setStyleSheet(f"color: {accent}; background: transparent; font-size: 11px;"
                         " font-weight: 500;")
        hd.addWidget(lb)
        hd.addStretch(1)
        v.addLayout(hd)
        t = _WrapLabel(text)
        t.setStyleSheet("color: #9aa3b0; background: transparent; font-size: 13px;"
                        " font-style: italic;")
        _enable_hfw(t)
        v.addWidget(t)
        self._stick_to_bottom = True
        self._jump_btn.hide()
        self._add_row(card, full=True)
        return card

    def show_summary_loading(self):
        """Feedback inmediato al pedir el resumen: tarjeta con spinner mientras el LLM
        relee la clase (sin esto, el clic parecía no hacer nada)."""
        if self._summary_loading is not None:
            return
        self._summary_loading = self._loading_card(
            "#7fb0ff", "Resumen", "Releyendo la clase y armando el repaso…")

    def dismiss_summary_loading(self):
        if self._summary_loading is not None:
            self._chat_v.removeWidget(self._summary_loading)
            self._summary_loading.hide()
            self._summary_loading.deleteLater()
            self._summary_loading = None

    def show_slide_loading(self):
        if self._slide_loading is not None:
            return
        self._slide_loading = self._loading_card(
            "#c79ae0", "Diapositiva", "Analizando la diapositiva…")

    def dismiss_slide_loading(self):
        if self._slide_loading is not None:
            self._chat_v.removeWidget(self._slide_loading)
            self._slide_loading.hide()
            self._slide_loading.deleteLater()
            self._slide_loading = None

    def slide_stream_append(self, chunk: str):
        """La explicación de la captura llega por trozos: con el primero se retira la
        tarjeta de carga y aparece la definitiva, que se va rellenando en texto crudo
        (sin parpadeo de HTML), igual que una respuesta del chat."""
        if not chunk:
            return
        if self._slide_stream is None:
            self.dismiss_slide_loading()
            card, label, copy_btn = self._card_parts(
                "", "#241e2c", "#c79ae0", "fa5s.image", "Diapositiva", copy_text="")
            label.setTextFormat(Qt.PlainText)
            self._slide_stream = (label, copy_btn, "")
            self._add_row(card, full=True)
        label, copy_btn, raw = self._slide_stream
        raw += chunk
        self._slide_stream = (label, copy_btn, raw)
        copy_btn._raw = raw
        label.setText(raw)
        self._scroll_chat()

    def show_slide_explanation(self, text: str):
        """Explicación completa: remata la tarjeta que se venía rellenando (ya con
        markdown) o, si no hubo streaming, la crea de una vez."""
        self.dismiss_slide_loading()
        text = (text or "").strip()
        if self._slide_stream is not None:
            label, copy_btn, _raw = self._slide_stream
            self._slide_stream = None
            copy_btn._raw = text
            label.setTextFormat(Qt.RichText)
            label.setText(_md_to_html(text))
            self._scroll_chat()
            return
        self._add_row(self._card(text, "#241e2c", "#c79ae0", "fa5s.image", "Diapositiva",
                                 copy_text=text), full=True)

    def add_slide_thumbnail(self, pix):
        """Miniatura de la captura como tarjeta del chat (constancia visual de QUÉ vio la IA)."""
        card = QWidget()
        card.setStyleSheet("QWidget { background: #241e2c; border-radius: 11px; }")
        _enable_hfw(card)
        v = QVBoxLayout(card)
        v.setContentsMargins(11, 8, 11, 10)
        v.setSpacing(6)
        hd = QHBoxLayout()
        hd.setContentsMargins(0, 0, 0, 0)
        hd.setSpacing(5)
        ic = QLabel()
        ic.setPixmap(icon("fa5s.camera", "#c79ae0").pixmap(14, 14))
        ic.setStyleSheet("background: transparent;")
        hd.addWidget(ic)
        lb = QLabel("Diapositiva capturada")
        lb.setStyleSheet("color: #c79ae0; background: transparent; font-size: 11px;"
                         " font-weight: 500;")
        hd.addWidget(lb)
        hd.addStretch(1)
        v.addLayout(hd)
        thumb = QLabel()
        scaled = pix.scaledToWidth(260, Qt.SmoothTransformation)
        thumb.setPixmap(scaled)
        thumb.setStyleSheet("background: transparent; border: 1px solid #3a3450;"
                            " border-radius: 6px;")
        v.addWidget(thumb)
        self._add_row(card, full=True)

    # ── Oferta de resumen tras Detener ──────────────────────────────────────────
    def offer_summary(self, text="Clase detenida. ¿Quieres un resumen para repasar?"):
        if self._summary_offer is not None:
            return
        card = QWidget()
        card.setStyleSheet("QWidget { background: #20262e; border-radius: 11px; }")
        _enable_hfw(card)
        v = QVBoxLayout(card)
        v.setContentsMargins(11, 8, 11, 10)
        v.setSpacing(6)
        hd = QHBoxLayout()
        hd.setContentsMargins(0, 0, 0, 0)
        hd.setSpacing(5)
        ic = QLabel()
        ic.setPixmap(icon("fa5s.file-alt", "#7fb0ff").pixmap(14, 14))
        ic.setStyleSheet("background: transparent;")
        hd.addWidget(ic)
        lb = QLabel("Resumen")
        lb.setStyleSheet("color: #7fb0ff; background: transparent; font-size: 11px;"
                         " font-weight: 500;")
        hd.addWidget(lb)
        hd.addStretch(1)
        v.addLayout(hd)
        t = _WrapLabel(text)
        t.setStyleSheet("color: #e6e6e6; background: transparent; font-size: 13px;")
        _enable_hfw(t)
        v.addWidget(t)
        row = QHBoxLayout()
        row.setSpacing(6)
        yes = QPushButton("Crear resumen")
        yes.setCursor(Qt.PointingHandCursor)
        yes.setFocusPolicy(Qt.NoFocus)
        yes.setStyleSheet(_BTN_SEND)
        yes.clicked.connect(self._accept_summary_offer)
        row.addWidget(yes)
        no = QPushButton("Ahora no")
        no.setCursor(Qt.PointingHandCursor)
        no.setFocusPolicy(Qt.NoFocus)
        no.setStyleSheet(
            "QPushButton { background: #2a2e3a; color: #9aa3b0; border: none;"
            " border-radius: 7px; font-size: 12px; padding: 6px 12px; }"
            " QPushButton:hover { background: #3a3f4d; }")
        no.clicked.connect(self._decline_summary_offer)
        row.addWidget(no)
        row.addStretch(1)
        v.addLayout(row)
        self._summary_offer = card
        # Detener es una acción del usuario: llevarlo hasta la oferta aunque estuviera
        # leyendo arriba (si no, el aviso queda fuera de vista y no se entera).
        self._stick_to_bottom = True
        self._jump_btn.hide()
        self._add_row(card, full=True)

    def _accept_summary_offer(self):
        self.dismiss_summary_offer()
        self.summary_offer_accepted.emit()

    def _decline_summary_offer(self):
        # "Ahora no" solo descarta la oferta. Detener la escucha NO cierra la conversación
        # (se puede seguir preguntando sobre el curso con todo el contexto), así que aquí
        # no pintamos la tarjeta de contexto: eso sugeriría un "empezar de cero" falso.
        self.dismiss_summary_offer()

    def dismiss_summary_offer(self):
        if self._summary_offer is not None:
            self._chat_v.removeWidget(self._summary_offer)
            self._summary_offer.hide()
            self._summary_offer.deleteLater()
            self._summary_offer = None

    def add_summary_ready_card(self):
        """Tarjeta pequeña "Resumen listo" que reabre el repaso completo al tocarla
        (el documento entero NO cabe cómodo en una burbuja)."""
        card = _ClickCard()
        card.setStyleSheet(
            "QFrame { background: #20262e; border: 1px solid #2a3542; border-radius: 10px; }"
            " QFrame:hover { border: 1px solid #3d5a80; }")
        ch = QHBoxLayout(card)
        ch.setContentsMargins(11, 9, 10, 9)
        ch.setSpacing(9)
        ci = QLabel()
        ci.setPixmap(icon("fa5s.file-alt", "#7fb0ff").pixmap(15, 15))
        ci.setStyleSheet("background: transparent; border: none;")
        ch.addWidget(ci)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        t1 = QLabel("Resumen listo")
        t1.setStyleSheet("color: #7fb0ff; background: transparent; border: none;"
                         " font-size: 11px; font-weight: 600;")
        col.addWidget(t1)
        t2 = QLabel("Toca para abrir el repaso completo")
        t2.setStyleSheet("color: #9aa3b0; background: transparent; border: none;"
                         " font-size: 12px;")
        col.addWidget(t2)
        ch.addLayout(col, 1)
        cv = QLabel()
        cv.setPixmap(icon("fa5s.chevron-right", "#5c6370").pixmap(11, 11))
        cv.setStyleSheet("background: transparent; border: none;")
        ch.addWidget(cv)
        card.clicked.connect(self.summary_card_clicked.emit)
        self._add_row(card, full=True)

    # ── Scroll inteligente del chat ──────────────────────────────────────────────
    _STICK_MARGIN = 24   # a menos de esto del fondo se considera "abajo" (px)

    def _scroll_chat(self):
        if not self._stick_to_bottom:
            return   # el usuario subió a leer: no robarle el scroll
        sb = self.verticalScrollBar()
        QTimer.singleShot(
            0, lambda: sb.setValue(sb.maximum()) if self._stick_to_bottom else None)

    def _on_chat_scrolled(self, value):
        sb = self.verticalScrollBar()
        at_bottom = value >= sb.maximum() - self._STICK_MARGIN
        self._stick_to_bottom = at_bottom
        self._jump_btn.setVisible(not at_bottom)

    def _on_chat_range(self, _lo, hi):
        # Llega contenido nuevo (crece el rango): seguirlo solo si estamos pegados abajo.
        sb = self.verticalScrollBar()
        if self._stick_to_bottom:
            sb.setValue(hi)
        else:
            self._jump_btn.setVisible(sb.value() < hi - self._STICK_MARGIN)

    def _jump_to_latest(self):
        self._stick_to_bottom = True
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())
        self._jump_btn.hide()

    def _position_jump_btn(self):
        m = 10
        self._jump_btn.move(self.width() - self._jump_btn.width() - m,
                            self.height() - self._jump_btn.height() - m)

    def resizeEvent(self, event):
        # Reemplaza al eventFilter que el overlay instalaba sobre el scroll: al ser el
        # panel el propio QScrollArea, basta con reposicionar el ⬇ aquí.
        super().resizeEvent(event)
        self._position_jump_btn()
        width, alive = self._bubble_max_width(), []
        for bubble in self._bubbles:
            try:
                bubble.setMaximumWidth(width)
                alive.append(bubble)
            except RuntimeError:
                pass   # la burbuja ya fue destruida (su fila se eliminó)
        self._bubbles = alive
