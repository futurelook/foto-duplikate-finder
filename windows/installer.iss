; Installer für Windows (Inno Setup 6). Aufruf: ISCC /DVersion=1.6 windows\installer.iss
#ifndef Version
  #error Version fehlt
#endif
#define Name "Foto-Duplikate-Finder"

[Setup]
AppId={{7C1E5B52-6B0F-4B7E-9B53-2F0C6B1D8A41}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Name} {#Version}
AppPublisher=futurelook
AppPublisherURL=https://github.com/futurelook/foto-duplikate-finder
; nur für den angemeldeten Benutzer, daher ohne Administratorrechte
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#Name}
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SourceDir=..
OutputDir=dist
OutputBaseFilename=Foto-Duplikate-Finder-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#Name}.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Reste einer älteren Version entfernen
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\{#Name}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#Name}.exe"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#Name}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Name}.exe"; Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Ordner: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Ordner := ExpandConstant('{localappdata}\FotoDuplikateFinder');
    if DirExists(Ordner) and (SuppressibleMsgBox(
        'Sollen auch die Einstellungen und das Suchgedächtnis gelöscht werden?' + #13#10#13#10 +
        'Deine Fotos und Videos bleiben in jedem Fall unberührt.',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES) then
      DelTree(Ordner, True, True, True);
  end;
end;
