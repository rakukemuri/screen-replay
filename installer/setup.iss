; Inno Setup script for Screen Replay. Built by installer\build.ps1 (passes /DAppVersion=...)
; New installs go to Program Files (administrator rights) or, if chosen in the first window, to the user's own
; %LOCALAPPDATA%\Programs. A copy that is already installed keeps its place and mode (UsePreviousPrivileges).
; The program writes its settings, OBS and models next to the exe, so in Program Files users may change the program
; folder, but not the program itself (see icacls in [Run])

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "Screen Replay"
#define AppExe "Screen Replay.exe"
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"

[Setup]
AppId={{6B2F1C3E-8E4A-4D57-9A0B-5C1E2F7D9A41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Screen Replay
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=no
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
UninstallFilesDir={code:UninstallDir}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=ScreenReplay-Setup-{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
en.GetObs=Download OBS Studio (about 240 MB), required for recording
ru.GetObs=Скачать OBS Studio (около 240 МБ), без неё запись не работает
en.ObsTitle=OBS Studio is required
ru.ObsTitle=Нужна OBS Studio
en.ObsSub=Screen Replay cannot record without it
ru.ObsSub=Без неё Screen Replay не может записывать
en.ObsText=Screen Replay records the screen with OBS Studio. It is a separate free program by other authors with its own license (GNU GPL), so it is not included in this setup and is downloaded from its official GitHub.%n%nSetup can download it for you: keep the OBS Studio checkbox on one of the next pages. You can also do it later in the program, or install OBS yourself: clear the checkbox, and the program will show what to download and where to unpack it.%n%nAlready have OBS? Nothing happens to it. Screen Replay downloads its own copy into its own folder and uses only that one. Your OBS, its settings, scenes and recordings are not used or changed, and both can run at the same time.
ru.ObsText=Screen Replay записывает экран с помощью OBS Studio. Это отдельная бесплатная программа других авторов со своей лицензией (GNU GPL), поэтому она не входит в этот установщик и скачивается с официального GitHub.%n%nУстановщик может скачать её сам: оставьте галочку OBS Studio на одной из следующих страниц. Это можно сделать и позже в программе или установить OBS самостоятельно: снимите галочку, и программа покажет, что скачать и куда распаковать.%n%nУже пользуетесь OBS? С ней ничего не случится. Screen Replay скачивает отдельную копию в свою папку и работает только с ней. Ваша OBS, её настройки, сцены и записи не используются и не меняются, обе могут работать одновременно.
en.GettingObs=Downloading OBS Studio…
ru.GettingObs=Скачиваю OBS Studio…
en.AutoStart=Start with Windows (hidden in the tray)
ru.AutoStart=Запускать вместе с Windows (свёрнутой в трей)
en.RemoveData=Also delete the downloaded components (OBS, speech models), cache and settings?%n%nYour clips in the Recordings and Edited folders are kept.
ru.RemoveData=Удалить также скачанные компоненты (OBS, модели распознавания речи), кэш и настройки?%n%nВаши клипы в папках Recordings и Edited останутся.

[Tasks]
Name: "obs"; Description: "{cm:GetObs}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "{cm:AutoStart}"; Flags: unchecked; Check: FreshInstall

[Files]
Source: "build\dist\Screen Replay\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; defaults only: changes made in the program go to settings.json, which is never overwritten
Source: "..\config.toml"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; files of an older build that the new one does not have
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

; Everything the program does is started with runasoriginaluser: setup itself may run as administrator
[Run]
; S-1-5-32-545 Users, S-1-5-32-544 Administrators, S-1-5-18 SYSTEM
Filename: "{sys}\icacls.exe"; Parameters: """{app}"" /grant *S-1-5-32-545:(OI)(CI)M"; Flags: runhidden; Check: IsAdminInstallMode
Filename: "{sys}\icacls.exe"; Parameters: """{app}\_internal"" /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX"; Flags: runhidden; Check: IsAdminInstallMode
Filename: "{sys}\icacls.exe"; Parameters: """{app}\uninstall"" /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX"; Flags: runhidden; Check: IsAdminInstallMode
Filename: "{sys}\icacls.exe"; Parameters: """{app}\{#AppExe}"" /inheritance:r /grant:r *S-1-5-18:F *S-1-5-32-544:F *S-1-5-32-545:RX"; Flags: runhidden; Check: IsAdminInstallMode
Filename: "{app}\{#AppExe}"; Parameters: "--enable-autostart"; Tasks: autostart; Flags: runasoriginaluser
; the program downloads OBS itself (same code as Settings > Advanced > Components); skipped if it is there
Filename: "{app}\{#AppExe}"; Parameters: "--install-obs --lang={language}"; StatusMsg: "{cm:GettingObs}"; Tasks: obs; Flags: waituntilterminated runasoriginaluser
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent runasoriginaluser
; an update started by the program itself (updates.py) is silent and opens the new version at the end
Filename: "{app}\{#AppExe}"; Flags: nowait runasoriginaluser; Check: IsSelfUpdate

[Code]
var
  ObsPage: TWizardPage;

{ Explains why OBS is needed, why it is downloaded separately and that the user's own OBS is not involved }
procedure InitializeWizard();
var
  Txt: TRichEditViewer;
begin
  ObsPage := CreateCustomPage(wpSelectDir, CustomMessage('ObsTitle'), CustomMessage('ObsSub'));
  { not a plain label: with UTF-8 as the system code page (65001) Russian words of a label were broken in the middle }
  Txt := TRichEditViewer.Create(ObsPage);
  Txt.Parent := ObsPage.Surface;
  Txt.SetBounds(0, 0, ObsPage.SurfaceWidth, ObsPage.SurfaceHeight);
  Txt.BorderStyle := bsNone;
  Txt.Color := ObsPage.Surface.Color;
  Txt.ReadOnly := True;
  Txt.TabStop := False;
  Txt.ScrollBars := ssVertical;
  Txt.Text := CustomMessage('ObsText');
end;

{ Not needed when the program folder already has its OBS (an update by hand) }
function ShouldSkipPage(PageID: Integer): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if PageID <> ObsPage.ID then
    Exit;
  if FindFirst(AddBackslash(WizardDirValue) + 'OBS-Studio-*', FindRec) then
  begin
    try
      repeat
        if FileExists(AddBackslash(WizardDirValue) + FindRec.Name + '\bin\64bit\obs64.exe') then
          Result := True;
      until Result or not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

{ In Program Files the uninstaller gets a folder of its own, which users cannot change }
function UninstallDir(Param: String): String;
begin
  Result := ExpandConstant('{app}');
  if IsAdminInstallMode then
    Result := Result + '\uninstall';
end;

function IsSelfUpdate(): Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:relaunch|0}') = '1');
end;

{ The running program hides to the tray, so a window close would not end it: "--quit" asks it to exit
  the normal way (OBS is closed too) and waits until it is gone }
procedure QuitRunningCopy();
var
  Code: Integer;
  Exe: String;
begin
  Exe := ExpandConstant('{app}\{#AppExe}');
  if not FileExists(Exe) then
    Exit;
  if IsUninstaller then
    Exec(Exe, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code)
  else
    ExecAsOriginalUser(Exe, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  QuitRunningCopy();
  Result := '';
end;

{ The setup remembers the tasks of the last time: an update would turn the start with Windows on again after it was
  switched off in the program. Later it is only changed there }
function FreshInstall(): Boolean;
begin
  Result := not RegKeyExists(HKEY_AUTO,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6B2F1C3E-8E4A-4D57-9A0B-5C1E2F7D9A41}_is1');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  FindRec: TFindRec;
  App: String;
begin
  if CurUninstallStep = usUninstall then  { the user has confirmed: a cancelled uninstall must not close the program }
  begin
    QuitRunningCopy();
    { the program itself may have added the startup entry }
    RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', '{#AppName}');
    App := ExpandConstant('{app}');
    if (not UninstallSilent) and (MsgBox(CustomMessage('RemoveData'), mbConfirmation, MB_YESNO) = IDYES) then
    begin
      if FindFirst(App + '\OBS-Studio-*', FindRec) then
      begin
        try
          repeat
            if FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
              DelTree(App + '\' + FindRec.Name, True, True, True);
          until not FindNext(FindRec);
        finally
          FindClose(FindRec);
        end;
      end;
      DelTree(App + '\models', True, True, True);
      DelTree(App + '\runtime', True, True, True);
      DelTree(App + '\cache', True, True, True);
      DelTree(App + '\logs', True, True, True);
      DeleteFile(App + '\settings.json');
      DeleteFile(App + '\settings.json.bak');
      DeleteFile(App + '\settings.json.broken');
    end;
  end;
end;
