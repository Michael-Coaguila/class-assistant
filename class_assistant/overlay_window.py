"""
overlay_window.py — Ventana flotante del Asistente de clase.

Panel sin bordes, translúcido, siempre al frente y redimensionable. Reutiliza patrones
de macro-quick-access/overlay.py (flags de ventana, asa de redimensionado, arrastre,
endurecimiento de foco Win32, plegado a icono).

Barra superior: título · ◐ opacidad (icono → popup con presets y % manual) · 👁
transcripción · — plegar a icono flotante · ✕ ocultar.
Distribución: fila hero (Escuchar + 🎙️ micrófono) · transcripción (oculta, altura fija) ·
chat (crece) · pregunta (anclada abajo).
"""

import logging
import os
from datetime import datetime

from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QScroller,
    QSlider,
    QSpinBox,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from class_assistant import session_store
from class_assistant.icons import icon, spin

# Texto puro (escapado HTML + markdown mínimo) vive aparte para poder probarlo sin Qt.
from class_assistant.text_format import esc as _esc
from class_assistant.text_format import md_to_html as _md_to_html

_log = logging.getLogger(__name__)

try:
    import win32con
    import win32gui
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False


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
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    def minimumSizeHint(self):
        # No dejar que el token más largo sin espacios (una URL, ruta o identificador)
        # imponga el ancho mínimo: ese suelo se propaga al contenido del scroll y, como
        # widgetResizable no encoge por debajo del mínimo, empujaría el panel más ancho
        # que el viewport y recortaría por la derecha (sin barra horizontal visible).
        # Solo conservamos la componente de altura.
        return QSize(0, super().minimumSizeHint().height())

    def _sync_height(self):
        w = self.width()
        if w > 0:
            h = self.heightForWidth(w)
            if h > 0 and h != self.minimumHeight():
                self.setMinimumHeight(h)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_height()

    def setText(self, text):
        super().setText(text)
        self._sync_height()  # el streaming cambia el texto sin redimensionar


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
class _DarkDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setStyleSheet(_SETTINGS_STYLE)
        self._drag = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(float(rect.x()), float(rect.y()),
                            float(rect.width()), float(rect.height()), 14.0, 14.0)
        p.fillPath(path, QColor(27, 29, 39))
        p.setPen(QColor(42, 46, 58))
        p.drawPath(path)
        p.end()

    def _header(self, title, icon_name=None):
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(16, 12, 10, 6)
        hl.setSpacing(8)
        if icon_name:
            ic = QLabel()
            ic.setPixmap(icon(icon_name, "#9ad29a").pixmap(18, 18))
            hl.addWidget(ic)
        t = QLabel(title)
        t.setObjectName("section")
        hl.addWidget(t)
        hl.addStretch(1)
        x = QPushButton()
        x.setIcon(icon("fa5s.times", "#9aa3b0"))
        x.setIconSize(QSize(13, 13))
        x.setFixedSize(26, 26)
        x.setFocusPolicy(Qt.NoFocus)
        x.setStyleSheet("QPushButton { background: transparent; border: none; }"
                        " QPushButton:hover { background: #3a3f4d; border-radius: 7px; }")
        x.clicked.connect(self.reject)
        hl.addWidget(x)
        return head

    def _wrap_scroll(self, content):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # Sin scroll horizontal: el contenido se ciñe al ancho del panel (evita que un
        # widget de ancho mínimo grande —p.ej. un nombre de archivo largo— desplace todo
        # hacia la derecha y se salga del borde).
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content.setStyleSheet("background: transparent;")
        scroll.setWidget(content)
        scroll.viewport().setStyleSheet("background: transparent;")
        return scroll

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.pos().y() < 48:
            self._drag = e.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() == Qt.LeftButton:
            self.move(e.globalPos() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None


# ── Ventana de Configuración: dispositivos · STT (local/nube) · LLM ─────────────
class SettingsDialog(_DarkDialog):
    """Diálogo modal que expone todo lo configurable, para que cualquier persona use la
    app sin tocar el código: dispositivos de audio, transcripción local o por API, y el
    modelo de IA (proveedor/clave/modelos). Persiste en settings al pulsar Guardar."""

    def __init__(self, parent, settings, outputs, inputs, course=None):
        super().__init__(parent)
        self._settings = settings
        self._course = course
        self.setMinimumWidth(430)
        self.resize(460, 620)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header("Configuración", "fa5s.cog"))
        content = QWidget()
        v = QVBoxLayout(content)
        v.setContentsMargins(16, 6, 16, 14)
        v.setSpacing(8)

        # ── Audio ──
        v.addWidget(self._section("🔊  Dispositivos de audio"))
        v.addWidget(self._cap("Audio de la clase (salida)"))
        self._out = self._combo(outputs, settings.get("audio_device_index"))
        v.addWidget(self._out)
        v.addWidget(self._cap("Mi micrófono (entrada)"))
        self._mic = self._combo(inputs, settings.get("mic_device_index"))
        v.addWidget(self._mic)

        # ── Transcripción (STT) ──
        v.addWidget(self._section("📝  Transcripción (voz → texto)"))
        self._stt_mode = QComboBox()
        self._fit_combo(self._stt_mode)
        self._stt_mode.addItem("En mi PC — local, gratis (necesita CPU/GPU buena)", "local")
        self._stt_mode.addItem("Por API en la nube — rápido, sin GPU", "cloud")
        self._stt_mode.setCurrentIndex(1 if settings.get("stt_backend") == "cloud" else 0)
        v.addWidget(self._stt_mode)

        # --- Local: modelo + dispositivo (solo en modo local) ---
        self._stt_local_model = QComboBox()
        self._fit_combo(self._stt_local_model)
        for label, val in (("tiny — el más rápido, menos preciso", "tiny"),
                           ("base", "base"),
                           ("small — equilibrio (recomendado en CPU)", "small"),
                           ("medium — más preciso, más lento", "medium"),
                           ("large-v3 — máxima precisión (necesita GPU)", "large-v3"),
                           ("distil-large-v3 — casi large, más rápido", "distil-large-v3")):
            self._stt_local_model.addItem(label, val)
        self._stt_local_model.setCurrentIndex(
            max(0, self._stt_local_model.findData(settings.get("stt_model", "small"))))
        self._stt_device = QComboBox()
        self._fit_combo(self._stt_device)
        for label, val in (("Automático (GPU si hay; si no, CPU)", "auto"),
                           ("GPU (CUDA)", "cuda"), ("CPU", "cpu")):
            self._stt_device.addItem(label, val)
        self._stt_device.setCurrentIndex(
            max(0, self._stt_device.findData(settings.get("stt_device", "auto"))))
        self._stt_local_rows = [
            self._cap("Modelo local"), self._stt_local_model,
            self._cap("Dispositivo"), self._stt_device,
        ]
        for w_ in self._stt_local_rows:
            v.addWidget(w_)

        # --- Nube: proveedor + preajuste + URL/clave/modelo (solo en modo nube) ---
        self._stt_provider = QComboBox()
        self._fit_combo(self._stt_provider)
        self._stt_provider.addItem("OpenAI-compatible (OpenAI, Groq…)", "openai")
        self._stt_provider.addItem("Deepgram (Nova-3)", "deepgram")
        self._stt_provider.setCurrentIndex(
            max(0, self._stt_provider.findData(settings.get("stt_cloud_provider", "openai"))))
        # Preajustes: (etiqueta, proveedor, url, modelo). url="" = endpoint fijo (Deepgram).
        self._stt_presets = [
            ("— Personalizado —", None, None, None),
            ("Groq · whisper-large-v3-turbo (más barato)", "openai",
             "https://api.groq.com/openai/v1", "whisper-large-v3-turbo"),
            ("Groq · whisper-large-v3", "openai",
             "https://api.groq.com/openai/v1", "whisper-large-v3"),
            ("OpenAI · gpt-4o-transcribe (máxima precisión)", "openai",
             "https://api.openai.com/v1", "gpt-4o-transcribe"),
            ("Deepgram · nova-3 (mejor WER + en vivo)", "deepgram", "", "nova-3"),
        ]
        self._stt_preset = QComboBox()
        self._fit_combo(self._stt_preset)
        for i, item in enumerate(self._stt_presets):
            self._stt_preset.addItem(item[0], i)
        self._stt_preset.currentIndexChanged.connect(self._apply_stt_preset)

        self._stt_url = self._line(settings.get("stt_cloud_base_url", ""))
        self._stt_key = self._line(settings.get("stt_cloud_api_key", ""), password=True)
        self._stt_model = self._line(settings.get("stt_cloud_model", ""))
        self._stt_url_cap = self._cap("URL del API (ej. https://api.openai.com/v1)")
        self._stt_cloud_rows = [
            self._cap("Proveedor de nube"), self._stt_provider,
            self._cap("Preajuste (autocompleta proveedor, URL y modelo)"), self._stt_preset,
            self._stt_url_cap, self._stt_url,
            self._cap("Clave de API"), self._stt_key,
            self._cap("Modelo (ej. whisper-large-v3, gpt-4o-transcribe, nova-3)"), self._stt_model,
        ]
        for w_ in self._stt_cloud_rows:
            v.addWidget(w_)
        self._stt_provider.currentIndexChanged.connect(self._sync_stt)
        self._stt_provider.currentIndexChanged.connect(self._on_stt_provider_changed)

        # --- Avanzado (VAD): segmenta la voz; aplica tanto a local como a nube ---
        self._vad_silence = QSpinBox()
        self._vad_silence.setRange(200, 3000)
        self._vad_silence.setSingleStep(50)
        self._vad_silence.setSuffix(" ms")
        self._vad_silence.setValue(int(settings.get("vad_min_silence_ms") or 700))
        self._vad_maxutt = QSpinBox()
        self._vad_maxutt.setRange(4, 40)
        self._vad_maxutt.setSuffix(" s")
        self._vad_maxutt.setValue(int(float(settings.get("vad_max_utterance_s") or 14)))
        self._stt_vad_rows = [
            self._cap("Avanzado — Silencio para cerrar la frase (más = menos cortes a media frase)"),
            self._vad_silence,
            self._cap("Avanzado — Duración máxima por fragmento (menos = trocea los monólogos)"),
            self._vad_maxutt,
        ]
        for w_ in self._stt_vad_rows:
            v.addWidget(w_)

        self._stt_mode.currentIndexChanged.connect(self._sync_stt)
        self._sync_stt()

        # ── LLM ──
        v.addWidget(self._section("🤖  Modelo de IA (respuestas)"))
        self._llm_provider = QComboBox()
        self._fit_combo(self._llm_provider)
        for label, val in (("OpenAI-compatible (DeepSeek, OpenAI, OpenRouter…)", "openai"),
                           ("Claude (Anthropic)", "anthropic"),
                           ("Google Gemini", "gemini")):
            self._llm_provider.addItem(label, val)
        self._llm_provider.setCurrentIndex(
            max(0, self._llm_provider.findData(settings.get("llm_provider", "openai"))))
        v.addWidget(self._llm_provider)
        self._llm_url = self._line(settings.get("llm_base_url", ""))
        self._llm_key = self._line(settings.get("llm_api_key", ""), password=True)
        self._llm_fast = self._line(settings.get("llm_model_fast", ""))
        self._llm_deep = self._line(settings.get("llm_model_deep", ""))
        v.addWidget(self._cap("URL base (solo OpenAI-compatible; ej. https://api.deepseek.com)"))
        v.addWidget(self._llm_url)
        v.addWidget(self._cap("Clave de API"))
        v.addWidget(self._llm_key)
        v.addWidget(self._cap("Modelo rápido (en vivo)"))
        v.addWidget(self._llm_fast)
        v.addWidget(self._cap("Modelo a fondo (preguntas difíciles)"))
        v.addWidget(self._llm_deep)

        # ── Visión (diapositivas) ──
        v.addWidget(self._section("🖼  Visión (explicar diapositivas)"))
        v.addWidget(self._cap(
            "La API de DeepSeek NO acepta imágenes, así que las capturas usan un "
            "proveedor aparte. Google Gemini tiene nivel gratuito: crea una clave en "
            "aistudio.google.com y pégala aquí. Si te topas con el límite de peticiones, "
            "gemini-2.5-flash-lite admite más al día gratis."))
        self._vis_provider = QComboBox()
        self._fit_combo(self._vis_provider)
        for label, val in (("Google Gemini (gratuito)", "gemini"),
                           ("OpenAI-compatible (OpenAI, OpenRouter…)", "openai"),
                           ("Claude (Anthropic)", "anthropic")):
            self._vis_provider.addItem(label, val)
        self._vis_provider.setCurrentIndex(
            max(0, self._vis_provider.findData(settings.get("vision_provider", "gemini"))))
        v.addWidget(self._vis_provider)
        self._vis_key = self._line(settings.get("vision_api_key", ""), password=True)
        self._vis_model = self._line(settings.get("vision_model", ""))
        self._vis_url = self._line(settings.get("vision_base_url", ""))
        v.addWidget(self._cap("Clave de API de visión"))
        v.addWidget(self._vis_key)
        v.addWidget(self._cap("Modelo con visión (ej. gemini-2.5-flash)"))
        v.addWidget(self._vis_model)
        v.addWidget(self._cap("URL base (solo OpenAI-compatible)"))
        v.addWidget(self._vis_url)

        outer.addWidget(self._wrap_scroll(content), 1)

        # ── Botones (siempre visibles, fuera del área desplazable) ──
        btn = QWidget()
        row = QHBoxLayout(btn)
        row.setContentsMargins(16, 8, 16, 12)
        row.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        save = QPushButton("Guardar")
        save.setObjectName("save")
        save.clicked.connect(self._on_save)
        row.addWidget(save)
        outer.addWidget(btn)

    # ── helpers ──
    def _section(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("section")
        return lbl

    def _cap(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("cap")
        lbl.setWordWrap(True)
        return lbl

    def _line(self, text, password=False):
        e = QLineEdit(text or "")
        if password:
            e.setEchoMode(QLineEdit.Password)
        return e

    @staticmethod
    def _fit_combo(c):
        # Que el ítem más largo NO imponga el ancho mínimo del combo (desbordaría el panel);
        # el desplegable sí muestra el texto completo.
        c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(10)

    @staticmethod
    def _combo(devices, cur):
        c = QComboBox()
        SettingsDialog._fit_combo(c)
        c.addItem("Predeterminado de Windows", None)
        sel = 0
        for pos, (idx, name) in enumerate(devices, start=1):
            c.addItem(name, idx)
            if cur is not None and idx == cur:
                sel = pos
        c.setCurrentIndex(sel)
        return c

    def _sync_stt(self):
        cloud = self._stt_mode.currentData() == "cloud"
        for w_ in self._stt_local_rows:
            w_.setVisible(not cloud)
        for w_ in self._stt_cloud_rows:
            w_.setVisible(cloud)
        # Deepgram tiene un endpoint fijo: su fila de URL no aplica.
        if cloud and self._stt_provider.currentData() == "deepgram":
            self._stt_url_cap.setVisible(False)
            self._stt_url.setVisible(False)

    def _on_stt_provider_changed(self):
        # Al cambiar de proveedor, sustituir un modelo que claramente es del OTRO
        # proveedor (evita mandar "whisper-1" a Deepgram o "nova-3" a OpenAI).
        prov = self._stt_provider.currentData()
        cur = self._stt_model.text().strip().lower()
        if prov == "deepgram" and (not cur or cur.startswith(
                ("whisper", "gpt-", "gpt4", "distil"))):
            self._stt_model.setText("nova-3")
        elif prov == "openai" and cur.startswith("nova"):
            self._stt_model.setText("whisper-large-v3")

    def _apply_stt_preset(self):
        idx = self._stt_preset.currentData()
        if idx is None:
            return
        _label, provider, url, model = self._stt_presets[idx]
        if provider is None:      # "Personalizado": no tocar nada
            return
        self._stt_provider.setCurrentIndex(
            max(0, self._stt_provider.findData(provider)))   # dispara _sync_stt
        if url:
            self._stt_url.setText(url)
        if model:
            self._stt_model.setText(model)


    def _on_save(self):
        s = self._settings
        s.set("audio_device_index", self._out.currentData())
        s.set("mic_device_index", self._mic.currentData())
        s.set("stt_backend", self._stt_mode.currentData())
        s.set("stt_model", self._stt_local_model.currentData())
        s.set("stt_device", self._stt_device.currentData())
        s.set("stt_cloud_provider", self._stt_provider.currentData())
        s.set("stt_cloud_base_url", self._stt_url.text().strip())
        s.set("stt_cloud_api_key", self._stt_key.text().strip())
        # Sin modelo: cada proveedor aplica su predeterminado (whisper-1 / nova-3).
        s.set("stt_cloud_model", self._stt_model.text().strip())
        s.set("vad_min_silence_ms", int(self._vad_silence.value()))
        s.set("vad_max_utterance_s", int(self._vad_maxutt.value()))
        s.set("llm_provider", self._llm_provider.currentData())
        s.set("llm_base_url", self._llm_url.text().strip())
        s.set("llm_api_key", self._llm_key.text().strip())
        s.set("llm_model_fast", self._llm_fast.text().strip())
        s.set("llm_model_deep", self._llm_deep.text().strip())
        s.set("vision_provider", self._vis_provider.currentData())
        s.set("vision_api_key", self._vis_key.text().strip())
        s.set("vision_model", self._vis_model.text().strip() or "gemini-2.5-flash")
        s.set("vision_base_url", self._vis_url.text().strip())
        self.accept()


# ── FlowLayout: acomoda los chips en varias líneas ──────────────────────────────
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


# ── Panel dedicado: Contexto de la clase ────────────────────────────────────────
_FILE_ICONS = {".pdf": "fa5s.file-pdf", ".docx": "fa5s.file-word",
               ".txt": "fa5s.file-alt", ".md": "fa5s.file-alt"}


class CourseDialog(_DarkDialog):
    """Pantalla propia para el material del curso (separada de Configuración)."""

    def __init__(self, parent, settings, course, term_generator=None):
        super().__init__(parent)
        self._settings = settings
        self._course = course
        # Runner asíncrono fn(topic, existing, on_done, on_error) que pide términos al LLM
        # (lo provee el controlador). None = autogeneración no disponible.
        self._term_generator = term_generator
        self._closed = False   # una generación tardía no debe tocar un diálogo ya cerrado
        self._terms = [t.strip() for t in (settings.get("course_terms", "") or "").split(",")
                       if t.strip()]
        self.setMinimumWidth(430)
        self.resize(460, 600)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header("Contexto de la clase", "fa5s.book"))

        content = QWidget()
        v = QVBoxLayout(content)
        v.setContentsMargins(16, 6, 16, 14)
        v.setSpacing(8)

        v.addWidget(self._cap("Curso · agrupa las clases en una carpeta (y en Obsidian)"))
        self._course_input = QLineEdit(settings.get("course_folder", "") or "")
        self._course_input.setPlaceholderText("Ej. Redes de Computadoras")
        # Autocompletar con los cursos ya existentes (evita variantes por tildes/mayúsculas).
        courses = sorted({s["course"] for s in session_store.list_sessions() if s["course"]})
        if courses:
            comp = QCompleter(courses, self._course_input)
            comp.setCaseSensitivity(Qt.CaseInsensitive)
            self._course_input.setCompleter(comp)
        v.addWidget(self._course_input)

        v.addWidget(self._cap("Tema de la clase · mejora transcripción y respuestas"))
        self._topic = QLineEdit(settings.get("course_topic", "") or "")
        self._topic.setPlaceholderText("Ej. Subnetting y VLSM")
        v.addWidget(self._topic)

        thead = QHBoxLayout()
        thead.setContentsMargins(0, 0, 0, 0)
        thead.addWidget(self._cap("Términos técnicos · afinan la transcripción"), 1)
        self._clear_terms_btn = QPushButton("  Limpiar")
        self._clear_terms_btn.setIcon(icon("fa5s.trash-alt", "#9aa3b0"))
        self._clear_terms_btn.setIconSize(QSize(11, 11))
        self._clear_terms_btn.setCursor(Qt.PointingHandCursor)
        self._clear_terms_btn.setFocusPolicy(Qt.NoFocus)
        self._clear_terms_btn.setToolTip("Quitar todos los términos")
        self._clear_terms_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #9aa3b0; border: none;"
            " font-size: 11px; padding: 2px 6px; } QPushButton:hover { color: #ff8a80; }")
        self._clear_terms_btn.clicked.connect(self._clear_terms)
        thead.addWidget(self._clear_terms_btn)
        v.addLayout(thead)

        self._chips_box = QWidget()
        self._chips_box.setObjectName("chipsbox")
        self._chips_box.setStyleSheet(
            "QWidget#chipsbox { background: rgba(255,255,255,0.025);"
            " border: 1px solid #2a2e3a; border-radius: 8px; }")
        self._chips_box.setMinimumHeight(38)
        sp = self._chips_box.sizePolicy()
        sp.setHeightForWidth(True)
        self._chips_box.setSizePolicy(sp)
        self._chips_flow = FlowLayout(self._chips_box, spacing=6)
        self._chips_flow.setContentsMargins(8, 8, 8, 8)
        v.addWidget(self._chips_box)
        addrow = QHBoxLayout()
        self._term_input = QLineEdit()
        self._term_input.setPlaceholderText("escribe un término y pulsa Enter…")
        self._term_input.returnPressed.connect(self._add_term)
        addrow.addWidget(self._term_input, 1)
        addbtn = QPushButton()
        addbtn.setIcon(icon("fa5s.plus"))
        addbtn.setFixedWidth(40)
        addbtn.setFocusPolicy(Qt.NoFocus)
        addbtn.clicked.connect(self._add_term)
        addrow.addWidget(addbtn)
        v.addLayout(addrow)

        # Autogeneración con IA: a partir del tema de arriba, el LLM propone el vocabulario.
        self._gen_btn = QPushButton("  Generar términos con IA")
        self._gen_btn.setIcon(icon("fa5s.magic", "#ffffff"))
        self._gen_btn.setIconSize(QSize(14, 14))
        self._gen_btn.setCursor(Qt.PointingHandCursor)
        self._gen_btn.setFocusPolicy(Qt.NoFocus)
        self._gen_btn.setToolTip("Propone términos técnicos a partir del tema/curso de arriba")
        self._gen_btn.setStyleSheet(
            "QPushButton { background: #6C5CE7; color: white; border: none; border-radius: 8px;"
            " padding: 9px 12px; font-size: 12px; font-weight: 600; text-align: left; }"
            " QPushButton:hover { background: #7d6ef0; }"
            " QPushButton:disabled { background: #3a3550; color: #b6aee0; }")
        self._gen_btn.clicked.connect(self._on_generate)
        v.addWidget(self._gen_btn)
        self._gen_status = QLabel("")
        self._gen_status.setObjectName("cap")
        self._gen_status.setWordWrap(True)
        self._gen_status.setVisible(False)
        v.addWidget(self._gen_status)
        self._rebuild_chips()

        v.addWidget(self._cap("Material del curso (sílabo, diapositivas, tu exposición…)"))
        self._docs_box = QWidget()
        self._docs_v = QVBoxLayout(self._docs_box)
        self._docs_v.setContentsMargins(0, 0, 0, 0)
        self._docs_v.setSpacing(6)
        v.addWidget(self._docs_box)
        addfile = QPushButton("  Agregar archivo (PDF, Word, TXT)")
        addfile.setIcon(icon("fa5s.upload"))
        addfile.setFocusPolicy(Qt.NoFocus)
        addfile.clicked.connect(self._add_documents)
        v.addWidget(addfile)
        self._rebuild_docs()

        v.addWidget(self._cap("…o pega texto:"))
        self._paste = QTextEdit()
        self._paste.setFixedHeight(70)
        self._paste.setStyleSheet(_CHAT_STYLE)
        self._paste.setPlainText(course.pasted_text() if course else "")
        v.addWidget(self._paste)

        outer.addWidget(self._wrap_scroll(content), 1)

        btn = QWidget()
        row = QHBoxLayout(btn)
        row.setContentsMargins(16, 8, 16, 12)
        row.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self._save_btn = QPushButton("Guardar")
        self._save_btn.setObjectName("save")
        self._save_btn.clicked.connect(self._on_save)
        row.addWidget(self._save_btn)
        outer.addWidget(btn)

    def _cap(self, t):
        lbl = QLabel(t)
        lbl.setObjectName("cap")
        lbl.setWordWrap(True)
        return lbl

    # ── Términos ──
    def _rebuild_chips(self):
        while self._chips_flow.count():
            it = self._chips_flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for t in self._terms:
            chip = _Chip(t)
            chip.removed.connect(self._remove_term)
            self._chips_flow.addWidget(chip)
        self._chips_box.updateGeometry()
        self._clear_terms_btn.setVisible(bool(self._terms))

    def _add_term(self):
        have = {x.lower() for x in self._terms}   # dedupe insensible a mayúsculas (igual que la IA)
        for t in self._term_input.text().split(","):
            t = t.strip()
            if t and t.lower() not in have:
                self._terms.append(t)
                have.add(t.lower())
        self._term_input.clear()
        self._rebuild_chips()

    def _remove_term(self, t):
        if t in self._terms:
            self._terms.remove(t)
            self._rebuild_chips()

    def _clear_terms(self):
        if not self._terms:
            return
        self._terms = []
        self._rebuild_chips()
        self._show_gen_status("Términos vaciados. Se guardará al pulsar Guardar.")

    # ── Autogeneración de términos con IA ──
    def _on_generate(self):
        topic = self._topic.text().strip()
        if not topic:
            self._show_gen_status("Escribe primero el tema o curso arriba.")
            return
        if self._term_generator is None:
            self._show_gen_status("Autogeneración no disponible (configura tu LLM en ⚙).")
            return
        self._set_generating(True)
        self._show_gen_status("Generando términos con IA…")
        self._term_generator(topic, list(self._terms),
                             self._on_terms_generated, self._on_terms_error)

    def _on_terms_generated(self, terms):
        if self._closed:
            return   # el diálogo se cerró mientras generaba: no tocar nada
        self._set_generating(False)
        have = {t.lower() for t in self._terms}
        added = 0
        for t in terms:
            t = (t or "").strip()
            if t and t.lower() not in have:
                self._terms.append(t)
                have.add(t.lower())
                added += 1
        self._rebuild_chips()
        self._show_gen_status(
            f"Añadidos {added} términos. Quita con la ✕ los que no encajen."
            if added else "No se añadieron términos nuevos.")

    def _on_terms_error(self, msg):
        if self._closed:
            return
        self._set_generating(False)
        self._show_gen_status(f"No se pudieron generar: {msg}")

    def _set_generating(self, on):
        self._gen_btn.setEnabled(not on)
        # No permitir Guardar a medias (perdería los términos en vuelo); Cancelar sigue
        # activo para poder escapar si el LLM tarda. Al cerrar, el guard _closed protege.
        self._save_btn.setEnabled(not on)
        if on:
            self._gen_btn.setText("  Generando…")
            self._gen_btn.setIcon(spin("fa5s.spinner", self._gen_btn, "#ffffff"))
        else:
            self._gen_btn.setText("  Generar términos con IA")
            self._gen_btn.setIcon(icon("fa5s.magic", "#ffffff"))

    def done(self, result):
        # accept() y reject() pasan por aquí: marcar cerrado para que una generación
        # tardía (callback del worker) no opere sobre un diálogo ya cerrado.
        self._closed = True
        super().done(result)

    def _show_gen_status(self, text):
        self._gen_status.setText(text)
        self._gen_status.setVisible(True)

    # ── Documentos ──
    def _doc_card(self, name):
        card = QFrame()
        card.setStyleSheet("QFrame { background: #11141c; border: 1px solid #2a2e3a;"
                           " border-radius: 9px; }")
        h = QHBoxLayout(card)
        h.setContentsMargins(10, 7, 8, 7)
        h.setSpacing(10)
        ext = os.path.splitext(name)[1].lower()
        ic = QLabel()
        ic.setPixmap(icon(_FILE_ICONS.get(ext, "fa5s.file-alt"), "#7fb0ff").pixmap(18, 18))
        h.addWidget(ic)
        lbl = _ElideLabel(name)
        lbl.setStyleSheet("color: #e6e6e6; background: transparent; font-size: 13px;")
        h.addWidget(lbl, 1)
        rm = QPushButton()
        rm.setIcon(icon("fa5s.trash", "#9aa3b0"))
        rm.setIconSize(QSize(13, 13))
        rm.setFixedSize(24, 24)
        rm.setFocusPolicy(Qt.NoFocus)
        rm.setStyleSheet("QPushButton { border: none; background: transparent; }"
                         " QPushButton:hover { background: #3a3f4d; border-radius: 6px; }")
        rm.clicked.connect(lambda: self._remove_doc(name))
        h.addWidget(rm)
        return card

    def _rebuild_docs(self):
        while self._docs_v.count():
            it = self._docs_v.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        names = self._course.doc_names() if self._course else []
        if not names:
            empty = self._cap("Ningún documento aún.")
            self._docs_v.addWidget(empty)
        else:
            for n in names:
                self._docs_v.addWidget(self._doc_card(n))

    def _remove_doc(self, name):
        if self._course is not None:
            self._course.remove_document(name)
            self._rebuild_docs()

    def _add_documents(self):
        if self._course is None:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Elegir documentos del curso", "",
            "Documentos (*.pdf *.docx *.txt *.md);;Todos (*.*)")
        for p in paths:
            try:
                self._course.add_document(p)
            except Exception:  # noqa: BLE001
                pass
        self._rebuild_docs()

    def _on_save(self):
        self._settings.set("course_folder", self._course_input.text().strip())
        self._settings.set("course_topic", self._topic.text().strip())
        self._settings.set("course_terms", ", ".join(self._terms))
        if self._course is not None:
            self._course.set_pasted_text(self._paste.toPlainText())
        self.accept()


# ── Icono flotante (estado plegado) ─────────────────────────────────────────────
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


class SessionsDialog(_DarkDialog):
    """Explorador de sesiones guardadas: listar, previsualizar, exportar a .md y borrar.
    Es autónomo: lee los archivos de sessions/ directamente (no necesita el controlador)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumSize(560, 440)
        self._sessions = []
        self._current = None          # ruta de la sesión seleccionada
        self._confirm_delete = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header("Sesiones guardadas", "fa5s.folder-open"))

        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(14, 6, 14, 12)
        bl.setSpacing(10)

        self._list = QListWidget()
        self._list.setFixedWidth(210)
        self._list.setStyleSheet(
            "QListWidget { background: #11141c; color: #e6e6e6; border: 1px solid #2a2e3a;"
            " border-radius: 8px; padding: 4px; font-size: 12px; outline: none; }"
            " QListWidget::item { padding: 6px 8px; border-radius: 6px; }"
            " QListWidget::item:selected { background: #2980B9; }" + _SCROLLBAR)
        self._list.currentItemChanged.connect(self._on_select)
        bl.addWidget(self._list)

        right = QVBoxLayout()
        right.setSpacing(8)
        self._preview = QTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setStyleSheet(
            "QTextEdit { background: #11141c; color: #e6e6e6; border: 1px solid #2a2e3a;"
            " border-radius: 8px; padding: 8px; font-size: 12px; }" + _SCROLLBAR)
        _enable_kinetic_scroll(self._preview)
        right.addWidget(self._preview, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._export_btn = QPushButton("  Exportar .md")
        self._export_btn.setIcon(icon("fa5s.file-export", "#e6e6e6"))
        self._export_btn.setFocusPolicy(Qt.NoFocus)
        self._export_btn.clicked.connect(self._on_export)
        actions.addWidget(self._export_btn)
        self._delete_btn = QPushButton("  Borrar")
        self._delete_btn.setIcon(icon("fa5s.trash", "#ff8a80"))
        self._delete_btn.setFocusPolicy(Qt.NoFocus)
        self._delete_btn.clicked.connect(self._on_delete)
        actions.addWidget(self._delete_btn)
        actions.addStretch(1)
        right.addLayout(actions)
        bl.addLayout(right, 1)

        root.addWidget(body, 1)
        self.resize(600, 470)
        self._reload()

    def _reload(self):
        self._list.clear()
        self._sessions = session_store.list_sessions()
        # Agrupar por curso conservando el orden por recencia (las sesiones ya vienen de
        # más nueva a más vieja, así que la primera aparición de un curso lo ancla arriba).
        groups = {}
        for s in self._sessions:
            groups.setdefault(s["course"] or "", []).append(s)
        first_real = None
        for course, sessions in groups.items():
            header = QListWidgetItem(f"📁 {course}" if course else "📁 Sin curso")
            header.setFlags(Qt.NoItemFlags)   # cabecera: no seleccionable
            header.setForeground(QColor("#7fb0ff"))
            self._list.addItem(header)
            for s in sessions:
                started = (s["started"] or s["name"]).replace("T", " ")
                topic = f" · {s['topic']}" if s["topic"] else ""
                kb = max(1, s["size"] // 1024)
                item = QListWidgetItem(f"    {started}{topic}  ({kb} KB)")
                item.setData(Qt.UserRole, s["path"])
                self._list.addItem(item)
                if first_real is None:
                    first_real = item
        if first_real is not None:
            self._list.setCurrentItem(first_real)
        else:
            self._current = None
            self._preview.setPlainText(
                "No hay sesiones guardadas todavía.\n\n"
                "Activa «Escuchar» en una clase para empezar a guardar la transcripción.")

    def _on_select(self, cur, _prev=None):
        self._reset_delete()
        if cur is None:
            return
        path = cur.data(Qt.UserRole)
        if not path:      # cabecera de curso: ignorar
            return
        self._current = path
        self._preview.setPlainText(self._render(self._current))

    @staticmethod
    def _render(path):
        data = session_store.read_session(path)
        meta = data["meta"]
        out = []
        if meta.get("topic"):
            out.append(f"Tema: {meta['topic']}")
        out.append(f"Inicio: {meta.get('started', '')}\n")
        for e in data["events"]:
            typ = e.get("type")
            if typ == "transcript":
                sp = e.get("speaker") or ""
                out.append(f"{sp}: {e['text']}" if sp else e["text"])
            elif typ == "qa":
                out.append(f"\n❓ {e.get('q', '')}\n💬 {e.get('a', '')}\n")
            elif typ == "summary":
                out.append(f"\n──── RESUMEN ────\n{e.get('text', '')}\n"
                           "─────────────────\n")
        return "\n".join(out).strip() or "(sesión vacía)"

    def _on_export(self):
        if not self._current:
            return
        base = os.path.splitext(os.path.basename(self._current))[0]
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar sesión a Markdown", base + ".md", "Markdown (*.md)")
        if not path:
            return
        try:
            session_store.export_markdown(self._current, path)
        except Exception as e:  # noqa: BLE001
            self._preview.append(f"\n[Error al exportar: {e}]")

    def _on_delete(self):
        if not self._current:
            return
        # Borrar es irreversible → confirmación en dos pasos con el mismo botón.
        if not self._confirm_delete:
            self._confirm_delete = True
            self._delete_btn.setText("  ¿Confirmar?")
            return
        session_store.delete_session(self._current)
        self._reset_delete()
        self._reload()

    def _reset_delete(self):
        self._confirm_delete = False
        self._delete_btn.setText("  Borrar")


# ── Ventana amplia del resumen (repaso detallado, .md / PDF) ────────────────────
class SummaryDialog(_DarkDialog):
    """El repaso completo NO cabe en el chat: aquí se lee cómodo (texto seleccionable,
    scroll nativo) y se descarga en .md (prioritario) o PDF fiel al render."""

    def __init__(self, parent, md_text, topic="", started="", course=""):
        super().__init__(parent)
        self._md = (md_text or "").strip()
        self._topic = (topic or "").strip()
        self._course = (course or "").strip()
        self.resize(700, 580)
        self.setMinimumSize(520, 400)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header("Resumen de la clase", "fa5s.file-alt"))
        crumb = " / ".join(x for x in (self._course, self._topic) if x)
        subtitle = " · ".join(x for x in (crumb, started) if x)
        if subtitle:
            sub_row = QWidget()
            sl = QHBoxLayout(sub_row)
            sl.setContentsMargins(16, 0, 16, 8)
            sub = QLabel(subtitle)
            sub.setObjectName("cap")
            sl.addWidget(sub)
            outer.addWidget(sub_row)

        self._browser = QTextBrowser()
        self._browser.setOpenExternalLinks(False)
        self._browser.setHtml(_md_to_html(self._md))
        self._browser.setStyleSheet(
            "QTextBrowser { background: transparent; color: #e6e6e6; border: none;"
            " font-size: 13px; padding: 2px 16px; }" + _SCROLLBAR)
        _enable_kinetic_scroll(self._browser)
        outer.addWidget(self._browser, 1)

        btn = QWidget()
        row = QHBoxLayout(btn)
        row.setContentsMargins(16, 8, 16, 12)
        row.setSpacing(8)
        self._status = QLabel("")
        self._status.setObjectName("cap")
        row.addWidget(self._status, 1)
        for label, icon_name, slot in (
                ("  Copiar", "fa5s.copy", self._copy_all),
                ("  Guardar PDF", "fa5s.file-pdf", self._save_pdf)):
            b = QPushButton(label)
            b.setIcon(icon(icon_name))
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            row.addWidget(b)
        save_md = QPushButton("  Guardar .md")
        save_md.setObjectName("save")
        save_md.setIcon(icon("fa5s.download", "#ffffff"))
        save_md.setFocusPolicy(Qt.NoFocus)
        save_md.clicked.connect(self._save_md)
        row.addWidget(save_md)
        outer.addWidget(btn)

    # ── Acciones ──
    def _flash(self, text):
        self._status.setText(text)
        QTimer.singleShot(4000, lambda: self._status.setText(""))

    def _default_name(self, ext):
        # Nombre único e identificable: resumen_<curso>_<tema>_<fecha>_<hora>. La hora
        # evita la colisión de dos clases el mismo día. Se propone en Documentos:
        # el cwd de una app instalada (Program Files / carpeta del launcher) no
        # es un lugar donde el usuario deba guardar archivos.
        parts = ["resumen"]
        if self._course:
            parts.append(session_store.slugify(self._course))
        if self._topic:
            parts.append(session_store.slugify(self._topic))
        parts.append(datetime.now().strftime("%Y-%m-%d_%H%M"))
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        base = docs if os.path.isdir(docs) else os.path.expanduser("~")
        return os.path.join(base, "_".join(parts) + ext)

    def _copy_all(self):
        QApplication.clipboard().setText(self._md)
        self._flash("Copiado al portapapeles.")

    def _save_md(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar resumen", self._default_name(".md"),
            "Markdown (*.md);;Texto (*.txt)")
        if not path:
            return
        try:
            front = session_store.obsidian_frontmatter(
                self._course, self._topic, datetime.now().strftime("%Y-%m-%d"))
            with open(path, "w", encoding="utf-8") as f:
                f.write(front + self._md + "\n")
            self._flash(f"Guardado: {os.path.basename(path)}")
        except Exception as e:  # noqa: BLE001
            self._flash(f"No se pudo guardar: {e}")

    def _save_pdf(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar PDF", self._default_name(".pdf"), "PDF (*.pdf)")
        if not path:
            return
        try:
            from PyQt5.QtPrintSupport import QPrinter
        except ImportError:
            self._flash("Este PyQt5 no trae QtPrintSupport (necesario para PDF).")
            return
        try:
            from PyQt5.QtGui import QFont, QTextDocument
            # PDF CLARO y universal (paleta "print"): documento de estudio para abrir en
            # cualquier sitio o archivar (Obsidian), no una foto del tema oscuro de la app.
            # ScreenResolution mantiene los tamaños px del render; doc.print_ pagina solo.
            printer = QPrinter(QPrinter.ScreenResolution)
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(path)
            printer.setPageMargins(14, 14, 14, 14, QPrinter.Millimeter)
            doc = QTextDocument()
            doc.setDefaultFont(QFont("Segoe UI", 10))
            doc.setHtml(_md_to_html(self._md, palette="print"))
            doc.print_(printer)
            # print_ no reporta fallos (p. ej. PDF abierto en un visor): verificar en disco.
            if os.path.exists(path) and os.path.getsize(path) > 0:
                self._flash(f"PDF guardado: {os.path.basename(path)}")
            else:
                self._flash("No se pudo escribir el PDF (¿abierto en otro programa?).")
        except Exception as e:  # noqa: BLE001
            self._flash(f"No se pudo crear el PDF: {e}")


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
