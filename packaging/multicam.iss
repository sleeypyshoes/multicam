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

[Files]
Source: "..\dist\Multicam Viewer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon

[Run]
; Not skipped when silent: after an update from inside the app, this starts the new version.
; /NOLAUNCH=1 (the build's install test) leaves it closed.
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall; Check: ShouldLaunch

[UninstallRun]
; Takes this copy out of the list the suite's other apps look in (multicam/suite.py)
Filename: "{app}\{#AppExe}"; Parameters: "--uninstalled"; Flags: runhidden; RunOnceId: "Uninstalled"

[Code]
const
  AppMutex = 'MulticamViewerRunning';

var
  { the previous version's files, moved aside until the new ones are in (see PrepareToInstall) }
  OldFiles: String;
  Installed: Boolean;

function ShouldLaunch(): Boolean;
begin
  Result := ExpandConstant('{param:NOLAUNCH|0}') <> '1';
end;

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

{ Move the previous version's _internal folder aside. Windows refuses while any copy of the app is
  still running (its DLLs are in there), so this is also the test that the app has really gone:
  v0.9.8's update deleted the old files first, then found the exe still in use and stopped halfway,
  leaving an app that couldn't start. Now nothing is touched until the old app is gone: ask it to
  close, then end it, and if it still won't go, stop here with everything as it was. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Internal: String;
  I, Code: Integer;
begin
  Result := '';
  Internal := ExpandConstant('{app}\_internal');
  OldFiles := Internal + '.old';
  if not DirExists(Internal) then
    Exit;
  if DirExists(OldFiles) then
    DelTree(OldFiles, True, True, True);
  for I := 0 to 119 do
  begin
    if RenameFile(Internal, OldFiles) then
    begin
      Log('Moved the previous version aside to ' + OldFiles);
      Exit;
    end;
    if I = 0 then
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM "{#AppExe}"', '', SW_HIDE, ewWaitUntilTerminated, Code);
    if I = 60 then
    begin
      Log('The app is still running after 30 seconds: ending it');
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM "{#AppExe}"', '', SW_HIDE, ewWaitUntilTerminated, Code);
    end;
    Sleep(500);
  end;
  OldFiles := '';
  Result := 'Multicam Viewer is still running, or another program is using its files. Restart the PC, then run this installer again. Nothing was changed.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and FileExists(ExpandConstant('{app}\_internal\multicam\web\index.html')) then
  begin
    Installed := True;
    if (OldFiles <> '') and DirExists(OldFiles) then
      DelTree(OldFiles, True, True, True);
  end;
end;

{ Stopped partway: put the previous version back so it still starts }
procedure DeinitializeSetup();
var
  Internal: String;
begin
  if Installed or (OldFiles = '') or not DirExists(OldFiles) then
    Exit;
  Internal := ExpandConstant('{app}\_internal');
  Log('Setup did not finish: putting the previous version back');
  if DirExists(Internal) then
    DelTree(Internal, True, True, True);
  RenameFile(OldFiles, Internal);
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
