# One-line source installer for Windows:
#   irm https://raw.githubusercontent.com/EroPerez/VoxBridge-AI/main/scripts/install.ps1 | iex
# With options:
#   & ([scriptblock]::Create((irm <same URL>))) -SystemDeps -Models
# Fetches the source and hands over to install-windows.ps1. Rerun to update.
# Throws instead of calling exit, which would close the caller's console.
[CmdletBinding()]
param(
    [string]$Dir,
    [string]$Ref,
    [switch]$SystemDeps,
    [switch]$Models,
    [switch]$Pronunciation,
    [switch]$VoiceVault,
    [switch]$Clone,
    [switch]$Cloud,
    [switch]$Signaling,
    [switch]$NoDependencies,
    [string]$Python
)

function Install-VoxBridge {
    param([hashtable]$Options)
    $ErrorActionPreference = 'Stop'
    if ($env:OS -ne 'Windows_NT') { throw 'This installer requires Windows. On Linux/macOS use install.sh.' }
    $dir = if ($Options.Dir) { $Options.Dir } elseif ($env:VOXBRIDGE_DIR) { $env:VOXBRIDGE_DIR } else { Join-Path $HOME 'VoxBridge-AI' }
    $ref = if ($Options.Ref) { $Options.Ref } elseif ($env:VOXBRIDGE_REF) { $env:VOXBRIDGE_REF } else { 'main' }
    $repo = if ($env:VOXBRIDGE_REPO) { $env:VOXBRIDGE_REPO } else { 'https://github.com/EroPerez/VoxBridge-AI.git' }
    if ($ref.StartsWith('-')) { throw "Invalid ref: $ref" }

    if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) {
        if (-not $Options.SystemDeps) { throw 'Install Git first, or rerun with -SystemDeps.' }
        winget install --id Git.Git --exact --source winget --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -ne 0) { throw 'Git installation failed.' }
        $env:Path = "$env:Path;$([Environment]::GetEnvironmentVariable('Path','Machine'))"
    }
    function Invoke-Git {
        & git.exe @args
        if ($LASTEXITCODE -ne 0) { throw "git failed: $args (a private repository needs git credentials)" }
    }

    if (Test-Path (Join-Path $dir '.git')) {
        if ((Invoke-Git -C $dir config --get remote.origin.url) -ne $repo) { throw "$dir is a checkout of another repository." }
        if (Invoke-Git -C $dir status --porcelain --untracked-files=no) { throw "$dir has local changes; commit or stash them, or use -Dir." }
    } else {
        if ((Test-Path $dir) -and (Get-ChildItem -Force $dir)) { throw "$dir exists and is not empty." }
        Invoke-Git init -q $dir
        Invoke-Git -C $dir remote add origin $repo
    }
    Write-Output "Fetching $ref into $dir"
    Invoke-Git -C $dir fetch -q --depth 1 origin $ref
    Invoke-Git -C $dir checkout -q --detach FETCH_HEAD

    $flags = @()
    foreach ($name in 'SystemDeps','Models','Pronunciation','VoiceVault','Clone','Cloud','Signaling','NoDependencies') {
        if ($Options[$name]) { $flags += "-$name" }
    }
    if ($Options.Python) { $flags += '-Python', $Options.Python }
    # A child process: the execution policy bypass applies to this installer run only.
    $shell = (Get-Process -Id $PID).Path
    & $shell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'scripts\install-windows.ps1') @flags
    if ($LASTEXITCODE -ne 0) { throw "Installation failed with exit code $LASTEXITCODE" }
}

Install-VoxBridge -Options @{
    Dir = $Dir; Ref = $Ref; Python = $Python
    SystemDeps = $SystemDeps; Models = $Models; Pronunciation = $Pronunciation
    VoiceVault = $VoiceVault; Clone = $Clone; Cloud = $Cloud
    Signaling = $Signaling; NoDependencies = $NoDependencies
}
