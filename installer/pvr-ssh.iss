; Inno Setup — установщик «PVR SSH»
; Сборка: ISCC.exe /DMyAppVersion=1.0.55 installer\pvr-ssh.iss   (запускать на Windows)
#ifndef MyAppVersion
  #define MyAppVersion "1.0.55"
#endif
#define MyAppName "PVR SSH"
#define MyPublisher "PVR · ИП Раскатов П.В."
#define MyURL "https://github.com/raskapv-wq/pvr-ssh"
#define MyExe "PVR-SSH.exe"

[Setup]
AppId={{7C2D5A10-PVR0-SSH0-0001-RASKATOVPVR02}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyPublisher}
AppPublisherURL={#MyURL}
AppSupportURL={#MyURL}
AppUpdatesURL={#MyURL}/releases
AppContact=1@456200.ru
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyPublisher}
VersionInfoDescription=PVR SSH — установщик
DefaultDirName={autopf}\PVR SSH
DefaultGroupName=PVR SSH
DisableProgramGroupPage=yes
OutputDir=..\Output
OutputBaseFilename=PVR-SSH-Setup-{#MyAppVersion}
SetupIconFile=..\assets\app.ico
WizardImageFile=wizard_large.bmp
WizardSmallImageFile=wizard_small.bmp
LicenseFile=..\LICENSE.ru.txt
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyExe}
; ставится в профиль пользователя — обновления без запроса прав администратора
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительно:"; Flags: checkedonce

[Files]
; Содержимое сборки PyInstaller. Настройки пользователя (%APPDATA%\PVR-SSH) установщик НЕ трогает ни при обновлении, ни при удалении
Source: "..\dist\PVR-SSH\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\PVR SSH"; Filename: "{app}\{#MyExe}"
Name: "{group}\Удалить PVR SSH"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PVR SSH"; Filename: "{app}\{#MyExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyExe}"; Description: "Запустить PVR SSH"; Flags: nowait postinstall skipifsilent
; после тихого автообновления — сразу запустить новую версию
Filename: "{app}\{#MyExe}"; Flags: nowait skipifnotsilent
