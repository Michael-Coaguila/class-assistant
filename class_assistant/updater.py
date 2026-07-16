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

Para pruebas: CLASS_ASSISTANT_UPDATE_URL puede apuntar (http/https/file) a un
JSON con el formato de /releases/latest de la API de GitHub.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import urllib.request
import zipfile

from class_assistant._version import __version__

_log = logging.getLogger(__name__)

_CHECK_INTERVAL_S = 24 * 3600
_TIMEOUT_S = 30
_UA = {"User-Agent": f"class-assistant/{__version__}"}  # la API de GitHub lo exige


# ── Utilidades ────────────────────────────────────────────────────────────────

def parse_semver(text):
    """'v1.2.3' o '1.2.3' → (1, 2, 3); None si no es una versión."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(g) for g in m.groups()) if m else None


def _fetch_json(url):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download(url, dest, sha256=None):
    """Descarga a `dest` (vía .part) y verifica sha256 si se da. Lanza si no coincide."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers=_UA)
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp, open(part, "wb") as f:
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
        return override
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
        manifest = _fetch_json(assets["manifest.json"])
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
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(target)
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
