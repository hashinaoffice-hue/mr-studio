; Windows installer (Inno Setup 6):  iscc packaging\installer.iss
#define AppName "MR Studio"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6F1C2B9E-4E5A-4B7C-9D61-2A8E3C0F7B11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=MR Studio
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=MR-Studio-Setup-{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
DiskSpanning=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
UninstallDisplayName={#AppName}
#if FileExists("icon.ico")
SetupIconFile=icon.ico
#endif

[Languages]
#if FileExists(CompilerPath + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#elif FileExists("Korean.isl")
Name: "korean"; MessagesFile: "Korean.isl"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\MR Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\MR Studio.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\MR Studio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MR Studio.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
