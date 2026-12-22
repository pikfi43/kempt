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

[Code]
// The scheduled task and the sign-in shortcut may belong to another copy of Kempt
// (portable or custom profile): remove them only when they start this installation.
procedure RemoveOwnedIntegrations;
var
  ResultCode: Integer;
  Home, XmlFile, LinkFile: String;
  Xml: AnsiString;
  Shell, Link: Variant;
begin
  Home := Lowercase(ExpandConstant('{app}\'));
  XmlFile := ExpandConstant('{tmp}\kempt-task.xml');
  if Exec(ExpandConstant('{cmd}'), '/C schtasks /Query /TN "\Kempt\personal-sort" /XML > "' + XmlFile + '"',
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0) then
    if LoadStringFromFile(XmlFile, Xml) and (Pos(Home, Lowercase(String(Xml))) > 0) then
      Exec('schtasks.exe', '/Delete /TN "\Kempt\personal-sort" /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  LinkFile := ExpandConstant('{userstartup}\Kempt.lnk');
  if FileExists(LinkFile) then
  begin
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(LinkFile);
    if Pos(Home, Lowercase(String(Link.TargetPath))) = 1 then
      DeleteFile(LinkFile);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveOwnedIntegrations;
end;
