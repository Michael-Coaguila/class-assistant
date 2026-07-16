# run.ps1 — Lanza el Asistente de clase con su entorno (fuera de OneDrive).
# El venv vive fuera de OneDrive a propósito (ver README): evita el WinError 1114
# de carga de DLLs nativas y el desperdicio de sincronización.
$ErrorActionPreference = "Stop"
$venvPython = "C:\Users\maico\.venvs\class-assistant\Scripts\python.exe"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Test-Path $venvPython)) {
    Write-Error "No se encontró el entorno en $venvPython. Crea el venv como indica el README."
    exit 1
}
Push-Location $here
try {
    & $venvPython -m class_assistant
} finally {
    Pop-Location
}
