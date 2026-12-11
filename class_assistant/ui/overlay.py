"""Ventana flotante principal del Asistente de clase.

Panel sin bordes, translúcido, siempre al frente y redimensionable. Barra
superior: título · opacidad · transcripción · plegar · ocultar. Distribución:
fila hero (Escuchar + micrófono) · transcripción · chat · pregunta.

Desde la fase 4 esta clase es la COMPOSITORA: las piezas viven en
class_assistant/ui/panels/ (control_bar, transcript_panel, chat_panel,
window_frame). Aquí quedan el estado de la sesión (idle/listening/paused,
toggles, último resumen), la fila de pregunta, el menú ⋯, los diálogos, la
captura de diapositiva y toda la API pública que usan controller.py y main.py.
"""

import logging
from datetime import datetime

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget

from class_assistant.ui.dialogs import CourseDialog, SessionsDialog, SummaryDialog
from class_assistant.ui.icons import icon
from class_assistant.ui.panels import ChatPanel, ControlBar, TranscriptPanel, WindowFrameMixin
from class_assistant.ui.settings_dialog import SettingsDialog
from class_assistant.ui.theme import _BTN_SEND, _INPUT_STYLE, _MENU_STYLE
from class_assistant.ui.widgets import ResizeHandle, _TouchLineEdit

_log = logging.getLogger(__name__)


class AssistantOverlay(WindowFrameMixin, QWidget):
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
    session_summary_requested = pyqtSignal(str)   # resumen de UNA sesión guardada (ruta)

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
        self._last_summary = None       # último repaso generado (reabrible desde el menú)
        self._last_summary_meta = None  # meta de su sesión si no es la clase en curso
        self._summary_dlg = None        # ref viva del diálogo no modal
        self._init_window_frame()       # arrastre / redimensionado / plegado (ver panels/window_frame.py)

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
        self._ensure_on_screen()
        self.setWindowOpacity(self._settings.get_opacity())

    def _ensure_on_screen(self):
        """Rescata la ventana si su posición guardada quedó fuera de todo monitor
        visible (p. ej. se desconectó la pantalla donde estaba, o cambió la
        resolución): un overlay invisible parece app rota. La reubica centrada
        en la pantalla primaria y persiste la nueva posición."""
        geo = self.geometry()
        if any(geo.intersects(screen.geometry())
               for screen in QGuiApplication.screens()):
            return
        _log.warning("posición guardada %s fuera de pantalla; reubicando", geo)
        center = QGuiApplication.primaryScreen().availableGeometry().center()
        self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        self._settings.save_window_pos(self.x(), self.y())

    # ── Construcción de la UI (composición de paneles) ──────────────────────────
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        # Cabecera + fila hero + herramientas (ver panels/control_bar.py)
        self._controls = ControlBar(self)
        self._controls.menu_clicked.connect(self._show_main_menu)
        self._controls.collapse_clicked.connect(self._collapse)
        self._controls.hide_clicked.connect(self.hide)
        self._controls.listen_clicked.connect(self._on_listen_clicked)
        self._controls.stop_clicked.connect(self._on_stop_clicked)
        self._controls.mic_clicked.connect(self._on_mic_clicked)
        self._controls.rescue_clicked.connect(self.catchup_requested)
        self._controls.focus_clicked.connect(self._on_focus_clicked)
        self._controls.slide_clicked.connect(self._on_slide_clicked)
        root.addWidget(self._controls)

        # Transcripción (oculta, altura fija; ver panels/transcript_panel.py)
        self._transcript = TranscriptPanel(self)
        root.addWidget(self._transcript)

        # Chat (burbujas, crece; ver panels/chat_panel.py)
        self._chat = ChatPanel(self._settings, self)
        self._chat.context_clicked.connect(self._open_context)
        self._chat.summary_offer_accepted.connect(self.summary_requested)
        self._chat.summary_card_clicked.connect(self._open_last_summary)
        root.addWidget(self._chat, 1)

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
            self._chat.dismiss_summary_offer()   # nueva grabación: la oferta anterior caduca

    def _on_stop_clicked(self):
        if self._ui_state == "idle":
            return
        was_listening = self._ui_state == "listening"
        self.set_ui_state("idle")
        if was_listening:
            self.listen_toggled.emit(False)   # corta el audio si seguía sonando
        self.stop_requested.emit()            # el controlador cierra la sesión
        if self._session_dirty:               # solo si ESTA clase produjo transcripción
            self._chat.offer_summary()
        self._session_dirty = False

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
        self._chat.clear_chat()

    def _toggle_transcript(self):
        self._transcript_visible = not self._transcript_visible
        self._transcript.setVisible(self._transcript_visible)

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
        docs_first = bool(self._settings.get("docs_priority", True))
        add("fa5s.check-square" if docs_first else "fa5s.square",
            "Priorizar mis documentos", self._toggle_docs_priority)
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
        menu.exec_(self._controls.menu_global_pos())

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
            self._chat.refresh_context_card()

    def _toggle_docs_priority(self):
        """Interruptor «Priorizar mis documentos». El asistente lee el ajuste en cada
        respuesta, así que basta con guardarlo: surte efecto en la siguiente."""
        on = not bool(self._settings.get("docs_priority", True))
        self._settings.set("docs_priority", on)
        has_docs = self._course is not None and self._course.has_material()
        if on and not has_docs:
            msg = ("Priorizar documentos: activado, pero aún no hay material. Adjúntalo "
                   "en «Contexto de la clase».")
        elif on:
            msg = ("Priorizar documentos: activado. Responderé primero con lo que dicen "
                   "tus documentos, citando la fuente, y avisaré si algo no está en ellos.")
        else:
            msg = ("Priorizar documentos: desactivado. Tus documentos quedan como un "
                   "apoyo más.")
        self.show_toast(msg, "warn")

    def _open_sessions(self):
        dlg = SessionsDialog(self)
        dlg.summary_requested.connect(self.session_summary_requested)
        dlg.exec_()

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
        # Encabezado: el de la sesión resumida si es una clase guardada; si no, el
        # curso/tema actuales (la clase que se acaba de dar).
        meta = self._last_summary_meta
        if meta:
            topic = (meta.get("topic") or "").strip()
            course = (meta.get("course") or "").strip()
            started = (meta.get("started") or "").replace("T", " ")[:16]
        else:
            topic = (self._settings.get("course_topic", "") or "").strip()
            course = (self._settings.get("course_folder", "") or "").strip()
            started = datetime.now().strftime("%Y-%m-%d %H:%M")
        self._summary_dlg = SummaryDialog(
            self, self._last_summary, topic=topic, course=course, started=started)
        self._summary_dlg.show()
        self._summary_dlg.raise_()
        self._summary_dlg.activateWindow()

    # ── API pública para el controlador ─────────────────────────────────────────
    def set_ui_state(self, state: str):
        """Estado de la grabación: 'idle' | 'listening' | 'paused'. Fuente de verdad de
        los controles del héroe, la píldora REC/PAUSA y la barra de herramientas."""
        self._ui_state = state
        self._listening = state == "listening"
        self._controls.apply_state(state)
        if self._collapsed_icon is not None:
            self._collapsed_icon.set_listening(self._listening)

    def set_listening(self, on: bool):
        """Compatibilidad (p. ej. error de STT → pausa): mapea el booleano al estado."""
        self.set_ui_state("listening" if on else
                          ("paused" if self._ui_state != "idle" else "idle"))

    def set_mic(self, on: bool):
        self._mic_on = on
        self._controls.set_mic(on)

    def set_focus(self, on: bool):
        self._focus_on = on
        self._controls.set_focus_mode(on)

    def set_rescue_enabled(self, on: bool):
        self._controls.set_rescue_enabled(on)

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
        self._transcript.append_final(text, speaker)

    def set_transcript_partial(self, text: str):
        pass  # reservado para la Fase 2

    # ── API pública delegada al chat ────────────────────────────────────────────
    def add_user_question(self, text: str):
        self._chat.add_user_question(text)

    def answer_start(self):
        self._chat.answer_start()

    def answer_append(self, chunk: str):
        self._chat.answer_append(chunk)

    def answer_finish(self, full: str = ""):
        self._chat.answer_finish(full)

    def answer_fail(self, msg: str):
        self._chat.answer_fail(msg)

    def answer_set(self, text: str):
        """Respuesta completa de una vez (compatibilidad; también renderiza markdown)."""
        self._chat.answer_set(text)

    def show_proactive(self, text: str):
        self._chat.show_proactive(text)

    def show_catchup(self, text: str):
        self._chat.show_catchup(text)

    def show_toast(self, message: str, level: str = "error"):
        self._chat.show_toast(message, level)

    def add_slide_thumbnail(self, pix):
        self._chat.add_slide_thumbnail(pix)

    def show_slide_loading(self):
        self._chat.show_slide_loading()

    def dismiss_slide_loading(self):
        self._chat.dismiss_slide_loading()

    def slide_stream_append(self, chunk: str):
        self._chat.slide_stream_append(chunk)

    def show_slide_explanation(self, text: str):
        self._chat.show_slide_explanation(text)

    def show_summary_loading(self):
        self._chat.show_summary_loading()

    def dismiss_summary_loading(self):
        self._chat.dismiss_summary_loading()

    def offer_summary(self, text: str):
        """Tarjeta «¿genero el resumen?» con un texto propio (clase de ayer sin resumir)."""
        self._chat.offer_summary(text)

    def show_summary_result(self, text: str, meta=None):
        """El repaso llega: abre la ventana amplia y deja en el chat una tarjeta pequeña
        para reabrirla (el documento completo NO cabe cómodo en una burbuja). `meta` =
        la de su sesión cuando el resumen es de una clase guardada."""
        self._chat.dismiss_summary_loading()
        self._last_summary = (text or "").strip()
        self._last_summary_meta = meta
        if not self._last_summary:
            return
        self._chat.add_summary_ready_card()
        self._open_last_summary()

    def set_summary_enabled(self, on: bool):
        # El resumen vive en el menú ⋯ (se reconstruye al abrirlo); basta con el flag.
        self._summary_enabled = on
