"""Test del OCR local (ocr.py) con Windows.Media.Ocr.

La imagen con texto es un FIXTURE pregenerado (tests/fixtures/ocr_sample.jpg,
"SUBNETTING VLSM 2026" en Arial 36): en los runners de CI Qt offscreen no tiene
fuentes, así que generar la imagen al vuelo produce un lienzo en blanco y el
test fallaría por la razón equivocada. Si este Windows no tiene motor OCR (o
falta winsdk), el test se salta: la app degrada igual de silenciosamente.
"""

import base64
import os

import pytest

from class_assistant import ocr

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "ocr_sample.jpg")


@pytest.mark.skipif(not ocr.is_available(), reason="sin motor OCR de Windows / winsdk")
def test_ocr_lee_texto_de_una_imagen():
    with open(_FIXTURE, "rb") as f:
        jpeg_b64 = base64.b64encode(f.read()).decode("ascii")
    text = ocr.ocr_image_b64(jpeg_b64)
    # El motor puede fallar algún carácter suelto; basta con que la palabra central
    # (limpia y lejos de los bordes) salga bien.
    assert "VLSM" in text.upper()


def test_ocr_con_entrada_vacia_o_corrupta_devuelve_vacio():
    assert ocr.ocr_image_b64("") == ""
    assert ocr.ocr_image_b64("no-es-base64!!") == ""
    assert ocr.ocr_image_b64(base64.b64encode(b"no es un jpeg").decode()) == ""
