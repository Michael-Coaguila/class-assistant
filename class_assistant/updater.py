"""updater.py — Actualización automática vía GitHub Releases.

Arquitectura (ver packaging/): la instalación separa runtime (pesado, cambia
poco) de app\\<versión>\\ (el código, ligero). Cada release publica en un repo
PÚBLICO de solo-releases:

  · app-<v>.zip                    el paquete class_assistant (KB)
  · ClassAssistant-Setup-<v>.exe   instalador completo (GB)
  · manifest.json                  versión, runtime_version y sha256 de ambos

Flujo: check en un hilo → si hay versión nueva y el runtime instalado coincide
con manifest.runtime_version, se descarga y extrae el zip a app\\<v>\\ (jamás se
tocan los archivos de la versión corriendo) y se escribe .complete al final; el
launcher arranca la nueva versión en el siguiente inicio. Si el runtime cambió,
hay que pasar por el instalador completo (el llamador decide cuándo).

En desarrollo (sin runtime\\RUNTIME_VERSION dos niveles arriba) el updater se
desactiva solo: el dev nunca se auto-actualiza.

Para pruebas: CLASS_ASSISTANT_UPDATE_URL puede apuntar a un JSON con el formato
de /releases/latest de la API de GitHub. Solo se aceptan URLs https; para usar
http/file en local hay que exportar además CLASS_ASSISTANT_DEV_UPDATES=1.
"""

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

from class_assistant._version import __version__

_log = logging.getLogger(__name__)

_CHECK_INTERVAL_S = 24 * 3600
_TIMEOUT_S = 30
_UA = {"User-Agent": f"class-assistant/{__version__}"}  # la API de GitHub lo exige

# Clave pública ed25519 (hex, 32 bytes) con la que se firma manifest.json de cada
# release. El sha256 del manifest viaja por el MISMO origen que los binarios, así
# que solo la firma (cuya clave privada existe únicamente como secret de GitHub
# Actions) impide que un origen comprometido fabrique un manifest válido.
# Vacía = verificación desactivada (par de claves aún no generado). Para activarla:
#   uv run python packaging/sign_manifest.py keygen
_MANIFEST_PUBKEY_HEX = ""


# ── Utilidades ────────────────────────────────────────────────────────────────

def parse_semver(text):
    """'v1.2.3' o '1.2.3' → (1, 2, 3); None si no es una versión."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(g) for g in m.groups()) if m else None


def _fetch_bytes(url):
    req = urllib.request.Request(url, headers=_UA)  # noqa: S310 — esquema validado en _latest_release_url
    with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:  # noqa: S310
        return resp.read()


def _fetch_json(url):
    return json.loads(_fetch_bytes(url).decode("utf-8"))


def _manifest_signature_ok(manifest_bytes, sig_bytes):
    """Verifica la firma ed25519 (base64) de manifest.json con la clave embebida."""
    try:
        from nacl.signing import VerifyKey
        VerifyKey(bytes.fromhex(_MANIFEST_PUBKEY_HEX)).verify(
            manifest_bytes, base64.b64decode(sig_bytes))
        return True
    except Exception as e:
        _log.warning("updater: firma del manifest inválida: %s", e)
        return False


def _download(url, dest, sha256=None):
    """Descarga a `dest` (vía .part) y verifica sha256 si se da. Lanza si no coincide."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers=_UA)  # noqa: S310 — esquema validado en _latest_release_url
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp, open(part, "wb") as f:  # noqa: S310
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            h.update(chunk)
            f.write(chunk)
    if sha256 and h.hexdigest().lower() != sha256.lower():
        os.remove(part)
        raise ValueError(f"sha256 no coincide para {os.path.basename(dest)}")
    os.replace(part, dest)
    return dest


# ── Detección de la instalación ───────────────────────────────────────────────

def install_root():
    """Raíz de la instalación (…\\Programs\\ClassAssistant) o None en desarrollo.

    El paquete instalado vive en <raíz>\\app\\<versión>\\class_assistant\\."""
    pkg = os.path.dirname(os.path.abspath(__file__))
    version_dir = os.path.dirname(pkg)
    app_dir = os.path.dirname(version_dir)
    root = os.path.dirname(app_dir)
    if (os.path.basename(app_dir).lower() == "app"
            and os.path.exists(os.path.join(root, "runtime", "RUNTIME_VERSION"))):
        return root
    return None


def installed_runtime_version(root):
    try:
        with open(os.path.join(root, "runtime", "RUNTIME_VERSION"), encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return None


# ── Check contra GitHub Releases ─────────────────────────────────────────────

def _latest_release_url(settings):
    override = os.environ.get("CLASS_ASSISTANT_UPDATE_URL")
    if override:
        # Solo https: un override http/file serviría un manifest (y sus sha256)
        # fabricados → ejecución de código. El flag DEV lo permite para pruebas.
        scheme = urllib.parse.urlparse(override).scheme.lower()
        if scheme == "https" or os.environ.get("CLASS_ASSISTANT_DEV_UPDATES") == "1":
            return override
        _log.warning(
            "updater: CLASS_ASSISTANT_UPDATE_URL ignorada (esquema %r; solo https, o "
            "exporta CLASS_ASSISTANT_DEV_UPDATES=1 para pruebas locales)", scheme)
    repo = (settings.get("update_repo") or "").strip()
    if not repo:
        return None
    return f"https://api.github.com/repos/{repo}/releases/latest"


def check_for_update(settings, force=False):
    """Consulta la última release. Devuelve un dict con la actualización pendiente
    o None (sin novedad / desactivado / error de red — siempre silencioso).

    dict: {"version", "runtime_changed", "app_zip_url", "app_zip_sha256",
           "installer_url", "installer_sha256"}
    """
    root = install_root()
    if root is None:
        _log.info("updater: modo desarrollo (sin runtime instalado); desactivado")
        return None
    if not settings.get("update_check_enabled", True):
        return None
    if not force and time.time() - float(settings.get("update_last_check") or 0) < _CHECK_INTERVAL_S:
        return None
    url = _latest_release_url(settings)
    if not url:
        _log.info("updater: update_repo sin configurar; desactivado")
        return None

    try:
        release = _fetch_json(url)
        settings.set("update_last_check", int(time.time()))
        remote = parse_semver(release.get("tag_name", ""))
        local = parse_semver(__version__)
        if not remote or not local or remote <= local:
            return None
        assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
        if "manifest.json" not in assets:
            _log.warning("updater: release %s sin manifest.json", release.get("tag_name"))
            return None
        manifest_bytes = _fetch_bytes(assets["manifest.json"])
        if _MANIFEST_PUBKEY_HEX:
            sig_url = assets.get("manifest.json.sig")
            if not sig_url or not _manifest_signature_ok(manifest_bytes, _fetch_bytes(sig_url)):
                _log.warning("updater: release %s sin firma válida del manifest; se ignora",
                             release.get("tag_name"))
                return None
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        zip_name = manifest.get("app_zip", "")
        installer_name = manifest.get("installer", "")
        return {
            "version": manifest["version"],
            "runtime_changed": manifest.get("runtime_version") != installed_runtime_version(root),
            "app_zip_url": assets.get(zip_name),
            "app_zip_sha256": manifest.get("app_zip_sha256"),
            "installer_url": assets.get(installer_name),
            "installer_sha256": manifest.get("installer_sha256"),
        }
    except Exception as e:
        _log.info("updater: check fallido (se ignora): %s", e)
        return None


# ── Aplicación de la actualización ────────────────────────────────────────────

def _updates_dir():
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "ClassAssistant", "updates")


def _extract_zip_safe(zip_path, target):
    """Extrae el zip validando cada miembro contra path traversal (zip-slip).

    zipfile no tiene el parámetro `filter` de tarfile: hay que comprobar a mano
    que la ruta resuelta de cada miembro quede dentro del destino (cubre "../",
    rutas absolutas y letras de unidad). Lanza ValueError si algo escapa."""
    base = os.path.realpath(target)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            dest = os.path.realpath(os.path.join(base, info.filename))
            if dest != base and not dest.startswith(base + os.sep):
                raise ValueError(f"zip inseguro: {info.filename!r} escapa del destino")
        zf.extractall(target)


def stage_app_update(info):
    """Descarga y extrae app-<v>.zip en <raíz>\\app\\<v>\\ y marca .complete.

    No toca la versión en ejecución; la nueva se activa en el siguiente arranque.
    Devuelve True si quedó lista."""
    root = install_root()
    if root is None or not info.get("app_zip_url"):
        return False
    version = info["version"]
    target = os.path.join(root, "app", version)
    if os.path.exists(os.path.join(target, ".complete")):
        return True  # ya estaba aplicada (p. ej. el usuario no reinició aún)
    try:
        zip_path = _download(info["app_zip_url"],
                             os.path.join(_updates_dir(), f"app-{version}.zip"),
                             info.get("app_zip_sha256"))
    except Exception as e:
        _log.warning("updater: descarga de app-%s fallida: %s", version, e)
        return False
    try:
        if os.path.isdir(target):
            shutil.rmtree(target)  # restos de un intento anterior sin .complete
        os.makedirs(target, exist_ok=True)
        _extract_zip_safe(zip_path, target)
        with open(os.path.join(target, ".complete"), "w", encoding="ascii") as f:
            f.write(info.get("app_zip_sha256") or "ok")
        os.remove(zip_path)
        _log.warning("updater: v%s lista; se activará al reiniciar la app", version)
        return True
    except Exception as e:
        _log.warning("updater: no se pudo aplicar v%s: %s", version, e)
        return False


def download_installer(info):
    """Descarga el instalador completo verificado. Devuelve su ruta o None.
    El llamador lo lanza con /SILENT /CURRENTUSER al salir de la app."""
    if not info.get("installer_url"):
        return None
    dest = os.path.join(_updates_dir(), f"ClassAssistant-Setup-{info['version']}.exe")
    try:
        return _download(info["installer_url"], dest, info.get("installer_sha256"))
    except Exception as e:
        _log.warning("updater: descarga del instalador fallida: %s", e)
        return None
