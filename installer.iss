; Inno Setup script for the Windows installer.
; Built by build_windows.bat (after PyInstaller has filled dist\mouseshare).

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8F3C2A51-6D4B-4E1A-9B7C-2F5E8D1A0C34}
AppName=mouseshare
AppVersion={#AppVersion}
AppVerName=mouseshare {#AppVersion}
AppPublisher=mouseshare
DefaultDirName={autopf}\mouseshare
DefaultGroupName=mouseshare
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=mouseshare-{#AppVersion}-windows-setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\mouseshare.exe
UninstallDisplayName=mouseshare
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Admin is needed for Program Files and the firewall rule.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Languages]
Name: "dutch"; MessagesFile: "compiler:Languages\Dutch.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
dutch.AdminMode=Ook vensters met beheerrechten bedienen (Taakbeheer, installaties)
english.AdminMode=Also control windows with administrator rights (Task Manager, installers)
dutch.Options=Opties:
english.Options=Options:

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
; mouseshare runs elevated through a scheduled task, without a UAC prompt each time (see elevate.py).
Name: "adminmode"; Description: "{cm:AdminMode}"; GroupDescription: "{cm:Options}"

[Files]
Source: "dist\mouseshare\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\mouseshare"; Filename: "{app}\mouseshare.exe"
Name: "{autodesktop}\mouseshare"; Filename: "{app}\mouseshare.exe"; Tasks: desktopicon

[Run]
; Let the other computer connect (only mouseshare.exe, only incoming).
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""mouseshare"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""mouseshare"" dir=in action=allow program=""{app}\mouseshare.exe"" enable=yes profile=private,domain,public"; Flags: runhidden; StatusMsg: "Firewall instellen..."
Filename: "{app}\mouseshare.exe"; Parameters: "--install-task"; Flags: runhidden waituntilterminated; Tasks: adminmode; StatusMsg: "Beheerrechten instellen..."
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN mouseshare /F"; Flags: runhidden; Tasks: not adminmode
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN mouseshare-logon /F"; Flags: runhidden; Tasks: not adminmode
Filename: "{app}\mouseshare.exe"; Description: "{cm:LaunchProgram,mouseshare}"; Flags: nowait postinstall skipifsilent runasoriginaluser
; After an update from within the app (silent install): start the new version again.
Filename: "{app}\mouseshare.exe"; Parameters: "--resume"; Flags: nowait runasoriginaluser; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""mouseshare"""; Flags: runhidden; RunOnceId: "RemoveFirewallRule"
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im mouseshare.exe"; Flags: runhidden; RunOnceId: "StopApp"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN mouseshare /F"; Flags: runhidden; RunOnceId: "RemoveAdminTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN mouseshare-logon /F"; Flags: runhidden; RunOnceId: "RemoveLogonTask"

[Registry]
; The app itself writes this value when you tick "start at login"; remove it on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "mouseshare"; Flags: uninsdeletevalue

[Code]
// Stop a running mouseshare first. It may run with administrator rights (the
// task at login) or only in the system tray, and then Windows cannot close it
// for us: setup said it was still open while you saw nothing.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  R: Integer;
begin
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN mouseshare', '', SW_HIDE, ewWaitUntilTerminated, R);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN mouseshare-logon', '', SW_HIDE, ewWaitUntilTerminated, R);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /t /im mouseshare.exe', '', SW_HIDE, ewWaitUntilTerminated, R);
  Sleep(800);
  Result := '';
end;
