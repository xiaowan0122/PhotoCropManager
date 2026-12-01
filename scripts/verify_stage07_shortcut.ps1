param([Parameter(Mandatory=$true)][string]$Candidate)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Candidate).ProviderPath
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('PCM7 快捷方式 ' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$shell = New-Object -ComObject WScript.Shell
$artifacts = @(Get-ChildItem -LiteralPath $root -File -Filter '*OneFile*.exe') +
             @(Get-ChildItem -LiteralPath $root -Directory -Filter '*Portable*' | ForEach-Object {
                 Get-Item -LiteralPath (Join-Path $_.FullName 'PhotoCropManager.exe')
             })
if ($artifacts.Count -ne 2) { throw 'Expected two release candidates.' }
foreach ($e in $artifacts) {
    $smoke = Join-Path $tmp ($e.BaseName + '.json')
    $config = Join-Path $tmp ($e.BaseName + ' 用户')
    $link = Join-Path $tmp ($e.BaseName + '.lnk')
    $s = $shell.CreateShortcut($link)
    $s.TargetPath = $e.FullName
    $s.WorkingDirectory = $tmp
    $s.Arguments = '--smoke-test --config-dir "' + $config + '" --smoke-report "' + $smoke + '"'
    $s.Save()
    Invoke-Item -LiteralPath $link
    $until = (Get-Date).AddSeconds(45)
    while (!(Test-Path -LiteralPath $smoke) -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 120 }
    if (!(Test-Path -LiteralPath $smoke)) { throw ('Shortcut did not start '+$e.Name) }
    $info = Get-Content -LiteralPath $smoke -Raw | ConvertFrom-Json
    if (-not ($info.exposed -and $info.frozen -and $info.qt -eq 'windows')) { throw 'Shortcut diagnostic failed' }
    "$($e.Name) : Windows shell shortcut passed"
}

