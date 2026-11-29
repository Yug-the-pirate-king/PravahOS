param(
    [string]$LaptopIP,
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [switch]$Demo
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$phonePython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $phonePython)) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
}
& $phonePython -m pip install -r requirements-local.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
if (-not $LaptopIP) {
    $LaptopIP = (& $phonePython -c 'from run_demo import detect_lan_ip; print(detect_lan_ip())').Trim()
}
$phoneAddress = $null
if (-not [System.Net.IPAddress]::TryParse($LaptopIP, [ref]$phoneAddress) -or
    $phoneAddress.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
    [System.Net.IPAddress]::IsLoopback($phoneAddress) -or $LaptopIP -eq '0.0.0.0') {
    throw 'Specify your laptop Wi-Fi IPv4 address, for example: .\start_phone.ps1 -LaptopIP 192.168.1.20'
}
$env:HOST = '0.0.0.0'
$env:PORT = "$Port"
$env:BASE_URL = "http://${LaptopIP}:$Port"
$phoneHosts = @('localhost', '127.0.0.1', $LaptopIP)
if ($env:DJANGO_ALLOWED_HOSTS) { $phoneHosts += $env:DJANGO_ALLOWED_HOSTS.Split(',') }
$env:DJANGO_ALLOWED_HOSTS = ($phoneHosts | Select-Object -Unique) -join ','
Write-Host "Laptop admin: http://localhost:$Port/"
Write-Host "Phone driver: $env:BASE_URL/mobile-login"
Write-Host 'Use the same Wi-Fi network. Keep this laptop server running.'
Write-Host 'Print labels after starting this mode so their QR links use the laptop address.'
if ($Demo) {
    $env:DEMO_MODE = 'true'
    & $phonePython run_demo.py
} else {
    & $phonePython manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw 'Database migration failed.' }
    & $phonePython manage.py integrate_courier
    if ($LASTEXITCODE -ne 0) { throw 'Courier integration failed.' }
    & $phonePython manage.py refresh_courier_pdfs
    if ($LASTEXITCODE -ne 0) { throw 'Delivery PDF refresh failed.' }
    & $phonePython manage.py runserver "0.0.0.0:$Port" --noreload
}
if ($LASTEXITCODE -ne 0) { throw 'Phone-access server stopped with an error.' }
