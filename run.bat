@echo off
REM run.bat -- Lanza el Asistente de clase con su entorno (fuera de OneDrive).
REM Un .bat evita el bloqueo de la execution policy de PowerShell.
set "VENV_PY=C:\Users\maico\.venvs\class-assistant\Scripts\python.exe"
if not exist "%VENV_PY%" (
  echo No se encontro el entorno en "%VENV_PY%".
  echo Crea el venv como indica el README.
  pause
  exit /b 1
)
pushd "%~dp0"
"%VENV_PY%" -m class_assistant
popd
if errorlevel 1 pause
