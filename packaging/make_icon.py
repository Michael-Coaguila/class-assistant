"""make_icon.py — Genera packaging/app.ico (mismo diseño que el ícono del tray).

ICO multi-tamaño con entradas PNG (válidas desde Vista). Se ejecuta una vez;
el .ico resultante se commitea. Requiere PyQt5 (usa el plugin offscreen).

Uso:  python packaging/make_icon.py
"""

import os
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QBuffer, QIODevice, Qt
from PyQt5.QtGui import QColor, QFont, QImage, QPainter

# QGuiApplication segfaultea con el plugin offscreen en este entorno; QApplication no.
from PyQt5.QtWidgets import QApplication

SIZES = (16, 24, 32, 48, 64, 128, 256)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")


def render(size: int) -> bytes:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    m = max(1, round(size * 2 / 32))          # margen ~2px a 32px
    r = max(2, round(size * 7 / 32))          # radio ~7px a 32px
    p.setBrush(QColor("#2980B9"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(m, m, size - 2 * m, size - 2 * m, r, r)
    p.setPen(QColor("white"))
    font = QFont("Segoe UI")
    font.setPixelSize(round(size * 0.62))
    font.setBold(True)
    p.setFont(font)
    p.drawText(img.rect(), Qt.AlignCenter, "A")
    p.end()

    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def main():
    # Debe conservarse una referencia: si la QApplication se recolecta, el
    # font-engine de drawText muere con ella (access violation).
    _app = QApplication(sys.argv)  # noqa: F841
    pngs = [(s, render(s)) for s in SIZES]

    # Formato ICO: ICONDIR + N × ICONDIRENTRY + datos.
    header = struct.pack("<HHH", 0, 1, len(pngs))
    entries, blobs = b"", b""
    offset = len(header) + 16 * len(pngs)
    for size, data in pngs:
        dim = 0 if size >= 256 else size      # 0 = 256 en el formato ICO
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)

    with open(OUT, "wb") as f:
        f.write(header + entries + blobs)
    print(f"escrito {OUT} ({os.path.getsize(OUT)} bytes, {len(pngs)} tamaños)")


if __name__ == "__main__":
    main()
