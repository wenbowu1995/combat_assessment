# Start the Spire Mentor workbench (FastAPI backend + built SPA) on 127.0.0.1:8077.
# Only needs the prepared venv; no internet and no Rust toolchain required.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$app = Join-Path $root 'tools\spire-mentor\sts2-pycli'
$py = Join-Path $app '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "Python venv missing: $py" }
$env:PYTHONPATH = Join-Path $app 'python'
$env:STS2_SERVE_SPA = '1'
$env:STS2_RELOAD = '0'
$env:STS2_HOST = '127.0.0.1'
$env:STS2_PORT = '8077'
Write-Host 'Spire Mentor workbench: http://127.0.0.1:8077/simlab.html'
Write-Host 'Press Ctrl+C to stop.'
Set-Location $app
& $py -m workbench
