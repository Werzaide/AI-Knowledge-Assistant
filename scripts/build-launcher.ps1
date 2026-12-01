param([switch]$NoShortcut)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$source = Join-Path $PSScriptRoot 'Launcher.cs'
$exe = Join-Path $root 'KnowledgeAssistant.exe'
$compiler = Join-Path ([System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'The Windows .NET Framework C# compiler is unavailable. Use Start.cmd instead.'
}
& $compiler /nologo /target:exe /platform:anycpu /optimize+ "/out:$exe" $source
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed.' }
& $exe --version
if ($LASTEXITCODE -ne 0) { throw 'Launcher smoke test failed.' }

if (-not $NoShortcut) {
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $desktop -or -not (Test-Path -LiteralPath $desktop)) {
        throw 'Desktop folder unavailable. The executable was built in the repository root.'
    }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut((Join-Path $desktop 'Knowledge Assistant.lnk'))
    $shortcut.TargetPath = $exe
    $shortcut.WorkingDirectory = $root
    $shortcut.Description = 'Start AI Knowledge Assistant'
    $shortcut.Save()
    Write-Host 'Desktop shortcut created.'
}
Write-Host "Launcher built: $exe"
