#ifndef AppVersion
  #define AppVersion "0.3.0"
#endif
#ifndef AppSuffix
  #define AppSuffix ""
#endif
#ifndef AppArch
  #define AppArch "x64"
#endif
[Setup]
AppId=VoxBridgeAI.Desktop
AppName=VoxBridge AI
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\VoxBridge
DefaultGroupName=VoxBridge
PrivilegesRequired=lowest
#if AppArch == "arm64"
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
#else
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif
OutputDir=..\..\release-assets
OutputBaseFilename=voxbridge-setup-{#AppVersion}-windows-{#AppArch}{#AppSuffix}
SetupIconFile=..\icons\voxbridge.ico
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
