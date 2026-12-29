; Windows installer for the projection engine (Inno Setup 6).
; Build dist\windows first:  python installer\build.py windows
; then:                      iscc /DAppVersion=0.9.0 installer\projector.iss
;
; Installs for the current user only (no administrator rights needed) into
; %LOCALAPPDATA%\Programs\Church Projector. Everything it needs is inside that folder,
; including its own copy of Python, so nothing else on the PC is changed.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F3B8C1E-2A44-4C59-9E1B-7D0A5C2F9B13}
AppName=Church Projector
AppVersion={#AppVersion}
AppPublisher=Church Projector contributors
DefaultDirName={localappdata}\Programs\Church Projector
DefaultGroupName=Church Projector
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ChurchProjector-Setup-{#AppVersion}
Compression=lzma2/fast
SolidCompression=no
WizardStyle=modern
UninstallDisplayName=Church Projector
; the service may be running from this folder: ask the operator to close it
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut to start a service"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\windows\*"; DestDir: "{app}"; Excludes: "scripts\windows\settings.bat"; Flags: recursesubdirs createallsubdirs ignoreversion
; the church's settings: written once, never replaced by a newer installer, kept on uninstall
Source: "..\dist\windows\scripts\windows\settings.bat"; DestDir: "{app}\scripts\windows"; Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{group}\Start service"; Filename: "{app}\scripts\windows\3 - start service.bat"; WorkingDir: "{app}\engine"
Name: "{group}\Start service and record (with consent)"; Filename: "{app}\scripts\windows\3b - start service and record (with consent).bat"; WorkingDir: "{app}\engine"
Name: "{group}\Check before service"; Filename: "{app}\scripts\windows\2 - check before service.bat"; WorkingDir: "{app}\engine"
Name: "{group}\After-service report"; Filename: "{app}\scripts\windows\4 - after service report.bat"; WorkingDir: "{app}\engine"
Name: "{group}\Manual slides only (no listening)"; Filename: "{app}\scripts\windows\manual slides only (no listening).bat"; WorkingDir: "{app}\engine"
Name: "{group}\Update (between services)"; Filename: "{app}\scripts\windows\5 - update (between services).bat"; WorkingDir: "{app}\engine"
Name: "{group}\Settings"; Filename: "notepad.exe"; Parameters: """{app}\scripts\windows\settings.bat"""
Name: "{group}\Church Projector folder"; Filename: "{app}"
Name: "{autodesktop}\Church Projector - start service"; Filename: "{app}\scripts\windows\3 - start service.bat"; WorkingDir: "{app}\engine"; Tasks: desktopicon

[Run]
Filename: "notepad.exe"; Parameters: """{app}\scripts\windows\settings.bat"""; Description: "Open the settings (audio input, channel, CCLI number)"; Flags: postinstall skipifsilent nowait
Filename: "{app}\scripts\windows\2 - check before service.bat"; Description: "Check this PC now"; Flags: postinstall skipifsilent shellexec unchecked

[UninstallDelete]
; program files only; data\ (songs you imported, logs, recordings, saved state) stays
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\engine\projector\__pycache__"
