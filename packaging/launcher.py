"""launcher.py — Arrancador de la app instalada.

Instalado en <install>\\launcher.py y ejecutado por el acceso directo con
<install>\\runtime\\pythonw.exe. Elige la versión más nueva COMPLETA de la app
en <install>\\app\\<semver>\\ (marcador .complete escrito al final de cada
update: una extracción a medias nunca se arranca), la pone en sys.path y
ejecuta el paquete. Así el updater instala versiones nuevas sin tocar jamás
los archivos de la versión que está corriendo.

Este archivo solo cambia con el instalador completo: mantenerlo mínimo.
"""

import ctypes
import os
import runpy
import shutil
import sys

INSTALL_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(INSTALL_DIR, "app")


def _semver_key(name):
    try:
        return tuple(int(p) for p in name.split("."))
    except ValueError:
        return None


def _complete_versions():
    if not os.path.isdir(APP_DIR):
        return []
    out = []
    for name in os.listdir(APP_DIR):
        key = _semver_key(name)
        if key and os.path.exists(os.path.join(APP_DIR, name, ".complete")):
            out.append((key, name))
    return sorted(out)


def _prune_old(versions):
    """Conserva la actual y una anterior (rollback manual); borra el resto."""
    for _, name in versions[:-2]:
        try:
            shutil.rmtree(os.path.join(APP_DIR, name))
        except OSError:
            pass  # la próxima ejecución lo reintenta


def main():
    versions = _complete_versions()
    if not versions:
        ctypes.windll.user32.MessageBoxW(
            None, "No hay ninguna versión de la app instalada.\n"
            "Reinstala el Asistente de clase.", "Asistente de clase", 0x10)
        sys.exit(1)
    _prune_old(versions)
    current = os.path.join(APP_DIR, versions[-1][1])

    # Identidad propia en la barra de tareas (no "Python").
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClassAssistant.App")

    sys.path.insert(0, current)
    runpy.run_module("class_assistant", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
