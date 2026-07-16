"""
slide_utils.py — Preparación de capturas de diapositivas para el LLM con visión.

Convierte un QImage (la captura de pantalla) al formato neutro de imagen que entiende
llm_client: {"type": "image", "media_type": "image/jpeg", "data": "<base64>"}.
Se reduce y comprime (JPEG) para que el payload sea pequeño (~150-400 KB) sin perder la
legibilidad del texto de una diapositiva. Módulo puro-Qt-GUI (sin widgets): testeable
offscreen.
"""

import base64

from PyQt5.QtCore import QBuffer, QByteArray, Qt


def qimage_to_jpeg_b64(image, max_dim=1400, quality=80) -> dict:
    """QImage → parte de imagen en formato neutro (JPEG base64, reducida a max_dim)."""
    if image is None or image.isNull():
        raise ValueError("Captura vacía.")
    if max(image.width(), image.height()) > max_dim:
        image = image.scaled(max_dim, max_dim, Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    if not image.save(buf, "JPEG", quality):
        raise ValueError("No se pudo codificar la captura a JPEG.")
    buf.close()
    return {"type": "image", "media_type": "image/jpeg",
            "data": base64.b64encode(bytes(ba)).decode("ascii")}
