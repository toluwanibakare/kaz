; Inno Setup script for the KAZ AI installer. Built by scripts\build_windows.ps1 -Installer after the program folder.
; Installs for the current user (no admin prompt) into %LOCALAPPDATA%\Programs\KAZ AI. KAZ's data stays in
; %LOCALAPPDATA%\KAZ AI and %APPDATA%\KAZ AI; the uninstaller asks before deleting it.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{83347B0E-BEEB-4649-B67B-D27C9D261D76}
AppName=KAZ AI
AppVersion={#AppVersion}
AppPublisher=TMB
DefaultDirName={autopf}\KAZ AI
DefaultGroupName=KAZ AI
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=KAZ-AI-Setup-{#AppVersion}
SetupIconFile=..\app\desktop\assets\kaz.ico
UninstallDisplayIcon={app}\KAZ.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "startup"; Description: "Start KAZ when I sign in to Windows"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\KAZ AI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\KAZ AI"; Filename: "{app}\KAZ.exe"
Name: "{autodesktop}\KAZ AI"; Filename: "{app}\KAZ.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "KAZ AI"; \
  ValueData: """{app}\KAZ.exe"""; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\KAZ.exe"; Description: "Start KAZ now"; Flags: postinstall nowait skipifsilent

[Code]
procedure StopKaz(Dir: String);
var
  Code: Integer;
begin
  { A running KAZ holds its files open: ask it to quit over its control pipe, wait until every KAZ.exe has exited
    (shutting down can take several seconds), and end any that are still there after 20 s, with their HUD. }
  if FileExists(Dir + '\kaz-ai.exe') then
  begin
    Exec(Dir + '\kaz-ai.exe', 'stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Exec('powershell.exe', '-NoProfile -Command "Wait-Process -Name KAZ -Timeout 20 -ErrorAction SilentlyContinue"',
         '', SW_HIDE, ewWaitUntilTerminated, Code);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM KAZ.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopKaz(ExpandConstant('{app}'));
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopKaz(ExpandConstant('{app}'));
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and
     (SuppressibleMsgBox('Also delete your KAZ data (memory, journals, settings and logs)?' + #13#10 +
       'Choose No to keep it for a later install. Saved API keys stay in Windows Credential Manager.',
       mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES) then
  begin
    DelTree(ExpandConstant('{localappdata}\KAZ AI'), True, True, True);
    DelTree(ExpandConstant('{userappdata}\KAZ AI'), True, True, True);
  end;
end;
