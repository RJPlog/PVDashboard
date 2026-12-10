param(
	[string]$ShortcutDirectory = [Environment]::GetFolderPath([Environment+SpecialFolder]::Desktop)
)

$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
if (-not (Test-Path -LiteralPath $ShortcutDirectory -PathType Container)) {
	throw "Shortcut directory not found: $ShortcutDirectory"
}
$shortcut = $shell.CreateShortcut((Join-Path $ShortcutDirectory 'PV Dashboard.lnk'))
$shortcut.TargetPath = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
$shortcut.Arguments = '"{0}"' -f (Join-Path $PSScriptRoot 'app.py')
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.Description = 'PV Dashboard'
$shortcut.IconLocation = (Join-Path $PSScriptRoot 'pv_dashboard.ico') + ',0'
$shortcut.Save()