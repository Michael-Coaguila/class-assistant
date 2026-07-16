"""class_assistant — Asistente de clases (PyQt5 + faster-whisper + LLM).

Este __init__ se mantiene liviano a propósito: importar el paquete no debe
arrastrar PyQt5 ni las librerías nativas (eso lo orquesta main.py, donde el
orden de carga es crítico).
"""

from class_assistant._version import __version__

__all__ = ["__version__"]
