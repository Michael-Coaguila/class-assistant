"""office_convert.py — Convierte documentos de Office antiguos al formato actual.

Los .doc/.ppt/.xls son formatos binarios previos a 2007. No hay lector fiable en
Python para los tres, pero sí lo hay en casi todo PC con Windows: el propio Office.
Aquí se le pide por automatización COM (pywin32, ya dependencia de la app) que abra
el archivo y lo guarde como .docx/.pptx/.xlsx en una carpeta temporal; el texto lo
extrae después course_context con los lectores de siempre.

Si Office no está instalado, `convert` lanza ValueError con la salida manual.

Seguridad: abrir un archivo bajado de internet con Office por automatización se salta
la Vista protegida, así que se acota todo lo que Office haría por su cuenta:
  · solo se abren archivos OLE de verdad (por su firma de bytes): un HTML, RTF o MHT
    renombrado a .doc se rechaza, porque Office lo abriría con otro motor;
  · macros DESHABILITADAS (AutomationSecurity = 3), solo lectura y sin ventana;
  · sin reparación automática, sin diálogo de codificación y sin actualizar vínculos
    ni contenido externo.
Riesgo que queda: un fallo del propio Office explotable con un archivo malicioso. Para
documentos de origen dudoso, mejor convertirlos a mano (o no adjuntarlos).
"""

import logging
import os

_log = logging.getLogger(__name__)

# extensión antigua → (extensión nueva, aplicación COM)
_TARGETS = {
    ".doc": (".docx", "Word.Application"),
    ".ppt": (".pptx", "PowerPoint.Application"),
    ".xls": (".xlsx", "Excel.Application"),
}
# Firma de un archivo OLE (Compound File Binary): la de los .doc/.ppt/.xls de verdad.
_OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")
_MACROS_OFF = 3      # msoAutomationSecurityForceDisable
_WORD_DOCX = 12      # wdFormatXMLDocument
_PPT_PPTX = 24       # ppSaveAsOpenXMLPresentation
_EXCEL_XLSX = 51     # xlOpenXMLWorkbook


def can_convert(ext: str) -> bool:
    return ext.lower() in _TARGETS


def is_ole_file(path: str) -> bool:
    """¿El archivo es un documento OLE de Office (y no otra cosa con esa extensión)?"""
    try:
        with open(path, "rb") as f:
            return f.read(len(_OLE_MAGIC)) == _OLE_MAGIC
    except OSError:
        return False


def convert(path: str, out_dir: str) -> str:
    """Guarda `path` (.doc/.ppt/.xls) en formato actual dentro de `out_dir` y
    devuelve la ruta nueva. Lanza ValueError si no se pudo (Office ausente, archivo
    dañado o protegido)."""
    ext = os.path.splitext(path)[1].lower()
    new_ext, prog_id = _TARGETS[ext]
    src = os.path.abspath(path)
    dst = os.path.join(os.path.abspath(out_dir),
                       os.path.splitext(os.path.basename(path))[0] + new_ext)
    if not is_ole_file(src):
        raise ValueError(f"el archivo no es un {ext} de Office válido (¿otro formato "
                         f"renombrado?): ábrelo y guárdalo como {new_ext}")
    try:
        import pythoncom
        import win32com.client
    except ImportError as e:
        raise ValueError(_manual(ext, new_ext, "falta pywin32")) from e

    pythoncom.CoInitialize()   # COM por hilo: esto corre en el worker que adjunta
    try:
        try:
            app = win32com.client.DispatchEx(prog_id)
        except Exception as e:  # noqa: BLE001 — "clase no registrada": no hay Office
            raise ValueError(_manual(ext, new_ext, "no se encontró Microsoft Office")) from e
        try:
            {".doc": _word, ".ppt": _powerpoint, ".xls": _excel}[ext](app, src, dst)
        except Exception as e:  # noqa: BLE001
            _log.warning("Conversión de %s falló: %s", os.path.basename(path), e)
            raise ValueError(_manual(ext, new_ext, "Office no pudo abrirlo")) from e
    finally:
        pythoncom.CoUninitialize()
    if not os.path.exists(dst):
        raise ValueError(_manual(ext, new_ext, "Office no generó el archivo"))
    return dst


def _manual(ext, new_ext, why) -> str:
    return (f"no se pudo convertir el {ext} automáticamente ({why}): ábrelo y guárdalo "
            f"como {new_ext}")


def _word(app, src, dst):
    # DispatchEx crea un Word propio: cerrarlo no toca los documentos del usuario.
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = _MACROS_OFF
        try:
            app.Options.UpdateLinksAtOpen = False   # sin vínculos a otros archivos
            app.Options.UpdateFieldsAtPrint = False
        except Exception:  # noqa: BLE001, S110 — opción ausente en alguna versión
            pass
        doc = app.Documents.Open(src, ConfirmConversions=False, ReadOnly=True,
                                 AddToRecentFiles=False, Revert=False,
                                 OpenAndRepair=False, NoEncodingDialog=True)
        try:
            doc.SaveAs2(dst, FileFormat=_WORD_DOCX)
        finally:
            doc.Close(SaveChanges=0)
    finally:
        app.Quit()


def _excel(app, src, dst):
    try:
        app.Visible = False
        app.DisplayAlerts = False
        app.AutomationSecurity = _MACROS_OFF
        app.AskToUpdateLinks = False
        # CorruptLoad=0: carga normal, sin el modo de reparación de archivos dañados.
        wb = app.Workbooks.Open(src, UpdateLinks=0, ReadOnly=True, AddToMru=False,
                                CorruptLoad=0)
        try:
            wb.SaveAs(dst, FileFormat=_EXCEL_XLSX)
        finally:
            wb.Close(SaveChanges=False)
    finally:
        app.Quit()


def _powerpoint(app, src, dst):
    # PowerPoint es de instancia ÚNICA: `app` puede ser el que el usuario tiene
    # abierto con la clase. Por eso se restaura su ajuste de macros y solo se cierra
    # si, al terminar, no queda ninguna presentación abierta.
    previous = app.AutomationSecurity
    app.AutomationSecurity = _MACROS_OFF
    try:
        pres = app.Presentations.Open(src, ReadOnly=True, Untitled=False, WithWindow=False)
        try:
            pres.SaveAs(dst, _PPT_PPTX)
        finally:
            pres.Close()
    finally:
        app.AutomationSecurity = previous
        if app.Presentations.Count == 0:
            app.Quit()
