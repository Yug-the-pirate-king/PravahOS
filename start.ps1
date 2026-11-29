param([switch]$DemoFeatures)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
}
& .venv/Scripts/python.exe -m pip install -r requirements-local.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& .venv/Scripts/python.exe manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'Database migrations failed.' }
& .venv/Scripts/python.exe manage.py integrate_courier
if ($LASTEXITCODE -ne 0) { throw 'Courier integration failed.' }
& .venv/Scripts/python.exe manage.py refresh_courier_pdfs
if ($LASTEXITCODE -ne 0) { throw 'Delivery PDF refresh failed.' }
& .venv/Scripts/python.exe manage.py seed_workspace
if ($LASTEXITCODE -ne 0) { throw 'Demo data setup failed.' }
if ($DemoFeatures) {
    & .venv/Scripts/python.exe manage.py seed_feature_demo
    if ($LASTEXITCODE -ne 0) { throw 'Demo accounting setup failed.' }
    & .venv/Scripts/python.exe manage.py train_delays --demo
    if ($LASTEXITCODE -ne 0) { throw 'Demo model training failed.' }
}
Write-Host 'Open http://127.0.0.1:8000'
& .venv/Scripts/python.exe manage.py runserver 127.0.0.1:8000
