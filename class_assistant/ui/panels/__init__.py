"""Paneles del overlay: piezas extraídas de overlay.py por responsabilidad.

- transcript_panel: transcripción de la clase en vivo.
- chat_panel: chat de burbujas/tarjetas con streaming y scroll inteligente.
- control_bar: cabecera + fila hero + barra de herramientas.
- window_frame: comportamiento de ventana (drag, opacidad, plegado, Win32).
"""

from class_assistant.ui.panels.chat_panel import ChatPanel
from class_assistant.ui.panels.control_bar import ControlBar
from class_assistant.ui.panels.transcript_panel import TranscriptPanel
from class_assistant.ui.panels.window_frame import WindowFrameMixin

__all__ = ["ChatPanel", "ControlBar", "TranscriptPanel", "WindowFrameMixin"]
