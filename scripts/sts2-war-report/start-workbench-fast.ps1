# Fast Spire Mentor workbench for WarReport manual refresh + boss predictions (127.0.0.1:8078, 12 workers).
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$app = Join-Path $root 'tools\spire-mentor\sts2-pycli'
$py = Join-Path $app '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "Python venv missing: $py" }
$env:PYTHONPATH = Join-Path $app 'python'
$env:STS2_SERVE_SPA = '1'
$env:STS2_RELOAD = '0'
$env:STS2_HOST = '127.0.0.1'
$env:STS2_PORT = '8078'
$env:SIMLAB_JOBS = '12'
Write-Host 'WarReport fast backend: http://127.0.0.1:8078'
Write-Host 'Press Ctrl+C to stop.'
Set-Location $app
& $py -m workbench
