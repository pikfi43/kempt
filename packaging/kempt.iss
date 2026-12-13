; Kempt per-user Windows Installer (Inno Setup 6)
; Installs without administrator privileges into %LOCALAPPDATA%\Programs\Kempt

#define MyAppName "Kempt"
; MyAppVersion is passed by build_release.ps1 (/DMyAppVersion=...) from pyproject.toml.
#ifndef MyAppVersion
  #error MyAppVersion is not defined. Build the installer via packaging\build_release.ps1.
#endif
#define MyAppPublisher "Vesper"
#define MyAppExeName "Kempt.exe"

[Setup]
AppId={{8D6B5E3F-2F7D-4D9C-B1F2-9A6E7B4C1D01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=Kempt-Setup-{#MyAppVersion}-x64
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\Kempt\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /TN ""\Kempt\personal-sort"" /F"; Flags: runhidden; RunOnceId: "RemoveKemptTask"

[UninstallDelete]
Type: files; Name: "{userstartup}\Kempt.lnk"
