"""
Prueba de concepto (Fase A del plan) — Class Assistant sobre una vista web (pywebview).

OBJETIVO: validar EN WINDOWS las tres premisas del plan ANTES de migrar la app real.
Es una compuerta go / no-go: si algo aquí falla, lo sabemos barato.

  1. SWIPE: el teclado táctil de Windows entrega texto por deslizamiento al campo web
     (lo que Qt 5 / IMM32 no permite, y que este POC prueba vía WebView2 / TSF).
  2. VENTANA: una ventana sin marco, translúcida y siempre-al-frente se ve y se arrastra bien.
  3. PRIVACIDAD AL PRESENTAR: SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) oculta la
     ventana en la transmisión al compartir pantalla, SIN ocultarla localmente.

Esto NO toca la app real: todo vive bajo spikes/ y no importa nada de class_assistant/.

REQUISITOS (Windows 10 2004+ / Windows 11, con el runtime de WebView2 ya presente):
    pip install "pywebview[edgechromium]" pywin32
EJECUTAR:
    python spikes/webview_poc/app.py
"""
from __future__ import annotations

import os
import sys

import webview  # pip install "pywebview[edgechromium]"

WINDOW_TITLE = "Class Assistant · POC"

# Afinidad de visualización — argumento de SetWindowDisplayAffinity (user32).
WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001            # respaldo en Windows < 2004: la ventana sale en NEGRO
WDA_EXCLUDEFROMCAPTURE = 0x00000011  # Windows 10 2004+ (build 19041): NO sale, y sigue visible local

_WIN = sys.platform == "win32"

if _WIN:
    import ctypes
    from ctypes import wintypes

    import win32api
    import win32con
    import win32gui


def _html_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "index.html")


def _find_hwnd(window) -> int:
    """HWND de nivel superior de la ventana pywebview (dos estrategias por robustez)."""
    if not _WIN:
        return 0
    # 1) El backend EdgeChromium (WinForms) expone el Handle directamente.
    try:
        native = getattr(window, "native", None)
        if native is not None and hasattr(native, "Handle"):
            return int(native.Handle)
    except Exception:
        pass
    # 2) Respaldo: buscar por título exacto.
    try:
        return int(win32gui.FindWindow(None, WINDOW_TITLE))
    except Exception:
        return 0


def _set_display_affinity(hwnd: int, affinity: int) -> tuple[bool, str]:
    """Aplica SetWindowDisplayAffinity. Devuelve (ok, mensaje)."""
    if not _WIN or not hwnd:
        return False, "sin HWND o no-Windows"
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    ok = bool(user32.SetWindowDisplayAffinity(hwnd, affinity))
    if ok:
        return True, "ok"
    return False, f"WinError {ctypes.get_last_error()} (¿Windows anterior a 2004?)"


class Api:
    """Puente JS -> Python. Cada método público es llamable desde el frontend como
    `pywebview.api.<metodo>(...)` y su valor de retorno llega como promesa a JS."""

    def __init__(self) -> None:
        self._window = None
        self._hwnd = 0
        self._hidden = False

    def _bind(self, window) -> None:
        """Se ejecuta una vez arrancado el bucle de la GUI, cuando el HWND ya existe."""
        self._window = window
        self._hwnd = _find_hwnd(window)

    # --- Premisa 2: arrastre de la ventana sin marco -------------------------------
    def begin_drag(self) -> None:
        """Inicia el arrastre NATIVO de la ventana. WebView2 no soporta la propiedad CSS
        -webkit-app-region, así que usamos el truco Win32 estándar: soltar el ratón y
        enviar WM_NCLBUTTONDOWN con HTCAPTION para que Windows mueva la ventana."""
        if not _WIN or not self._hwnd:
            return
        try:
            win32api.ReleaseCapture()
            win32gui.SendMessage(self._hwnd, win32con.WM_NCLBUTTONDOWN, win32con.HTCAPTION, 0)
        except Exception:
            pass

    # --- Premisa 3: exclusión de captura (privacidad al presentar) ------------------
    def set_capture_hidden(self, hidden: bool) -> dict:
        affinity = WDA_EXCLUDEFROMCAPTURE if hidden else WDA_NONE
        ok, msg = _set_display_affinity(self._hwnd, affinity)
        if ok:
            self._hidden = bool(hidden)
        return {"ok": ok, "hidden": self._hidden, "msg": msg, "hwnd": self._hwnd}

    # --- Premisa 1: confirmar que el texto (incl. swipe) llega al backend -----------
    def echo(self, text: str) -> dict:
        return {"received": text, "len": len(text)}

    def close(self) -> None:
        if self._window is not None:
            self._window.destroy()


def main() -> None:
    api = Api()
    window = webview.create_window(
        WINDOW_TITLE,
        _html_path(),
        js_api=api,
        width=380,
        height=600,
        frameless=True,       # sin marco: pintamos nuestra propia barra
        easy_drag=False,      # arrastre manual vía begin_drag() (más control)
        on_top=True,          # siempre al frente
        transparent=True,     # fondo translúcido (esquinas redondeadas por CSS)
        background_color="#111318",
    )
    # El HWND solo existe una vez arrancada la GUI: enlazamos ahí.
    webview.start(lambda: api._bind(window), window, debug=True)


if __name__ == "__main__":
    main()
