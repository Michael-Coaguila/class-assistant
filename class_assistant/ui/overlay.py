"""Ventana flotante principal del Asistente de clase.

Panel sin bordes, translúcido, siempre al frente y redimensionable. Barra
superior: título · opacidad · transcripción · plegar · ocultar. Distribución:
fila hero (Escuchar + micrófono) · transcripción · chat · pregunta.
"""

import logging
from datetime import datetime

from PyQt5.QtCore import QEvent, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QGuiApplication, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from class_assistant.text_format import esc as _esc
from class_assistant.text_format import md_to_html as _md_to_html
from class_assistant.ui.dialogs import CourseDialog, SessionsDialog, SummaryDialog
from class_assistant.ui.icons import icon, spin
from class_assistant.ui.settings_dialog import SettingsDialog
from class_assistant.ui.theme import (
    _BTN_FOCUS_OFF,
    _BTN_FOCUS_ON,
    _BTN_LISTEN_OFF,
    _BTN_MIC_OFF,
    _BTN_MIC_ON,
    _BTN_PAUSE,
    _BTN_RESCUE,
    _BTN_SEND,
    _BTN_STOP,
    _BTN_TOP,
    _INPUT_STYLE,
    _MENU_STYLE,
    _OPACITY_PRESETS,
    _SCROLLBAR,
    _SLIDER_STYLE,
    _TRANSCRIPT_STYLE,
)
from class_assistant.ui.widgets import (
    CollapsedIcon,
    ResizeHandle,
    _ClickCard,
    _ElideLabel,
    _enable_hfw,
    _enable_kinetic_scroll,
    _TouchLineEdit,
    _WrapLabel,
)

_log = logging.getLogger(__name__)

try:
    import win32con
    import win32gui
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False


class AssistantOverlay(QWidget):
    listen_toggled = pyqtSignal(bool)   # audio on/off (Escuchar/Reanudar=True, Pausar=False)
    stop_requested = pyqtSignal()       # Detener: fin de la clase (cierra la sesión)
    slide_captured = pyqtSignal(object) # QPixmap de la pantalla (diapositiva del profe)
    mic_toggled = pyqtSignal(bool)
    question_submitted = pyqtSignal(str, bool)   # (texto, a_fondo)
    new_conversation = pyqtSignal()
    settings_applied = pyqtSignal()
    catchup_requested = pyqtSignal()
    focus_toggled = pyqtSignal(bool)
    summary_requested = pyqtSignal()

    def __init__(self, settings):
        super().__init__()
        self._settings = settings
        # Máquina de estados de la grabación: idle | listening | paused.
        # _listening se mantiene como derivado (== "listening") para blink/icono plegado.
        self._ui_state = "idle"
        self._listening = False
        self._session_dirty = False   # ESTA clase produjo transcripción (decide la oferta)
        self._mic_on = False
        self._focus_on = False
        self._course = None
        self._term_generator = None
        self._transcript_visible = False
        self._deep_on = False           # "A fondo": usar el modelo profundo en la próxima pregunta
        self._summary_enabled = True    # habilita/deshabilita "Resumen de la clase" en el menú ⋯
        self._summary_offer = None      # tarjeta "¿quieres un resumen?" tras detener (una a la vez)
        self._summary_loading = None    # tarjeta "generando resumen…" (una a la vez)
        self._slide_loading = None      # tarjeta "analizando diapositiva…" (una a la vez)
        self._last_summary = None       # último repaso generado (reabrible desde el menú)
        self._summary_dlg = None        # ref viva del diálogo no modal
        self._ctx_bodies = []           # cuerpos de las tarjetas de contexto vivas (refresco)
        self._collapsed_icon = None
        self._drag_pos = None
        self._resizing = False
        self._resize_start = QPoint()
        self._resize_start_size = (0, 0)
        self._dot_on = True

        # Overlay que no roba foco a la clase. (La escritura por deslizamiento del teclado
        # táctil no es posible: Qt 5 usa el sistema de entrada heredado IMM de Windows, no
        # el moderno TSF que requiere el deslizamiento; por eso usamos dictado por voz.)
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(280, 320)

        self._build_ui()

        self._resize_handle = ResizeHandle(self)
        self._resize_handle.raise_()

        w, h = self._settings.get_window_size()
        self.resize(w, h)
        pos = self._settings.get_window_pos()
        if pos:
            self.move(pos[0], pos[1])
        self.setWindowOpacity(self._settings.get_opacity())

        self._blink = QTimer(self)
        self._blink.setInterval(600)
        self._blink.timeout.connect(self._toggle_dot)

    # ── Construcción de la UI ───────────────────────────────────────────────────
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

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
                                           self._show_main_menu)
        top.addWidget(self._menu_btn)
        top.addWidget(self._mini_button("fa5s.window-minimize", "Plegar a un icono flotante",
                                        self._collapse))
        top.addWidget(self._mini_button("fa5s.times", "Ocultar (Ctrl+Shift+A para volver)",
                                        self.hide))
        root.addWidget(self._top_bar)

        # Fila hero (el estado de grabación lo indica la píldora REC de la cabecera)
        listen_row = QHBoxLayout()
        listen_row.setSpacing(8)
        self._listen_btn = QPushButton("  Escuchar")
        self._listen_btn.setIcon(icon("fa5s.play", "#ffffff"))
        self._listen_btn.setMinimumHeight(40)
        self._listen_btn.setFocusPolicy(Qt.NoFocus)
        self._listen_btn.setStyleSheet(_BTN_LISTEN_OFF)
        self._listen_btn.clicked.connect(self._on_listen_clicked)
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
        self._stop_btn.clicked.connect(self._on_stop_clicked)
        self._stop_btn.setVisible(False)
        listen_row.addWidget(self._stop_btn)
        self._mic_btn = QPushButton()
        self._mic_btn.setIcon(icon("fa5s.microphone", "#cdd6e0"))
        self._mic_btn.setIconSize(QSize(18, 18))
        self._mic_btn.setFixedSize(44, 40)
        self._mic_btn.setFocusPolicy(Qt.NoFocus)
        self._mic_btn.setToolTip("Activar mi micrófono (transcribe tu voz como 'Tú')")
        self._mic_btn.setStyleSheet(_BTN_MIC_OFF)
        self._mic_btn.clicked.connect(self._on_mic_clicked)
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
        self._rescue_btn.clicked.connect(lambda: self.catchup_requested.emit())
        tools_row.addWidget(self._rescue_btn, 1)
        self._focus_btn = QPushButton("  Modo focus")
        self._focus_btn.setIcon(icon("fa5s.bullseye", "#cdd6e0"))
        self._focus_btn.setMinimumHeight(28)
        self._focus_btn.setFocusPolicy(Qt.NoFocus)
        self._focus_btn.setToolTip("Vigila todo lo que dice el profe y sugiere solo")
        self._focus_btn.setStyleSheet(_BTN_FOCUS_OFF)
        self._focus_btn.clicked.connect(self._on_focus_clicked)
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
        self._slide_btn.clicked.connect(self._on_slide_clicked)
        tools_row.addWidget(self._slide_btn)
        self._tools_bar.setVisible(False)
        root.addWidget(self._tools_bar)

        # Transcripción (oculta, altura fija)
        self._transcript = QTextEdit()
        self._transcript.setReadOnly(True)
        self._transcript.setFixedHeight(64)
        self._transcript.setStyleSheet(_TRANSCRIPT_STYLE)
        self._transcript.setPlaceholderText("Transcripción de la clase en vivo…")
        self._transcript.setVisible(False)
        _enable_kinetic_scroll(self._transcript)
        root.addWidget(self._transcript)

        # Chat (burbujas, crece)
        self._chat_scroll = QScrollArea()
        self._chat_scroll.setWidgetResizable(True)
        self._chat_scroll.setFrameShape(QFrame.NoFrame)
        # La barra horizontal está oculta por estilo (height:0); desactivarla de verdad
        # evita que el área entre en modo "necesita scroll horizontal" y recorte sin nada
        # con qué desplazarse.
        self._chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._chat_scroll.setStyleSheet(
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
        self._chat_scroll.setWidget(self._chat_content)
        self._chat_scroll.viewport().setStyleSheet("background: transparent;")
        _enable_kinetic_scroll(self._chat_scroll)
        root.addWidget(self._chat_scroll, 1)

        # Scroll inteligente: pegado abajo mientras el usuario no suba; si sube a leer,
        # el contenido nuevo NO roba el scroll y aparece un botón flotante ⬇ para volver.
        self._stick_to_bottom = True
        sb = self._chat_scroll.verticalScrollBar()
        sb.valueChanged.connect(self._on_chat_scrolled)
        sb.rangeChanged.connect(self._on_chat_range)
        self._jump_btn = QPushButton(self._chat_scroll)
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
        self._chat_scroll.installEventFilter(self)   # reposiciona el ⬇ al redimensionar

        # Pregunta (anclada abajo)
        ask_row = QHBoxLayout()
        ask_row.setSpacing(6)
        self._input = _TouchLineEdit()
        self._input.setPlaceholderText("¿A qué se refiere con…?")
        self._input.setStyleSheet(_INPUT_STYLE)
        self._input.setAttribute(Qt.WA_AcceptTouchEvents, True)
        self._input.returnPressed.connect(self._on_send)
        ask_row.addWidget(self._input, 1)
        # Toggle "A fondo" DENTRO del campo (como el clip de WhatsApp): un icono discreto
        # que se ilumina al activarlo. No compite con Enviar y está donde se usa: al escribir.
        # ("Nueva conversación" se movió al menú ⋯: es esporádico, no merece sitio fijo.)
        self._deep_action = self._input.addAction(
            icon("fa5s.brain", "#6b7280"), QLineEdit.TrailingPosition)
        self._deep_action.setToolTip("A fondo: usa el modelo profundo en la próxima pregunta "
                                     "(más lento, para preguntas difíciles)")
        self._deep_action.triggered.connect(self._on_deep_clicked)
        send = QPushButton()
        send.setIcon(icon("fa5s.paper-plane", "#ffffff"))
        send.setIconSize(QSize(16, 16))
        send.setFixedSize(38, 36)
        send.setFocusPolicy(Qt.NoFocus)
        send.setStyleSheet(_BTN_SEND)
        send.clicked.connect(self._on_send)
        ask_row.addWidget(send)
        root.addLayout(ask_row)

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

    # ── Acciones de usuario ─────────────────────────────────────────────────────
    def _on_listen_clicked(self):
        # Cicla: idle→escuchando, escuchando→pausa, pausa→escuchando.
        # La oferta de resumen vive SOLO en Detener (pausar no termina la clase).
        if self._ui_state == "listening":
            self.set_ui_state("paused")
            self.listen_toggled.emit(False)
        else:
            if self._ui_state == "idle":
                self._session_dirty = False   # clase NUEVA: la oferta se decide con lo suyo
            self.set_ui_state("listening")
            self.listen_toggled.emit(True)
            self._dismiss_summary_offer()   # nueva grabación: la oferta anterior caduca

    def _on_stop_clicked(self):
        if self._ui_state == "idle":
            return
        was_listening = self._ui_state == "listening"
        self.set_ui_state("idle")
        if was_listening:
            self.listen_toggled.emit(False)   # corta el audio si seguía sonando
        self.stop_requested.emit()            # el controlador cierra la sesión
        if self._session_dirty:               # solo si ESTA clase produjo transcripción
            self._offer_summary()
        self._session_dirty = False

    # ── Captura de diapositiva ────────────────────────────────────────────────────
    _GRAB_DELAY_MS = 200   # tiempo para que el compositor retire la ventana de pantalla

    def _on_slide_clicked(self):
        # Ocultarse antes de fotografiar: la captura debe mostrar la diapositiva,
        # no nuestro overlay encima.
        self.hide()
        QTimer.singleShot(self._GRAB_DELAY_MS, self._do_grab)

    def _do_grab(self):
        try:
            screen = (QGuiApplication.screenAt(self.frameGeometry().center())
                      or QGuiApplication.primaryScreen())
            pix = screen.grabWindow(0)   # ESA pantalla completa (multi-monitor correcto)
        except Exception as e:  # noqa: BLE001
            pix = None
            _log.warning("captura de pantalla: %s", e)
        self.show()
        self.raise_()
        if pix is None or pix.isNull():
            self.show_toast("No se pudo capturar la pantalla.")
            return
        # La miniatura la pinta el CONTROLADOR tras aceptar la captura (guards de busy /
        # LLM configurado / codificación): así el chat nunca muestra una diapositiva que
        # en realidad se descartó.
        self.slide_captured.emit(pix)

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

    def show_slide_loading(self):
        if getattr(self, "_slide_loading", None) is not None:
            return
        self._slide_loading = self._loading_card(
            "#c79ae0", "Diapositiva", "Analizando la diapositiva…")

    def dismiss_slide_loading(self):
        if getattr(self, "_slide_loading", None) is not None:
            self._chat_v.removeWidget(self._slide_loading)
            self._slide_loading.hide()
            self._slide_loading.deleteLater()
            self._slide_loading = None

    def show_slide_explanation(self, text: str):
        self.dismiss_slide_loading()
        self._add_row(self._card(text, "#241e2c", "#c79ae0", "fa5s.image", "Diapositiva",
                                 copy_text=(text or "").strip()), full=True)

    def _offer_summary(self):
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
        t = _WrapLabel("Clase detenida. ¿Quieres un resumen para repasar?")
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
        self._dismiss_summary_offer()
        self.summary_requested.emit()

    def _decline_summary_offer(self):
        # "Ahora no" solo descarta la oferta. Detener la escucha NO cierra la conversación
        # (se puede seguir preguntando sobre el curso con todo el contexto), así que aquí
        # no pintamos la tarjeta de contexto: eso sugeriría un "empezar de cero" falso.
        self._dismiss_summary_offer()

    def _dismiss_summary_offer(self):
        if self._summary_offer is not None:
            self._chat_v.removeWidget(self._summary_offer)
            self._summary_offer.hide()
            self._summary_offer.deleteLater()
            self._summary_offer = None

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

    def _on_mic_clicked(self):
        self.set_mic(not self._mic_on)
        self.mic_toggled.emit(self._mic_on)

    def _on_focus_clicked(self):
        self.set_focus(not self._focus_on)
        self.focus_toggled.emit(self._focus_on)

    def _on_send(self):
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self.add_user_question(text)
        deep = self._deep_on
        self.question_submitted.emit(text, deep)
        # "A fondo" es de un solo uso: se apaga tras enviar para no encarecer sin querer.
        if self._deep_on:
            self._deep_on = False
            self._deep_action.setIcon(icon("fa5s.brain", "#6b7280"))

    def _on_deep_clicked(self):
        self._deep_on = not self._deep_on
        self._deep_action.setIcon(
            icon("fa5s.brain", "#7fb0ff" if self._deep_on else "#6b7280"))

    def _on_new_conversation_clicked(self):
        # Olvida el hilo de preguntas (controller) y limpia la ventana: vuelve el estado
        # inicial con la tarjeta de contexto, listo para empezar de cero.
        self.new_conversation.emit()
        self._clear_chat()

    def _toggle_transcript(self):
        self._transcript_visible = not self._transcript_visible
        self._transcript.setVisible(self._transcript_visible)

    # ── Menú principal (⋯): lo esporádico, con nombre y texto ───────────────────
    def _show_main_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet(_MENU_STYLE)

        def add(icon_name, text, slot, enabled=True):
            act = menu.addAction(icon(icon_name, "#9aa3b0"), text)
            act.setEnabled(enabled)
            act.triggered.connect(slot)

        add("fa5s.eraser", "Nueva conversación", self._on_new_conversation_clicked)
        add("fa5s.file-alt", "Resumen de la clase",
            lambda: self.summary_requested.emit(), enabled=self._summary_enabled)
        add("fa5s.eye", "Ver último resumen", self._open_last_summary,
            enabled=self._last_summary is not None)
        add("fa5s.folder-open", "Sesiones guardadas", self._open_sessions)
        add("fa5s.book", "Contexto de la clase", self._open_context)
        menu.addSeparator()
        add("fa5s.align-left",
            "Ocultar transcripción" if self._transcript_visible else "Ver transcripción",
            self._toggle_transcript)
        add("fa5s.cog", "Configuración", self._open_settings)
        # Opacidad como PIE del menú, separada y centrada: no es un ítem (no se sombrea
        # al pasar el ratón como los demás), así que no debe fingir serlo — como sección
        # propia se lee intencional. Interactuar con el slider no cierra el menú.
        menu.addSeparator()
        menu.addAction(self._opacity_widget_action(menu))
        menu.exec_(self._menu_btn.mapToGlobal(self._menu_btn.rect().bottomLeft()) + QPoint(0, 4))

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

    # ── Configuración (dispositivos · STT local/nube · LLM) ──────────────────────
    def _open_settings(self):
        try:
            from class_assistant import audio_capture
            outputs = audio_capture.AudioCapture.list_output_loopback_devices()
            inputs = audio_capture.AudioCapture.list_input_devices()
        except Exception as e:  # noqa: BLE001
            self.show_toast(f"No se pudieron listar dispositivos: {e}")
            outputs, inputs = [], []
        dlg = SettingsDialog(self, self._settings, outputs, inputs, self._course)
        if dlg.exec_() == QDialog.Accepted:
            self.settings_applied.emit()

    def _open_context(self):
        dlg = CourseDialog(self, self._settings, self._course, self._term_generator)
        if dlg.exec_() == QDialog.Accepted:
            self.settings_applied.emit()
            self._refresh_context_card()

    def _refresh_context_card(self):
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

    def _open_sessions(self):
        SessionsDialog(self).exec_()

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

    # ── API pública para el controlador ─────────────────────────────────────────
    def set_ui_state(self, state: str):
        """Estado de la grabación: 'idle' | 'listening' | 'paused'. Fuente de verdad de
        los controles del héroe, la píldora REC/PAUSA y la barra de herramientas."""
        self._ui_state = state
        self._listening = state == "listening"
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
        if self._collapsed_icon is not None:
            self._collapsed_icon.set_listening(listening)

    def set_listening(self, on: bool):
        """Compatibilidad (p. ej. error de STT → pausa): mapea el booleano al estado."""
        self.set_ui_state("listening" if on else
                          ("paused" if self._ui_state != "idle" else "idle"))

    def set_mic(self, on: bool):
        self._mic_on = on
        self._mic_btn.setStyleSheet(_BTN_MIC_ON if on else _BTN_MIC_OFF)
        self._mic_btn.setIcon(icon("fa5s.microphone", "#ffffff" if on else "#cdd6e0"))

    def set_focus(self, on: bool):
        self._focus_on = on
        self._focus_btn.setStyleSheet(_BTN_FOCUS_ON if on else _BTN_FOCUS_OFF)
        self._focus_btn.setIcon(icon("fa5s.bullseye", "#ffffff" if on else "#cdd6e0"))
        self._focus_btn.setText("  Focus activo" if on else "  Modo focus")

    def set_rescue_enabled(self, on: bool):
        self._rescue_btn.setEnabled(on)
        self._rescue_btn.setText("  Rescate" if on else "  Analizando…")

    def attach_course(self, course):
        """El controlador inyecta su CourseContext para que el diálogo de Configuración
        pueda leer/guardar el material del curso."""
        self._course = course

    def set_term_generator(self, fn):
        """El controlador inyecta el runner asíncrono fn(topic, existing, on_done, on_error)
        que autogenera términos técnicos vía LLM para el panel de contexto."""
        self._term_generator = fn

    def append_transcript_final(self, text: str, speaker: str = None):
        self._session_dirty = True
        if speaker == "Tú":
            html = f'<span style="color:#c79ae0;"><b>Tú:</b></span> {_esc(text)}'
        elif speaker:
            html = f'<span style="color:#8a93a0;"><b>{_esc(speaker)}:</b></span> {_esc(text)}'
        else:
            html = _esc(text)
        self._transcript.append(html)
        sb = self._transcript.verticalScrollBar()
        sb.setValue(sb.maximum())

    def set_transcript_partial(self, text: str):
        pass  # reservado para la Fase 2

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
        card.clicked.connect(self._open_context)
        self._ctx_bodies.append(body)
        return card

    def _add_context_row(self):
        """Inserta una tarjeta de contexto como fila del chat. Hoy sin usar: se reservó
        para el flujo multi-clase (cambiar de curso a mitad de uso), aún no construido.
        Detener la escucha NO amerita mostrarla: la conversación sigue viva."""
        self._add_row(self._make_context_card(), full=True)
        self._refresh_context_card()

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
        self._refresh_context_card()

    def _clear_chat(self):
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
        self._stick_to_bottom = True
        self._jump_btn.hide()
        self._build_placeholder()

    def _drop_placeholder(self):
        if self._chat_placeholder is not None:
            self._chat_v.removeWidget(self._chat_placeholder)
            self._chat_placeholder.hide()
            self._chat_placeholder.deleteLater()
            self._chat_placeholder = None
            # su tarjeta de contexto muere con él; _refresh_context_card purga el registro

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

    def _bubble(self, text, bg, fg, sender=None, sender_color=None):
        b = QWidget()
        b.setStyleSheet(f"QWidget {{ background: {bg}; border-radius: 12px; }}")
        b.setMaximumWidth(300)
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
            hd.addWidget(self._copy_button(copy_text))
        v.addLayout(hd)
        t = _WrapLabel("")
        t.setTextFormat(Qt.RichText)
        t.setText(_md_to_html(text))     # las tarjetas (sugerencia/rescate/resumen) usan markdown
        t.setStyleSheet("color: #e6e6e6; background: transparent; font-size: 13px;")
        _enable_hfw(t)
        v.addWidget(t)
        return c

    def add_user_question(self, text: str):
        b, _ = self._bubble(text, "#2980B9", "#ffffff")
        self._add_row(b, right=True)

    def _assistant_bubble(self):
        """Burbuja del asistente con cabecera (etiqueta + botón copiar). Devuelve
        (burbuja, etiqueta, boton_copiar). El botón copia el texto CRUDO (markdown), no el
        HTML renderizado; su texto se guarda en `copy_btn._raw`."""
        b = QWidget()
        b.setStyleSheet("QWidget { background: #262a36; border-radius: 12px; }")
        b.setMaximumWidth(300)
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

    def answer_start(self):
        b, lbl, copy_btn = self._assistant_bubble()
        self._stream_label = lbl
        self._stream_copy_btn = copy_btn
        self._stream_raw = ""
        lbl.setTextFormat(Qt.PlainText)   # texto crudo mientras llega (sin parpadeo de HTML)
        self._add_row(b, right=False)

    def answer_append(self, chunk: str):
        if getattr(self, "_stream_label", None) is None:
            return
        self._stream_raw += chunk
        self._stream_copy_btn._raw = self._stream_raw
        self._stream_label.setText(self._stream_raw)
        self._scroll_chat()

    def answer_finish(self, full: str = ""):
        if getattr(self, "_stream_label", None) is None:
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
        if getattr(self, "_stream_label", None) is not None and self._stream_raw.strip():
            self.answer_finish(self._stream_raw)
        else:
            self._stream_label = self._stream_copy_btn = None
            self._stream_raw = ""
        self.show_toast(msg)

    def answer_set(self, text: str):
        """Respuesta completa de una vez (compatibilidad; también renderiza markdown)."""
        b, lbl, copy_btn = self._assistant_bubble()
        raw = (text or "").strip()
        copy_btn._raw = raw
        lbl.setText(_md_to_html(raw))
        self._add_row(b, right=False)

    def show_proactive(self, text: str):
        self._add_row(self._card(text, "#1e2a20", "#9ad29a", "fa5s.lightbulb", "Sugerencia",
                                 copy_text=(text or "").strip()), full=True)

    def show_catchup(self, text: str):
        self._add_row(self._card(text, "#2a2218", "#ffcc80", "fa5s.life-ring", "Rescate",
                                 copy_text=(text or "").strip()), full=True)

    def show_summary_result(self, text: str):
        """El repaso llega: abre la ventana amplia y deja en el chat una tarjeta pequeña
        para reabrirla (el documento completo NO cabe cómodo en una burbuja)."""
        self.dismiss_summary_loading()
        self._last_summary = (text or "").strip()
        if not self._last_summary:
            return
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
        card.clicked.connect(self._open_last_summary)
        self._add_row(card, full=True)
        self._open_last_summary()

    def _open_last_summary(self):
        if not self._last_summary:
            return
        # Una sola ventana de resumen: cerrar la anterior evita apilar diálogos (y que
        # quede visible un resumen OBSOLETO junto al nuevo).
        if self._summary_dlg is not None:
            try:
                self._summary_dlg.close()
                self._summary_dlg.deleteLater()
            except RuntimeError:
                pass   # ya destruida
        topic = (self._settings.get("course_topic", "") or "").strip()
        course = (self._settings.get("course_folder", "") or "").strip()
        self._summary_dlg = SummaryDialog(
            self, self._last_summary, topic=topic, course=course,
            started=datetime.now().strftime("%Y-%m-%d %H:%M"))
        self._summary_dlg.show()
        self._summary_dlg.raise_()
        self._summary_dlg.activateWindow()

    def set_summary_enabled(self, on: bool):
        # El resumen vive en el menú ⋯ (se reconstruye al abrirlo); basta con el flag.
        self._summary_enabled = on

    def show_toast(self, message: str, level: str = "error"):
        if level == "error":
            self._add_row(self._card(message, "#2a1c1c", "#ff8a80",
                                     "fa5s.exclamation-circle", "Error"), full=True)
        else:
            self._add_row(self._card(message, "#2a2218", "#ffcc80",
                                     "fa5s.exclamation-triangle", "Aviso"), full=True)

    # ── Scroll inteligente del chat ──────────────────────────────────────────────
    _STICK_MARGIN = 24   # a menos de esto del fondo se considera "abajo" (px)

    def _scroll_chat(self):
        if not self._stick_to_bottom:
            return   # el usuario subió a leer: no robarle el scroll
        sb = self._chat_scroll.verticalScrollBar()
        QTimer.singleShot(
            0, lambda: sb.setValue(sb.maximum()) if self._stick_to_bottom else None)

    def _on_chat_scrolled(self, value):
        sb = self._chat_scroll.verticalScrollBar()
        at_bottom = value >= sb.maximum() - self._STICK_MARGIN
        self._stick_to_bottom = at_bottom
        self._jump_btn.setVisible(not at_bottom)

    def _on_chat_range(self, _lo, hi):
        # Llega contenido nuevo (crece el rango): seguirlo solo si estamos pegados abajo.
        sb = self._chat_scroll.verticalScrollBar()
        if self._stick_to_bottom:
            sb.setValue(hi)
        else:
            self._jump_btn.setVisible(sb.value() < hi - self._STICK_MARGIN)

    def _jump_to_latest(self):
        self._stick_to_bottom = True
        sb = self._chat_scroll.verticalScrollBar()
        sb.setValue(sb.maximum())
        self._jump_btn.hide()

    def _position_jump_btn(self):
        m = 10
        self._jump_btn.move(self._chat_scroll.width() - self._jump_btn.width() - m,
                            self._chat_scroll.height() - self._jump_btn.height() - m)

    def eventFilter(self, obj, event):
        if obj is self._chat_scroll and event.type() == QEvent.Resize:
            self._position_jump_btn()
        return super().eventFilter(obj, event)

    def _toggle_dot(self):
        self._dot_on = not self._dot_on
        col = "#e74c3c" if self._dot_on else "#5c2620"
        self._rec_dot.setStyleSheet(f"color: {col}; font-size: 9px; background: transparent;")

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
                self._top_bar.geometry().contains(event.pos()):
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
