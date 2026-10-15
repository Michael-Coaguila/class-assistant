"""ocr.py — OCR local con Windows.Media.Ocr (nativo de Win10+).

Cero modelos descargados y cero coste: usa el motor OCR del propio Windows vía
winsdk (WinRT). Dos usos:
  · Capturas de diapositivas: complementa al LLM de visión — el OCR lee fiel el
    texto pequeño (fórmulas no, pero sí etiquetas y código) — y permite explicarlas
    incluso SIN proveedor de visión configurado (DeepSeek es solo texto).
  · Documentos del curso sin texto: un PDF escaneado o una diapositiva que es una
    foto no tienen nada que extraer; aquí se "leen" sus imágenes. Las páginas de PDF
    las dibuja el propio Windows (Windows.Data.Pdf), sin dependencias nuevas.

La API de WinRT es asíncrona; los workers llaman desde su propio hilo, así que
`asyncio.run` por invocación es suficiente (sin loop global que mantener).
"""

import asyncio
import base64
import logging
import os

_log = logging.getLogger(__name__)

# Ancho (px) al que se dibuja cada página de PDF antes del OCR: suficiente para leer
# letra de cuerpo 9-10 pt sin disparar el tiempo por página (~1 s).
_PDF_RENDER_WIDTH = 1800


def is_available() -> bool:
    """True si winsdk está instalado y hay ALGÚN motor OCR en el sistema."""
    try:
        from winsdk.windows.media.ocr import OcrEngine
        return OcrEngine.try_create_from_user_profile_languages() is not None
    except Exception:  # noqa: BLE001 — sin winsdk / WinRT no disponible
        return False


def ocr_image_b64(jpeg_b64: str, lang: str = "es") -> str:
    """Texto de una imagen JPEG en base64 (formato neutro de llm_client).
    Devuelve "" si no hay motor o algo falla: el OCR nunca rompe el flujo."""
    if not jpeg_b64:
        return ""
    try:
        data = base64.b64decode(jpeg_b64)
    except ValueError:   # base64 corrupto: igual que cualquier otro fallo, sin OCR
        return ""
    return ocr_image_bytes(data, lang)


def ocr_image_bytes(image_bytes: bytes, lang: str = "es") -> str:
    """Texto de una imagen (PNG, JPEG, BMP, GIF o TIFF) dada como bytes. "" si no hay
    motor, el formato no se puede decodificar o algo falla."""
    if not image_bytes:
        return ""
    try:
        return asyncio.run(_recognize(image_bytes, lang))
    except Exception as e:  # noqa: BLE001
        _log.info("OCR no disponible o falló (se sigue sin él): %s", e)
        return ""


def ocr_pdf_pages(path: str, pages, lang: str = "es", progress=None) -> dict:
    """Texto por OCR de las páginas indicadas (numeradas desde 1) de un PDF →
    {página: texto}. Las que fallen o salgan vacías no aparecen. `progress(hechas,
    total)` se llama tras cada página: un PDF escaneado largo tarda ~1 s por página."""
    pages = list(pages)
    if not pages:
        return {}
    try:
        return asyncio.run(_recognize_pdf(path, pages, lang, progress))
    except Exception as e:  # noqa: BLE001
        _log.info("OCR del PDF no disponible o falló (se sigue sin él): %s", e)
        return {}


def _engine(lang: str):
    from winsdk.windows.globalization import Language
    from winsdk.windows.media.ocr import OcrEngine

    engine = None
    try:
        if OcrEngine.is_language_supported(Language(lang)):
            engine = OcrEngine.try_create_from_language(Language(lang))
    except Exception:  # noqa: BLE001 — idioma no instalado en este Windows
        engine = None
    return engine or OcrEngine.try_create_from_user_profile_languages()


async def _recognize_stream(stream, engine) -> str:
    """OCR de una imagen ya cargada en un stream WinRT."""
    from winsdk.windows.graphics.imaging import BitmapDecoder

    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines).strip()


async def _recognize(image_bytes: bytes, lang: str) -> str:
    from winsdk.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    engine = _engine(lang)
    if engine is None:
        return ""
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(image_bytes)  # type: ignore[arg-type]  # stub: Array[int]
    await writer.store_async()
    return await _recognize_stream(stream, engine)


async def _recognize_pdf(path: str, pages: list, lang: str, progress) -> dict:
    from winsdk.windows.data.pdf import PdfDocument, PdfPageRenderOptions
    from winsdk.windows.storage import StorageFile
    from winsdk.windows.storage.streams import InMemoryRandomAccessStream

    engine = _engine(lang)
    if engine is None:
        return {}
    file = await StorageFile.get_file_from_path_async(os.path.abspath(path))
    doc = await PdfDocument.load_from_file_async(file)  # type: ignore[call-overload]
    out = {}
    for done, n in enumerate(pages, start=1):
        try:
            options = PdfPageRenderOptions()
            options.destination_width = _PDF_RENDER_WIDTH
            stream = InMemoryRandomAccessStream()
            await doc.get_page(n - 1).render_to_stream_async(stream, options)
            text = await _recognize_stream(stream, engine)
            if text:
                out[n] = text
        except Exception as e:  # noqa: BLE001 — una página ilegible no tumba el resto
            _log.info("OCR de la página %d falló: %s", n, e)
        if progress is not None:
            progress(done, len(pages))
    return out
