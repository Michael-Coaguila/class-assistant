; installer.iss — Instalador del Asistente de clase (Inno Setup 6).
;
; Instalación per-user (sin UAC) en {localappdata}\Programs\ClassAssistant:
;   runtime\           CPython embebido + site-packages (pesado, cambia poco)
;   app\{#AppVersion}\ código de la app (ligero; el updater añade versiones nuevas)
;   launcher.py        elige la versión más nueva completa y la arranca
;
; Compilar (los árboles runtime/ y app/ los prepara build_all.ps1):
;   iscc /DAppVersion=1.0.0 /DStageDir=C:\...\stage packaging\installer.iss

#ifndef AppVersion
  #error "Falta /DAppVersion=X.Y.Z"
#endif
#ifndef StageDir
  #error "Falta /DStageDir=<dir con runtime\, app\ y launcher.py>"
#endif

[Setup]
; GUID fijo: las versiones nuevas actualizan la instalación existente en vez de duplicarla.
AppId={{7E1D4C82-3B6A-4E0F-9C2D-A54F8E1B7C33}
AppName=Asistente de clase
AppVersion={#AppVersion}
AppPublisher=Michael C
DefaultDirName={localappdata}\Programs\ClassAssistant
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=ClassAssistant-Setup-{#AppVersion}
SetupIconFile={#SourcePath}\app.ico
UninstallDisplayIcon={app}\app.ico
; LZMA2 sólido: el runtime de ~2 GB comprime a una fracción.
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; El updater se encarga de cerrar la app antes de lanzar el setup; esto es solo
; una red de seguridad para instalaciones manuales con la app abierta.
CloseApplications=no

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Files]
Source: "{#StageDir}\runtime\*"; DestDir: "{app}\runtime"; \
    Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#StageDir}\app\*"; DestDir: "{app}\app"; \
    Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#StageDir}\launcher.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourcePath}\app.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Asistente de clase"; \
    Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\launcher.py"""; \
    WorkingDir: "{app}"; IconFilename: "{app}\app.ico"
Name: "{userdesktop}\Asistente de clase"; \
    Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\launcher.py"""; \
    WorkingDir: "{app}"; IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; \
    GroupDescription: "Accesos directos:"

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\launcher.py"""; \
    WorkingDir: "{app}"; Description: "Abrir el Asistente de clase"; \
    Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Versiones de la app instaladas por el updater después del setup (no las
; conoce el desinstalador) y cachés de Python.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\runtime"
; Los datos del usuario (%APPDATA%\ClassAssistant) se conservan a propósito.
