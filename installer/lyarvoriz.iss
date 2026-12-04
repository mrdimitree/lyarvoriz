; Інсталятор Лярворіз. Збирається з release.py (iscc /DAppVersion=X.Y.Z /DSourceExe=шлях)
; Ставить для поточного користувача, без прав адміністратора: тільки так застосунок зможе
; сам замінити свій .exe під час автооновлення.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceExe
  #define SourceExe "..\Lyarvoriz.exe"
#endif
#define AppName "Лярворіз"
#define AppExe "Лярворіз.exe"

[Setup]
AppId={{6F1B7E52-3C0A-4D86-9B1E-7A2F5C48D9E1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=mrdimitree
AppPublisherURL=https://github.com/mrdimitree/lyarvoriz
DefaultDirName={localappdata}\Programs\Lyarvoriz
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=auto
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile=..\assets\icon.ico
OutputDir=..\build\installer
OutputBaseFilename=Lyarvoriz-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "ukrainian"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[Tasks]
Name: "desktopicon"; Description: "Ярлик на робочому столі"; Flags: unchecked
Name: "autostart"; Description: "Відкривати Лярворіз при вході в Windows"; Flags: unchecked

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "{#AppExe}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Lyarvoriz"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExe}"; Description: "Запустити Лярворіз"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; залишки автооновлення
Type: files; Name: "{app}\{#AppExe}.old"
Type: files; Name: "{app}\{#AppExe}.new"

[Code]
function DataDir: String;
begin
  Result := ExpandConstant('{userappdata}\ChannelCleaner');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(DataDir) and not UninstallSilent then
    if MsgBox('Видалити й дані Лярворіза: сесію входу в Telegram, ключі, журнал дій і правила?' + #13#10 + #13#10 +
              'Файл сесії дає повний доступ до вашого акаунта, тому на чужому комп''ютері краще видалити.' + #13#10 +
              'Якщо плануєте поставити програму знову, натисніть «Ні»: усе збережеться.',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(DataDir, True, True, True);
end;
