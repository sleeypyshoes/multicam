; Inno Setup script for the Windows installer. Built by scripts/build-windows.py:
;   ISCC /DAppVersion=0.9.0 packaging\multicam.iss
; Per-user install (no admin), so the app can update itself: the updater runs a newer Setup
; with /VERYSILENT /SUPPRESSMSGBOXES /CLOSEAPPLICATIONS. Settings live in %USERPROFILE%\.multicam
; and are never removed, not even by the uninstaller.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Multicam Viewer"
#define AppExe "Multicam Viewer.exe"
; the same as APP_ID in multicam/window.py, so the window groups with the shortcuts on the taskbar
#define AppUserModelID "MulticamViewer.App"

[Setup]
AppId={{6B0F3C1E-7A52-4D0B-9F3A-6C1D2E8B4A90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Multicam Viewer (open source)
AppPublisherURL=https://github.com/sleeypyshoes/multicam
AppSupportURL=https://github.com/sleeypyshoes/multicam/issues
AppUpdatesURL=https://github.com/sleeypyshoes/multicam/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DisableDirPage=yes
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=MulticamViewer-Setup-{#AppVersion}
SetupIconFile=..\build\multicam.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; files of the previous version that the new one doesn't have
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Multicam Viewer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon

[Run]
; Not skipped when silent: after an update from inside the app, this starts the new version.
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall

[Code]
const
  AppMutex = 'MulticamViewerRunning';

{ Wait for a running Multicam (it holds AppMutex) to quit. After an update from inside the app it
  is closing its window as this starts. Returns False if the user gave up. }
function WaitForApp(Seconds: Integer; Silent: Boolean): Boolean;
var
  I: Integer;
begin
  Result := True;
  while CheckForMutexes(AppMutex) do
  begin
    I := 0;
    while CheckForMutexes(AppMutex) and (I < Seconds * 2) do
    begin
      Sleep(500);
      I := I + 1;
    end;
    if CheckForMutexes(AppMutex) then
    begin
      if Silent then
        Exit;   { /CLOSEAPPLICATIONS closes it }
      if MsgBox('Multicam Viewer is still running. Close it, then press OK.', mbInformation, MB_OKCANCEL) = IDCANCEL then
      begin
        Result := False;
        Exit;
      end;
    end;
  end;
end;

function InitializeSetup(): Boolean;
begin
  Result := WaitForApp(60, WizardSilent);
end;

function InitializeUninstall(): Boolean;
begin
  Result := WaitForApp(10, UninstallSilent);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('Your cameras and settings are kept in ' + ExpandConstant('{%USERPROFILE}') + '\.multicam, in case you install Multicam again. Delete that folder to remove them too.', mbInformation, MB_OK);
end;
