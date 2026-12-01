$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$expected = [IO.Path]::GetFullPath((Join-Path $root '.tools/stage07-build'))
if (-not (Test-Path -LiteralPath $expected)) { Write-Output 'No project-local build scratch.'; exit 0 }
foreach ($folder in @($root,(Join-Path $root '.tools'),$expected)) {
    $item = Get-Item -LiteralPath $folder -Force
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Unsafe build path: $folder" }
}
if ((Resolve-Path -LiteralPath $expected).ProviderPath -ne $expected) { throw 'Unexpected build path.' }
$pending = [System.Collections.Generic.Stack[string]]::new()
$pending.Push($expected)
while ($pending.Count -gt 0) {
    foreach ($item in Get-ChildItem -LiteralPath ($pending.Pop()) -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point in build tree; no files removed.' }
        if ($item.PSIsContainer) { $pending.Push($item.FullName) }
    }
}
Remove-Item -LiteralPath $expected -Recurse -Force
Write-Output 'Project-local build scratch removed. Release and reports preserved.'

