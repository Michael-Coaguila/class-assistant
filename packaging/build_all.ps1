# build_all.ps1 — Build completo de release: runtime + instalador + zip de app + manifest.
#
# Uso:
#   powershell -File packaging\build_all.ps1                # build completo
#   powershell -File packaging\build_all.ps1 -SkipRuntime   # reusar runtime ya construido
#   powershell -File packaging\build_all.ps1 -SourceZip     # zip con .py (debug) en vez de bytecode
#
# Salidas en <BuildRoot>\out\:
#   ClassAssistant-Setup-<v>.exe   instalador completo (runtime + app)
#   app-<v>.zip                    solo el código de la app (update ligero)
#   manifest.json                  versión, runtime_version y sha256 de ambos
#
# El build vive FUERA de OneDrive (por defecto %LOCALAPPDATA%\class-assistant-build)
# para no sincronizar ~2 GB de artefactos.

param(
    [string]$BuildRoot = (Join-Path $env:LOCALAPPDATA "class-assistant-build"),
    [switch]$SkipRuntime,
    [switch]$SourceZip,   # incluir .py legibles en el zip (por defecto: solo bytecode)
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot   # raíz del proyecto (packaging\..)

function Step($msg) { Write-Host "== $msg" -ForegroundColor Cyan }

# ── Versión (fuente única: class_assistant\_version.py) ──────────────────────
$versionLine = Select-String -Path (Join-Path $repo "class_assistant\_version.py") -Pattern '__version__\s*=\s*"([^"]+)"'
$version = $versionLine.Matches[0].Groups[1].Value
if (-not $version) { throw "No se pudo leer __version__ de _version.py" }
# pyproject.toml debe coincidir (una versión desincronizada confunde a pip/uv y al updater).
$pyprojVer = (Select-String -Path (Join-Path $repo "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if ($pyprojVer -ne $version) { throw "Versión inconsistente: _version.py=$version pero pyproject.toml=$pyprojVer" }
Step "Versión: $version"

$runtimeDir = Join-Path $BuildRoot "runtime"
$stageDir   = Join-Path $BuildRoot "stage"
$outDir     = Join-Path $BuildRoot "out"

# ── 1. Runtime (CPython embebido + dependencias) ─────────────────────────────
if ($SkipRuntime -and (Test-Path (Join-Path $runtimeDir "RUNTIME_VERSION"))) {
    Step "Runtime: reusando el existente en $runtimeDir"
} else {
    Step "Runtime: construyendo (esto descarga ~1 GB la primera vez)"
    # Se usa el Python de uv para correr el script (no requiere venv previo).
    uv run --no-project --python 3.12 python (Join-Path $repo "packaging\build_runtime.py") --out $BuildRoot
    if ($LASTEXITCODE -ne 0) { throw "build_runtime.py falló" }
}
$runtimeVersion = (Get-Content (Join-Path $runtimeDir "RUNTIME_VERSION") -TotalCount 1).Trim()
Step "RUNTIME_VERSION = $runtimeVersion"

# ── 2. Código de la app (bytecode-only por defecto) ──────────────────────────
Step "App: preparando class_assistant $version"
$appStage = Join-Path $stageDir "app\$version"
if (Test-Path $stageDir) { Remove-Item -Recurse -Force $stageDir }
New-Item -ItemType Directory -Force $appStage | Out-Null

$pkgSrc = Join-Path $repo "class_assistant"
$pkgDst = Join-Path $appStage "class_assistant"
Copy-Item -Recurse $pkgSrc $pkgDst
Get-ChildItem $pkgDst -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

if (-not $SourceZip) {
    # compileall -b deja module.pyc junto a module.py; se borran los .py después.
    # Se compila con el Python del runtime para garantizar bytecode compatible.
    $runtimePy = Join-Path $runtimeDir "python.exe"
    & $runtimePy -m compileall -b -q $pkgDst
    if ($LASTEXITCODE -ne 0) { throw "compileall falló" }
    Get-ChildItem $pkgDst -Recurse -Filter "*.py" | Remove-Item -Force
    Get-ChildItem $pkgDst -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
    Step "App: bytecode-only (sin .py legibles)"
}

New-Item -ItemType Directory -Force $outDir | Out-Null
$appZip = Join-Path $outDir "app-$version.zip"
if (Test-Path $appZip) { Remove-Item -Force $appZip }
Compress-Archive -Path $pkgDst -DestinationPath $appZip
Step "App: $appZip"

# El instalador incluye la primera versión ya marcada como completa.
New-Item -ItemType File (Join-Path $appStage ".complete") | Out-Null
Copy-Item (Join-Path $repo "packaging\launcher.py") (Join-Path $stageDir "launcher.py")

# ── 3. Instalador (Inno Setup) ───────────────────────────────────────────────
$setupExe = Join-Path $outDir "ClassAssistant-Setup-$version.exe"
if ($SkipInstaller) {
    Step "Instalador: omitido (-SkipInstaller)"
} else {
    $iscc = Get-Command iscc -ErrorAction SilentlyContinue
    if (-not $iscc) {
        $candidates = @("$env:ProgramFiles(x86)\Inno Setup 6\ISCC.exe",
                        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
                        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")
        $isccPath = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $isccPath) { throw "No se encontró ISCC.exe. Instala Inno Setup 6 (choco install innosetup)." }
    } else { $isccPath = $iscc.Source }

    # El runtime se referencia por junction dentro del stage para no copiar 2 GB.
    $rtLink = Join-Path $stageDir "runtime"
    cmd /c mklink /J "$rtLink" "$runtimeDir" | Out-Null

    Step "Instalador: compilando con Inno Setup (LZMA de ~2 GB: tarda varios minutos)"
    & $isccPath "/DAppVersion=$version" "/DStageDir=$stageDir" "/O$outDir" (Join-Path $repo "packaging\installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "ISCC falló" }
    Step "Instalador: $setupExe"
}

# ── 4. manifest.json ─────────────────────────────────────────────────────────
Step "Manifest"
$manifest = [ordered]@{
    version         = $version
    runtime_version = $runtimeVersion
    app_zip         = "app-$version.zip"
    app_zip_sha256  = (Get-FileHash $appZip -Algorithm SHA256).Hash.ToLower()
}
if (Test-Path $setupExe) {
    $manifest.installer        = "ClassAssistant-Setup-$version.exe"
    $manifest.installer_sha256 = (Get-FileHash $setupExe -Algorithm SHA256).Hash.ToLower()
}
$manifestPath = Join-Path $outDir "manifest.json"
$manifest | ConvertTo-Json | Out-File -Encoding ascii $manifestPath
Get-Content $manifestPath

Step "Listo. Artefactos en $outDir"
