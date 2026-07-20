"""Test del OCR local (ocr.py) con Windows.Media.Ocr.

Se genera una imagen con texto usando Qt (la QApplication la da pytest-qt) y se
verifica que el motor nativo lo lee. Si este Windows no tiene motor OCR (o falta
winsdk), el test se salta: la app degrada igual de silenciosamente.
"""

import base64

import pytest

from class_assistant import ocr


def _text_image_b64(qtbot) -> str:
    from PyQt5.QtCore import QBuffer, Qt
    from PyQt5.QtGui import QColor, QFont, QImage, QPainter

    # Márgenes generosos: el motor OCR recorta caracteres pegados al borde.
    img = QImage(1000, 300, QImage.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    p.setPen(QColor("black"))
    p.setFont(QFont("Arial", 36, QFont.Bold))
    p.drawText(img.rect().adjusted(120, 80, -120, -80), Qt.AlignCenter,
               "SUBNETTING VLSM 2026")
    p.end()
    buf = QBuffer()
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "JPEG", 95)
    return base64.b64encode(bytes(buf.data())).decode("ascii")


@pytest.mark.skipif(not ocr.is_available(), reason="sin motor OCR de Windows / winsdk")
def test_ocr_lee_texto_de_una_imagen(qtbot):
    text = ocr.ocr_image_b64(_text_image_b64(qtbot))
    # El motor puede fallar algún carácter suelto; basta con que la palabra central
    # (limpia y lejos de los bordes) salga bien.
    assert "VLSM" in text.upper()


def test_ocr_con_entrada_vacia_o_corrupta_devuelve_vacio():
    assert ocr.ocr_image_b64("") == ""
    assert ocr.ocr_image_b64("no-es-base64!!") == ""
    assert ocr.ocr_image_b64(base64.b64encode(b"no es un jpeg").decode()) == ""
