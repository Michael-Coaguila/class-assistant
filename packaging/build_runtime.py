"""build_runtime.py — Construye el runtime embebido (CPython + dependencias).

Produce <out>/runtime/ con:
  · Python embeddable 3.12 (python.org), con `._pth` ajustado para procesar
    site-packages con semántica normal de `site`.
  · Lib/site-packages instalado desde uv.lock (torch CPU-only).
  · Fix de pywin32: sus DLLs de sistema se copian junto a python.exe porque el
    script postinstall no corre con `pip install --target`.
  · RUNTIME_VERSION: hash del lockfile. Si cambia entre releases, el updater
    baja el instalador completo en lugar del zip de la app.

Uso:  python packaging/build_runtime.py [--out DIR]
Por defecto construye FUERA de OneDrive (en %LOCALAPPDATA%) para no castigar
la sincronización con ~2 GB de artefactos.
"""

import argparse
import hashlib
import io
import os
import shutil
import subprocess
import urllib.request
import zipfile

PYTHON_VERSION = "3.12.10"
EMBED_URL = (f"https://www.python.org/ftp/python/{PYTHON_VERSION}/"
             f"python-{PYTHON_VERSION}-embed-amd64.zip")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Límite duro: si el runtime pasa de 3 GB sin comprimir, casi seguro se coló
# torch con CUDA (el pin al índice CPU falló) y el instalador no cabrá en
# GitHub Releases.
MAX_RUNTIME_BYTES = 3 * 1024**3


def default_out() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "class-assistant-build")


def log(msg: str) -> None:
    print(f"[build_runtime] {msg}", flush=True)


def run(cmd: list[str]) -> None:
    log("$ " + " ".join(cmd))
    subprocess.run(cmd, check=True)


def download_embeddable(runtime_dir: str) -> None:
    log(f"descargando {EMBED_URL}")
    with urllib.request.urlopen(EMBED_URL, timeout=120) as resp:
        data = resp.read()
    log(f"descargado: {len(data) / 1e6:.1f} MB")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        zf.extractall(runtime_dir)


def patch_pth(runtime_dir: str) -> None:
    """El embeddable trae `import site` comentado: sin activarlo no se procesan
    los .pth de site-packages y varios paquetes no resuelven sus DLLs."""
    pth = next(f for f in os.listdir(runtime_dir) if f.endswith("._pth"))
    path = os.path.join(runtime_dir, pth)
    with open(path, encoding="utf-8") as f:
        content = f.read()
    content = content.replace("#import site", "import site")
    if "Lib/site-packages" not in content:
        content = content.rstrip("\n") + "\nLib/site-packages\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    log(f"parcheado {pth}")


def install_deps(runtime_dir: str) -> str:
    """Instala las dependencias exactas de uv.lock en Lib/site-packages."""
    site = os.path.join(runtime_dir, "Lib", "site-packages")
    os.makedirs(site, exist_ok=True)
    req = os.path.join(runtime_dir, "requirements.lock.txt")
    run(["uv", "export", "--no-dev", "--frozen", "--no-emit-project",
         "--no-hashes", "-o", req, "--directory", ROOT])
    # El índice extra de PyTorch es necesario para resolver los pins "+cpu"
    # (torch==X.Y.Z+cpu no existe en PyPI).
    run(["uv", "pip", "install", "--target", site, "-r", req,
         "--index", "https://download.pytorch.org/whl/cpu",
         "--index-strategy", "unsafe-best-match",
         "--python-version", PYTHON_VERSION, "--python-platform", "windows"])
    return site


def fix_pywin32(runtime_dir: str, site: str) -> None:
    """`pip install --target` no ejecuta el postinstall de pywin32, así que
    pywintypes312.dll/pythoncom312.dll no se encuentran al importar win32*.
    Copiarlas junto a python.exe las pone en el path de búsqueda de DLLs."""
    src = os.path.join(site, "pywin32_system32")
    if not os.path.isdir(src):
        log("AVISO: no existe pywin32_system32; ¿cambió pywin32?")
        return
    for name in os.listdir(src):
        shutil.copy2(os.path.join(src, name), os.path.join(runtime_dir, name))
        log(f"pywin32 fix: {name} -> runtime/")


def write_runtime_version(out_dir: str, runtime_dir: str) -> str:
    """RUNTIME_VERSION = sha256(uv.lock + versión de Python embebido)."""
    h = hashlib.sha256()
    h.update(PYTHON_VERSION.encode())
    with open(os.path.join(ROOT, "uv.lock"), "rb") as f:
        h.update(f.read())
    version = h.hexdigest()[:16]
    with open(os.path.join(runtime_dir, "RUNTIME_VERSION"), "w", encoding="ascii") as f:
        f.write(version + "\n")
    log(f"RUNTIME_VERSION = {version}")
    return version


def check_size(runtime_dir: str) -> None:
    total = sum(os.path.getsize(os.path.join(dp, f))
                for dp, _, files in os.walk(runtime_dir) for f in files)
    log(f"tamaño del runtime: {total / 1e9:.2f} GB sin comprimir")
    if total > MAX_RUNTIME_BYTES:
        raise SystemExit(
            f"ERROR: runtime de {total / 1e9:.2f} GB (> {MAX_RUNTIME_BYTES / 1e9:.0f} GB). "
            "Casi seguro se coló torch CUDA: revisa el pin a pytorch-cpu en pyproject.toml.")


def smoke_test(runtime_dir: str) -> None:
    """El runtime debe poder importar las librerías nativas críticas."""
    py = os.path.join(runtime_dir, "python.exe")
    code = ("import numpy, scipy.signal, soundfile, pyaudiowpatch, torch, "
            "ctranslate2, onnxruntime, faster_whisper, silero_vad, "
            "win32crypt, PyQt5.QtCore; "
            "print('runtime smoke OK, torch', torch.__version__)")
    run([py, "-c", code])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=default_out())
    ap.add_argument("--skip-smoke", action="store_true")
    args = ap.parse_args()

    runtime_dir = os.path.join(args.out, "runtime")
    if os.path.isdir(runtime_dir):
        log(f"limpiando build anterior: {runtime_dir}")
        shutil.rmtree(runtime_dir)
    os.makedirs(runtime_dir, exist_ok=True)

    download_embeddable(runtime_dir)
    patch_pth(runtime_dir)
    site = install_deps(runtime_dir)
    fix_pywin32(runtime_dir, site)
    write_runtime_version(args.out, runtime_dir)
    check_size(runtime_dir)
    if not args.skip_smoke:
        smoke_test(runtime_dir)
    log(f"runtime listo en {runtime_dir}")


if __name__ == "__main__":
    main()
