"""conftest.py (raíz) — preload de libs nativas ANTES de que pytest-qt importe PyQt5.

Mismo problema que resuelve main.py (WinError 1114): en Windows, si Qt entra
primero al proceso, torch/ctranslate2/onnxruntime no pueden inicializar sus
DLLs. El plugin de pytest-qt importa PyQt5 en cuanto pytest arranca, así que se
desactiva su autocarga en pyproject.toml (-p no:pytest-qt) y se carga AQUÍ,
después de importar las librerías nativas. No cambiar este orden.
"""

for _mod in ("torch", "ctranslate2", "onnxruntime"):
    try:
        __import__(_mod)
    except Exception:  # noqa: BLE001, S110 — sin la lib, los tests que la usen fallan solos
        pass

pytest_plugins = ["pytestqt.plugin"]
