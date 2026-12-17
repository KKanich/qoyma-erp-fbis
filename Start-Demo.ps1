param(
    [string]$Address = '127.0.0.1',
    [ValidateRange(1, 65535)][int]$Port = 8788,
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]*\.sqlite3$')]
    [string]$DatabaseName = 'click-collect-demo.sqlite3',
    [string]$PythonPath
)

$ErrorActionPreference = 'Stop'
$parsed = $null
if (-not [System.Net.IPAddress]::TryParse($Address, [ref]$parsed) -or
    $parsed.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
    $parsed.Equals([System.Net.IPAddress]::Any)) {
    throw 'Use 127.0.0.1 or the IPv4 address of the computer running the demo.'
}

$root = $PSScriptRoot
$python = if ($PythonPath) { $PythonPath } else { Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create the .venv environment and install requirements.txt using the README.'
}
$envNames = @('QOYMA_DB_PATH', 'QOYMA_DEMO_PAYMENTS', 'ALLOWED_HOSTS', 'SECRET_KEY')
$previous = @{}
foreach ($name in $envNames) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

Push-Location -LiteralPath $root
try {
    $env:QOYMA_DB_PATH = $DatabaseName
    $env:QOYMA_DEMO_PAYMENTS = '1'
    $env:ALLOWED_HOSTS = "localhost,127.0.0.1,$Address"
    if (-not $env:SECRET_KEY) {
        $env:SECRET_KEY = & $python -c 'import secrets; print(secrets.token_urlsafe(50))'
        if ($LASTEXITCODE -ne 0) { throw 'Unable to prepare the local demo key.' }
    }
    & $python manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw 'The demo database migration failed.' }
    & $python manage.py seed_exam_stock_demo --demo-credentials
    if ($LASTEXITCODE -ne 0) { throw 'The sample data could not be loaded.' }

    Write-Host "Click & Collect: http://${Address}:${Port}/shop/"
    Write-Host "Staff and manager login: http://${Address}:${Port}/login/"
    Write-Host "Replenishment and batch forecast: http://${Address}:${Port}/inventory/replenishment/"
    & $python manage.py runserver "${Address}:${Port}" --noreload --insecure
    if ($LASTEXITCODE -ne 0) { throw 'The demo server exited with an error.' }
}
finally {
    foreach ($name in $envNames) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
    Pop-Location
}
