[CmdletBinding()]
param(
    [switch]$SystemDeps,
    [switch]$Models,
    [switch]$Pronunciation,
    [switch]$VoiceVault,
    [switch]$Clone,
    [switch]$Cloud,
    [switch]$Signaling,
    [switch]$NoDependencies,
    [string]$Python,
    [switch]$Help
)
$ErrorActionPreference = 'Stop'
if ($Help) {
    Write-Output @'
Usage: .\scripts\install-windows.ps1 [-SystemDeps] [-Models] [-Pronunciation]
       [-VoiceVault] [-Clone] [-Cloud] [-Signaling] [-NoDependencies] [-Python PATH]
-SystemDeps      Explicitly install Python 3.12, FFmpeg and Visual Studio C++ Build Tools via winget.
-Models          Download/verify local model weights and run model smoke.
-Clone           Install the local voice-cloning engine (NeuTTS Mini 1, ligero).
-NoDependencies  Compile and create launcher only, no pip/model downloads.
After installation: .\VoxBridge.cmd
'@
    return
}
if ($env:OS -ne 'Windows_NT') { throw 'This installer requires Windows.' }
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
function Invoke-Checked {
    param([string]$Program,[string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}
function Find-CompatiblePython {
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        foreach ($version in @('-3.12','-3.11')) {
            $candidate = & py.exe $version -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $candidate) { return $candidate.Trim() }
        }
    }
    foreach ($name in @('python3.12.exe','python3.11.exe','python.exe')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command -and $command.CommandType -eq 'Application') {
            # Avoid Microsoft Store execution aliases when Python is not installed.
            if ($command.Source -like '*\Microsoft\WindowsApps\*') { continue }
            & $command.Source -c 'import sys,venv; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] in ((3,11),(3,12)) else 1)' 2>$null
            if ($LASTEXITCODE -eq 0) { return $command.Source }
        }
    }
    return $null
}
if (-not $Python) { $Python = Find-CompatiblePython }
if ($SystemDeps) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { throw 'Install App Installer / winget, or install dependencies manually.' }
    if (-not $Python) {
        Invoke-Checked winget @('install','--id','Python.Python.3.12','--exact','--source','winget','--accept-package-agreements','--accept-source-agreements')
    }
    if (-not (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue)) {
        Invoke-Checked winget @('install','--id','Gyan.FFmpeg','--exact','--source','winget','--accept-package-agreements','--accept-source-agreements')
    }
    if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
        $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
        $found = if (Test-Path $vswhere) { & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath }
        if (-not $found) {
            Invoke-Checked winget @('install','--id','Microsoft.VisualStudio.2022.BuildTools','--exact','--source','winget','--accept-package-agreements','--accept-source-agreements','--override','--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended')
        }
    }
    # Refresh the current process PATH after winget installs.
    $machinePath = [Environment]::GetEnvironmentVariable('Path','Machine')
    $userPath = [Environment]::GetEnvironmentVariable('Path','User')
    $env:Path = "$env:Path;$machinePath;$userPath"
}
if (-not (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue)) { throw 'FFmpeg not found. Run with -SystemDeps or install FFmpeg and restart PowerShell.' }
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path $vswhere)) { throw 'Visual Studio C++ Build Tools and Windows SDK required.' }
    $install = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $install) { throw 'Visual Studio C++ workload not found.' }
    Import-Module (Join-Path $install 'Common7\Tools\Microsoft.VisualStudio.DevShell.dll')
    Enter-VsDevShell -VsInstallPath $install -SkipAutomaticLocation -DevCmdArguments '-arch=x64'
}
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) { throw 'Failed to initialize the MSVC compiler environment.' }
if (-not $Python) { $Python = Find-CompatiblePython }
if (-not $Python) { throw 'CPython 3.12/3.11 not found. Run with -SystemDeps, restart PowerShell, or specify -Python. Python 3.13+ is unsupported.' }
Invoke-Checked $Python @('-c','import sys,venv; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] in ((3,11),(3,12)) else 1)')
$flags = @()
if ($Models) { $flags += '--models' }
if ($Pronunciation) { $flags += '--pronunciation' }
if ($VoiceVault) { $flags += '--voice-vault' }
if ($Clone) { $flags += '--clone' }
if ($Cloud) { $flags += '--cloud' }
if ($Signaling) { $flags += '--signaling' }
if ($NoDependencies) { $flags += '--no-dependencies' }
Invoke-Checked $Python (@((Join-Path $Root 'scripts\install_desktop.py')) + $flags)
Write-Output "Start: $Root\VoxBridge.cmd"
Write-Output 'Install two independent trusted virtual audio cables separately, then configure the call application. See docs/windows-audio.md.'
