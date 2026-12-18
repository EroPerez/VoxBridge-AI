param([switch]$Test)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Push-Location $Root
try {
    if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
        throw 'Run this script from a Visual Studio Developer PowerShell (C++ workload and Windows SDK).'
    }
    New-Item -ItemType Directory -Force build | Out-Null
    $Inc = '/Inative/audio-core/include'
    $RouterInc = '/Iadapters/windows'
    $Common = @('/nologo', '/std:c++17', '/EHsc', '/W4', '/WX', '/utf-8', $Inc, $RouterInc)
    & cl.exe @Common native/audio-core/src/vox_audio.cpp adapters/windows/wasapi_bridge.cpp /Fe:build/voxbridge-wasapi.exe /Fo:build/ /link ole32.lib uuid.lib propsys.lib
    if ($LASTEXITCODE -ne 0) { throw 'WASAPI compilation failed' }
    & cl.exe @Common /LD native/audio-core/src/vox_audio.cpp adapters/windows/wasapi_bridge.cpp /Fe:build/voxbridge-wasapi.dll /Fo:build/ /link ole32.lib uuid.lib propsys.lib
    if ($LASTEXITCODE -ne 0) { throw 'WASAPI DLL compilation failed' }
    if ($Test) {
        & cl.exe @Common native/audio-core/src/vox_audio.cpp native/audio-core/tests/test_pcm_router.cpp /Fe:build/pcm-router-test.exe /Fo:build/
        if ($LASTEXITCODE -ne 0) { throw 'PCM test compilation failed' }
        & ./build/pcm-router-test.exe
        if ($LASTEXITCODE -ne 0) { throw 'PCM router tests failed' }
        & cl.exe @Common native/audio-core/src/vox_audio.cpp native/audio-core/tests/test_audio.cpp /Fe:build/audio-test.exe /Fo:build/
        if ($LASTEXITCODE -ne 0) { throw 'Core test compilation failed' }
        & ./build/audio-test.exe
        if ($LASTEXITCODE -ne 0) { throw 'Core tests failed' }
        & ./build/voxbridge-wasapi.exe --help
        if ($LASTEXITCODE -ne 0) { throw 'CLI help smoke test failed' }
    }
} finally { Pop-Location }
