; Inno Setup script for Screen Replay. Built by installer\build.ps1 (passes /DAppVersion=...)
; The program writes its settings, clips, OBS and models next to the exe, so it is installed per user
; (no admin rights) into %LOCALAPPDATA%\Programs\Screen Replay by default; any writable folder can be chosen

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
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=no
PrivilegesRequired=lowest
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
en.GetObs=Download OBS Studio (about 240 MB) from its official GitHub. Without it the program cannot record
ru.GetObs=Скачать OBS Studio (около 240 МБ) с официального GitHub. Без неё программа не может записывать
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

[Registry]
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppExe}"" --tray"; Tasks: autostart

[Run]
; the program downloads OBS itself (same code as Settings > Advanced > Components); skipped if it is there
Filename: "{app}\{#AppExe}"; Parameters: "--install-obs --lang={language}"; StatusMsg: "{cm:GettingObs}"; Tasks: obs; Flags: waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; an update started by the program itself (updates.py) is silent and opens the new version at the end
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsSelfUpdate

[Code]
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
  if FileExists(Exe) then
    Exec(Exe, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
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
  Result := not RegKeyExists(HKEY_CURRENT_USER,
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
