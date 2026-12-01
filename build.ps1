param(
    [ValidateSet('all','onefile','portable')][string]$Mode = 'all',
    [switch]$SkipTests,
    [switch]$LocalWork
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8 = '1'
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Project .venv is missing.' }
$id = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
$base = if ($LocalWork) { Join-Path $PSScriptRoot '.tools/stage07-build' } else { [System.IO.Path]::GetTempPath() }
$work = Join-Path $base ('PCM7-' + $id)
if ($LocalWork) {
    New-Item -Path $base -ItemType Directory -Force | Out-Null
    foreach ($dir in @((Join-Path $PSScriptRoot '.tools'),$base)) {
        if ((Get-Item -LiteralPath $dir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unsafe build directory: $dir" }
    }
}
New-Item -Path $work -ItemType Directory | Out-Null
New-Item -Path (Join-Path $PSScriptRoot 'release') -ItemType Directory -Force | Out-Null
$logDir = Join-Path $PSScriptRoot ('docs/stage07-samples/build-' + $id)
New-Item -Path $logDir -ItemType Directory -Force | Out-Null
Write-Output "Scratch: $work; logs: $logDir"
function Run-Checked([string]$label, [string[]]$cli) {
    $log = Join-Path $logDir ($label + '.log')
    Write-Output "Running $label"
    $ErrorActionPreference = 'Continue'
    & $python @cli *> $log
    if ($LASTEXITCODE -ne 0) {
        Get-Content -LiteralPath $log -Tail 24
        throw "$label failed (exit $LASTEXITCODE). See $log"
    }
}
$previousPath = $env:PATH
$env:PATH = (Join-Path $env:SystemRoot 'System32') + ';' + $env:SystemRoot
try {
    Run-Checked 'environment' @('-m','scripts.check_env')
    Run-Checked 'dependency-consistency' @('-m','pip','check')
    if (-not $SkipTests) {
        $env:QT_QPA_PLATFORM='offscreen'
        Run-Checked 'pytest' @('-m','pytest','-q','--basetemp',(Join-Path $work 'pytest'),'--junitxml',(Join-Path $logDir 'pytest.xml'))
        $env:QT_QPA_PLATFORM='windows'
        Run-Checked 'pytest-native' @('-m','pytest','-q','tests/test_stage03_ui.py','tests/test_stage04.py','tests/test_stage06.py','--basetemp',(Join-Path $work 'native'),'--junitxml',(Join-Path $logDir 'native.xml'))
    }
    Run-Checked 'release-documents' @('-m','scripts.stage07_release','prepare',$work)
    $env:PCM_RELEASE_DOCUMENTS = Join-Path $work 'package-docs'
    foreach ($kind in @('portable','onefile')) {
        if ($Mode -ne 'all' -and $Mode -ne $kind) { continue }
        $spec = if ($kind -eq 'portable') { 'PhotoCropManager_Portable.spec' } else { 'PhotoCropManager_OneFile.spec' }
        Run-Checked "build-$kind" @('-m','PyInstaller','--noconfirm','--workpath',(Join-Path $work 'work'),'--distpath',(Join-Path $work 'dist'),$spec)
    }
    $dest = Join-Path $PSScriptRoot ('release/' + $id)
    Run-Checked 'stage' @('-m','scripts.stage07_release','stage',$work,$dest)
    Get-Content -LiteralPath (Join-Path $logDir 'stage.log')
    Write-Output "Release build: $dest"
} finally {
    $env:PATH = $previousPath
    Remove-Item Env:PCM_RELEASE_DOCUMENTS -ErrorAction SilentlyContinue
}

