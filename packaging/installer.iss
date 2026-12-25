; SPDX-License-Identifier: GPL-3.0-or-later
; Builds dist\PhonePad-Setup.exe:  ISCC /DVersion=1.2.3 packaging\installer.iss
[Setup]
AppId={{7B0E5E5C-3F0B-4B62-9E55-6D2B5A0C9A41}
AppName=PhonePad
AppVersion={#Version}
AppPublisher=NB6RULES
AppPublisherURL=https://github.com/NB6RULES/PhonePad
VersionInfoVersion={#Version}
DefaultDirName={localappdata}\Programs\PhonePad
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
CloseApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SourceDir=..
OutputDir=dist
OutputBaseFilename=PhonePad-Setup
SetupIconFile=app\phonepad.ico
UninstallDisplayIcon={app}\PhonePad.exe
UninstallDisplayName=PhonePad
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[InstallDelete]
; Parts of the previous version, and the copy the old zip installer made.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{localappdata}\PhonePad\app"

[Files]
Source: "dist\PhonePad\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\PhonePad"; Filename: "{app}\PhonePad.exe"
Name: "{userdesktop}\PhonePad"; Filename: "{app}\PhonePad.exe"

[Run]
Filename: "{app}\PhonePad.exe"; Description: "Open PhonePad"; Flags: nowait postinstall skipifsilent
Filename: "{app}\PhonePad.exe"; Parameters: "--updated"; Flags: nowait; Check: Relaunch

[Code]
function Relaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

{ PhonePad holds this mutex while it runs. After an update it needs a moment to close. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Waited: Integer;
begin
  Waited := 0;
  while CheckForMutexes('PhonePadRunning') and (Waited < 200) do begin
    Sleep(100);
    Waited := Waited + 1;
  end;
  if CheckForMutexes('PhonePadRunning') then
    Result := 'Close PhonePad, then run this again.'
  else
    Result := '';
end;
