"""ocr.py — OCR local de diapositivas con Windows.Media.Ocr (nativo de Win10+).

Cero modelos descargados y cero coste: usa el motor OCR del propio Windows vía
winsdk (WinRT). Complementa al LLM de visión — el OCR lee fiel el texto pequeño
(fórmulas no, pero sí etiquetas y código) — y permite explicar diapositivas
incluso SIN proveedor de visión configurado (DeepSeek es solo texto).

La API de WinRT es asíncrona; los workers llaman desde su propio hilo, así que
`asyncio.run` por invocación es suficiente (sin loop global que mantener).
"""

import asyncio
import base64
import logging

_log = logging.getLogger(__name__)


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
        return asyncio.run(_recognize(base64.b64decode(jpeg_b64), lang))
    except Exception as e:  # noqa: BLE001
        _log.info("OCR no disponible o falló (se sigue sin él): %s", e)
        return ""


async def _recognize(image_bytes: bytes, lang: str) -> str:
    from winsdk.windows.globalization import Language
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(image_bytes)
    await writer.store_async()
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()

    engine = None
    try:
        if OcrEngine.is_language_supported(Language(lang)):
            engine = OcrEngine.try_create_from_language(Language(lang))
    except Exception:  # noqa: BLE001 — idioma no instalado en este Windows
        engine = None
    engine = engine or OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        return ""
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines).strip()
