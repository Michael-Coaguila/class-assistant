"""
main.py — Asistente de clase

Tutor privado de escritorio que escucha tu clase virtual en Chrome y te ayuda en vivo.
Ventana flotante en la bandeja del sistema; Ctrl+Shift+A muestra/oculta.

Uso:
    python -m class_assistant

Dependencias (Fase 0):
    pip install PyQt5 pywin32 pynput
"""

import logging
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
        print(r'                <python-del-venv> -m class_assistant')
        print("              Python actual:", sys.executable)


_preload_native_libs()

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QSystemTrayIcon

from class_assistant.controller import AppController
from class_assistant.settings import Settings, _log_path, migrate_legacy_data
from class_assistant.ui.overlay import AssistantOverlay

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
    log_path = _log_path()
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


class UpdateNotifier(QObject):
    """Consulta GitHub Releases en un hilo y avisa por señal (hilo de Qt).

    Actualización de app (runtime igual): se descarga y deja lista aquí mismo;
    se activa en el siguiente arranque. Cambio de runtime: solo se notifica,
    la descarga del instalador ocurre cuando el usuario lo pide (es ~1 GB).
    """

    update_ready = pyqtSignal(str)     # versión ya staged para el próximo arranque
    runtime_update = pyqtSignal(dict)  # info de una release que requiere instalador
    installer_ready = pyqtSignal(str)  # ruta del instalador completo ya verificado

    def __init__(self, settings):
        super().__init__()
        self._settings = settings

    def start(self):
        self._spawn(self._run)

    def download_installer(self, info):
        self._spawn(lambda: self._download(info))

    def _spawn(self, fn):
        import threading

        def _safe():
            try:
                fn()
            except Exception:  # noqa: BLE001  — el updater jamás tumba la app
                _log.exception("updater: fallo inesperado")
        threading.Thread(target=_safe, name="updater", daemon=True).start()

    def _run(self):
        from class_assistant import updater
        info = updater.check_for_update(self._settings)
        if not info:
            return
        if info["runtime_changed"]:
            self.runtime_update.emit(info)
        elif updater.stage_app_update(info):
            self.update_ready.emit(info["version"])

    def _download(self, info):
        from class_assistant import updater
        path = updater.download_installer(info)
        if path:
            self.installer_ready.emit(path)


class TrayApp:
    def __init__(self, app: QApplication):
        self._app = app
        self._settings = Settings()
        # Retención del historial: purga las clases más viejas que el límite que el
        # USUARIO configuró (barato: un glob sobre %APPDATA%; jamás tumba el arranque).
        # Solo si los ajustes son los suyos: con un respaldo viejo o los valores por
        # defecto no se borra nada (así se perdieron 30 clases el 2026-10-13).
        try:
            from class_assistant import session_store
            session_store.purge_per_settings(self._settings)
        except Exception:  # noqa: BLE001
            _log.exception("No se pudo purgar el historial de sesiones")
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

        # Chequeo de actualizaciones, 10 s después de arrancar (no compite con
        # la carga de la app; en modo desarrollo el updater se desactiva solo).
        self._updater = UpdateNotifier(self._settings)
        self._updater.update_ready.connect(self._on_update_ready)
        self._updater.runtime_update.connect(self._on_runtime_update)
        self._updater.installer_ready.connect(self._on_installer_ready)
        self._pending_runtime_update = None
        QTimer.singleShot(10_000, self._updater.start)

        # Aviso de privacidad (una sola vez): el LLM por defecto es un servicio en
        # la nube; el usuario debe saber qué sale de su equipo antes de la 1ª clase.
        if not self._settings.get("privacy_notice_ack"):
            QTimer.singleShot(600, self._show_privacy_notice)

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

    def _show_privacy_notice(self):
        from PyQt5.QtWidgets import QMessageBox
        box = QMessageBox(self._overlay)
        box.setWindowTitle("Asistente de clase — Privacidad")
        box.setIcon(QMessageBox.Information)
        box.setText("Un apunte sobre tu privacidad")
        box.setInformativeText(
            "Para responder, el asistente envía la transcripción de la clase, tus "
            "preguntas y el material del curso al proveedor de IA configurado "
            "(por defecto DeepSeek, un servicio en la nube).\n\n"
            "La transcripción de voz a texto se hace en tu PC por defecto; si eliges "
            "el modo nube, el audio también se envía al proveedor.\n\n"
            "Las sesiones y resúmenes se guardan solo en tu equipo. Puedes cambiar el "
            "proveedor o el modo de transcripción en Configuración.")
        box.exec_()
        self._settings.set("privacy_notice_ack", True)

    # ── Actualizaciones ─────────────────────────────────────────────────────────
    def _on_update_ready(self, version: str):
        self._tray.showMessage(
            "Asistente de clase",
            f"Actualización v{version} lista: se aplicará la próxima vez que abras la app.",
            QSystemTrayIcon.Information, 10_000)

    def _on_runtime_update(self, info: dict):
        """La release nueva cambió dependencias: hace falta el instalador completo."""
        self._pending_runtime_update = info
        act = QAction(f"⬇  Instalar actualización v{info['version']}…", self._app)
        act.triggered.connect(self._install_runtime_update)
        menu = self._tray.contextMenu()
        menu.insertAction(menu.actions()[0], act)
        self._tray.showMessage(
            "Asistente de clase",
            f"Hay una versión nueva (v{info['version']}) que requiere reinstalar. "
            "Instálala desde el menú de la bandeja.",
            QSystemTrayIcon.Information, 10_000)

    def _install_runtime_update(self):
        """Descarga el instalador (verificado por sha256); al terminar, la señal
        installer_ready cierra la app y lo lanza."""
        info = self._pending_runtime_update
        if not info:
            return
        self._tray.showMessage("Asistente de clase",
                               "Descargando la actualización… se instalará al cerrar.",
                               QSystemTrayIcon.Information, 8_000)
        self._updater.download_installer(info)

    def _on_installer_ready(self, path: str):
        def _launch():
            import subprocess
            # Instalador ya verificado por sha256 (y firma del manifest si está activa).
            subprocess.Popen([path, "/SILENT", "/CURRENTUSER", "/NORESTART"],  # noqa: S603
                             creationflags=subprocess.DETACHED_PROCESS)
        self._app.aboutToQuit.connect(_launch)
        self._quit()

    def _quit(self):
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
        self._controller.shutdown()
        self._tray.hide()
        self._app.quit()


def main():
    _setup_logging()
    migrate_legacy_data()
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
