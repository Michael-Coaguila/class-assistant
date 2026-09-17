# POC Fase A — arranca la prueba de concepto de la vista web.
# Requiere: pip install "pywebview[edgechromium]" pywin32   (ver README.md)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
python "$here\app.py"
