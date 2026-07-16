"""
main.py — Asistente de clase

Tutor privado de escritorio que escucha tu clase virtual en Chrome y te ayuda en vivo.
Ventana flotante en la bandeja del sistema; Ctrl+Shift+A muestra/oculta.

Uso:
    python main.py

Dependencias (Fase 0):
    pip install PyQt5 pywin32 pynput
"""

import logging
import os
import sys

_log = logging.getLogger(__name__)


# ── CRÍTICO (Windows): cargar las librerías nativas ANTES que PyQt5 ──────────────
# Si Qt5 se importa primero, altera el orden de búsqueda de DLLs y la carga de
# torch / ctranslate2 / onnxruntime falla con WinError 1114 ("fallo de inicialización
# de DLL"). Importándolas aquí, sus DLLs se inicializan en un entorno limpio y luego
# Qt convive sin problemas. Es solo el import del módulo (~unos segundos la 1ª vez);
# los modelos pesados se siguen cargando perezosamente en el worker de transcripción.
_NATIVE_LIBS = ("numpy", "scipy.signal", "soundfile", "pyaudiowpatch",
                "torch", "ctranslate2", "onnxruntime", "faster_whisper", "silero_vad")


def _preload_native_libs():
    missing = []
    for mod in _NATIVE_LIBS:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)            # no instalado (típico: Python equivocado)
        except Exception as e:  # noqa: BLE001  (fallo de DLL u otro)
            print(f"[Aviso] No se pudo precargar {mod}: {e}")
    if missing:
        print("[ADVERTENCIA] Faltan librerías nativas:", ", ".join(missing))
        print("              Parece que NO estás usando el entorno correcto del proyecto.")
        print("              Lanza la app con run.bat (o run.ps1), o ejecuta directamente:")
        print(r'                "C:\Users\maico\.venvs\class-assistant\Scripts\python.exe" main.py')
        print("              Python actual:", sys.executable)


_preload_native_libs()

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QSystemTrayIcon

from controller import AppController
from overlay_window import AssistantOverlay
from settings import Settings

# Una sola instancia (igual que macro-quick-access)
_SINGLETON_NAME = "ClassAssistant_singleton_v1"


def _activate_existing_instance() -> bool:
    """Si ya hay una instancia, le pide mostrarse y devuelve True."""
    sock = QLocalSocket()
    sock.connectToServer(_SINGLETON_NAME)
    if sock.waitForConnected(200):
        try:
            sock.write(b"show")
            sock.waitForBytesWritten(200)
            sock.disconnectFromServer()
        except Exception:
            pass
        return True
    return False


def _setup_logging():
    if getattr(sys, "frozen", False):
        log_dir = os.path.dirname(sys.executable)
    else:
        log_dir = os.path.dirname(os.path.abspath(__file__))
    log_path = os.path.join(log_dir, "class_assistant.log")
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8", mode="a"),
            logging.StreamHandler(),
        ],
    )


# pynput es opcional: sin él, el hotkey global simplemente no funciona.
try:
    from pynput import keyboard as pynput_keyboard
    PYNPUT_AVAILABLE = True
except ImportError:
    PYNPUT_AVAILABLE = False
    print("[Aviso] pynput no instalado. El hotkey global Ctrl+Shift+A no estará disponible.")
    print("        Instalar con: pip install pynput")


def _make_tray_icon() -> QIcon:
    """Ícono de bandeja 32×32 con una 'A' (Asistente), generado en memoria."""
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#2980B9"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(2, 2, 28, 28, 7, 7)
    painter.setPen(QColor("white"))
    font = painter.font()
    font.setPointSize(14)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "A")
    painter.end()
    return QIcon(pixmap)


class GlobalHotkeyListener(QObject):
    """Escucha Ctrl+Shift+A en el hilo de pynput y lo despacha al hilo de Qt vía señal."""

    _toggle_signal = pyqtSignal()

    def __init__(self, callback):
        super().__init__()
        self._pressed = set()
        self._toggle_signal.connect(callback)
        self._listener = pynput_keyboard.Listener(
            on_press=self._on_press, on_release=self._on_release)

    def start(self):
        self._listener.start()

    def stop(self):
        try:
            self._listener.stop()
        except Exception:
            pass

    def _on_press(self, key):
        self._pressed.add(key)
        if self._is_combo_active():
            self._toggle_signal.emit()

    def _on_release(self, key):
        self._pressed.discard(key)

    def _is_combo_active(self) -> bool:
        has_ctrl = any(k in self._pressed for k in
                       (pynput_keyboard.Key.ctrl_l, pynput_keyboard.Key.ctrl_r))
        has_shift = any(k in self._pressed for k in
                        (pynput_keyboard.Key.shift, pynput_keyboard.Key.shift_r))
        has_a = pynput_keyboard.KeyCode.from_char("a") in self._pressed
        return has_ctrl and has_shift and has_a


class TrayApp:
    def __init__(self, app: QApplication):
        self._app = app
        self._settings = Settings()
        self._overlay = AssistantOverlay(self._settings)
        self._controller = AppController(self._overlay, self._settings)

        self._tray = QSystemTrayIcon(_make_tray_icon(), app)
        self._tray.setToolTip("Asistente de clase")
        self._build_tray_menu()
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

        self._overlay.show()

        self._hotkey_listener = None
        if PYNPUT_AVAILABLE:
            self._hotkey_listener = GlobalHotkeyListener(self._toggle_overlay)
            self._hotkey_listener.start()

    def _build_tray_menu(self):
        menu = QMenu()
        menu.setStyleSheet("""
            QMenu { background: #1e1e2a; color: white; border: 1px solid #444;
                    border-radius: 6px; padding: 4px; font-size: 12px; }
            QMenu::item { padding: 8px 20px; border-radius: 4px; }
            QMenu::item:selected { background: #2980B9; }
            QMenu::separator { height: 1px; background: #444; margin: 4px 8px; }
        """)
        show_action = QAction("👁  Mostrar / Ocultar  (Ctrl+Shift+A)", self._app)
        show_action.triggered.connect(self._toggle_overlay)
        menu.addAction(show_action)
        menu.addSeparator()
        quit_action = QAction("✖  Salir", self._app)
        quit_action.triggered.connect(self._quit)
        menu.addAction(quit_action)
        self._tray.setContextMenu(menu)

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._toggle_overlay()

    def _toggle_overlay(self):
        if self._overlay.isVisible():
            self._overlay.hide()
        else:
            self._overlay.show()
            self._overlay.activateWindow()

    def show_overlay(self):
        """Traer el overlay al frente (lo pide una segunda instancia)."""
        self._overlay.show()
        self._overlay.activateWindow()
        self._overlay.raise_()

    def _quit(self):
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
        self._controller.shutdown()
        self._tray.hide()
        self._app.quit()


def main():
    _setup_logging()
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    if _activate_existing_instance():
        print("[Info] El Asistente de clase ya está en ejecución. Mostrando la instancia existente.")
        return

    app = QApplication(sys.argv)
    app.setApplicationName("Asistente de clase")
    app.setQuitOnLastWindowClosed(False)   # ocultar el overlay NO cierra la app

    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("[Aviso] No hay bandeja del sistema disponible. La app se ejecutará sin ícono.")

    tray_app = TrayApp(app)

    QLocalServer.removeServer(_SINGLETON_NAME)   # limpiar socket viejo tras cierre brusco
    server = QLocalServer()
    if server.listen(_SINGLETON_NAME):
        def _on_new_connection():
            conn = server.nextPendingConnection()
            if conn is not None:
                conn.readyRead.connect(conn.readAll)
            tray_app.show_overlay()
        server.newConnection.connect(_on_new_connection)
        tray_app._singleton_server = server          # evitar recolección de basura
    else:
        _log.warning("No se pudo iniciar el servidor de instancia única: %s",
                     server.errorString())

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
