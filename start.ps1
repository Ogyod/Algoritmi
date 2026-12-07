param([int]$Port = 8765, [switch]$SetupOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$launchArgs = @('-X', 'utf8', 'launch.py', '--port', $Port)
if ($SetupOnly) { $launchArgs += '--setup-only' }
$ocrPython = Join-Path $PSScriptRoot '.ocr-venv/Scripts/python.exe'
if (Test-Path -LiteralPath $ocrPython) {
    & $ocrPython @launchArgs
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.12 @launchArgs
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python @launchArgs
} else {
    throw 'Для запуска нужен Python 3.12: https://www.python.org/downloads/'
}
exit $LASTEXITCODE
