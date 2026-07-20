"""Panel de transcripción en vivo (extraído de overlay.py).

QTextEdit de solo lectura con la transcripción final de la clase. Nace oculto
con altura fija; el overlay lo muestra/oculta desde el menú ⋯.
"""

from PyQt5.QtWidgets import QTextEdit

from class_assistant.text_format import esc as _esc
from class_assistant.ui.theme import _TRANSCRIPT_STYLE
from class_assistant.ui.widgets import _enable_kinetic_scroll


class TranscriptPanel(QTextEdit):
    """Transcripción de la clase (oculta, altura fija, autoscroll al final)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFixedHeight(64)
        self.setStyleSheet(_TRANSCRIPT_STYLE)
        self.setPlaceholderText("Transcripción de la clase en vivo…")
        self.setVisible(False)
        _enable_kinetic_scroll(self)

    def append_final(self, text: str, speaker: str = None):
        """Añade una línea final coloreada por hablante y baja el scroll al fondo."""
        if speaker == "Tú":
            html = f'<span style="color:#c79ae0;"><b>Tú:</b></span> {_esc(text)}'
        elif speaker:
            html = f'<span style="color:#8a93a0;"><b>{_esc(speaker)}:</b></span> {_esc(text)}'
        else:
            html = _esc(text)
        self.append(html)
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())
