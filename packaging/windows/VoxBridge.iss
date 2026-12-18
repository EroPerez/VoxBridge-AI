#ifndef AppVersion
  #define AppVersion "0.3.0"
#endif
[Setup]
AppId=VoxBridgeAI.Desktop
AppName=VoxBridge AI
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\VoxBridge
DefaultGroupName=VoxBridge
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\release-assets
OutputBaseFilename=VoxBridge-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\VoxBridge.exe
[Files]
Source: "..\..\dist\VoxBridge\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\VoxBridge"; Filename: "{app}\VoxBridge.exe"; WorkingDir: "{app}"
Name: "{group}\Uninstall VoxBridge"; Filename: "{uninstallexe}"
[Run]
Filename: "{app}\VoxBridge.exe"; Description: "Launch VoxBridge"; Flags: nowait postinstall skipifsilent
