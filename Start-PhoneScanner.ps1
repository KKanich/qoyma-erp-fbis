[CmdletBinding()]
param(
    [string]$InterfaceAlias = 'Wi-Fi',
    [string]$Address,
    [string]$PythonPath,
    [ValidateRange(1, 65535)][int]$Port = 8443,
    [switch]$PrepareOnly
)

$ErrorActionPreference = 'Stop'
$demoRoot = $PSScriptRoot
$localAddresses = @(Get-NetIPAddress -InterfaceAlias $InterfaceAlias -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.AddressState -eq 'Preferred' -and -not $_.SkipAsSource -and $_.IPAddress -notlike '169.254.*' } |
    Select-Object -ExpandProperty IPAddress -Unique)

if (-not $localAddresses.Count) {
    throw "Windows has no usable IPv4 address on '$InterfaceAlias'. Connect Wi-Fi, or pass -InterfaceAlias with your connected adapter's name."
}
if (-not $Address) {
    if ($localAddresses.Count -ne 1) {
        throw "More than one IPv4 address is assigned to '$InterfaceAlias': $($localAddresses -join ', '). Choose one with -Address."
    }
    $Address = $localAddresses[0]
} elseif ($Address -notin $localAddresses) {
    throw "$Address is not assigned to '$InterfaceAlias'. Current addresses: $($localAddresses -join ', ')."
}

if (-not $PythonPath) {
    $candidates = @(
        (Join-Path $demoRoot '.venv\Scripts\python.exe'),
        (Join-Path $env:USERPROFILE 'VS Code\Qoyma ERP - FBIS\.venv\Scripts\python.exe')
    )
    $PythonPath = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $PythonPath -or -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Pass -PythonPath to the Python executable in the Qoyma virtual environment.'
}
$PythonPath = (Get-Item -LiteralPath $PythonPath).FullName

if (-not (Test-Path -LiteralPath (Join-Path $demoRoot 'stock-demo.sqlite3') -PathType Leaf)) {
    throw 'stock-demo.sqlite3 is missing from this checkout. Set up the isolated demo using docs/stock-locations.md.'
}
if (-not $PrepareOnly) {
    $existing = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    if ($existing) {
        throw "Port $Port is already in use. Stop the previous scanner with Ctrl+C or choose a different -Port."
    }
}

$variables = @('SECRET_KEY', 'QOYMA_DB_PATH', 'QOYMA_DEMO_PAYMENTS', 'ALLOWED_HOSTS', 'SCANNER_PUBLIC_BASE_URL')
$previous = @{}
foreach ($name in $variables) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

Push-Location -LiteralPath $demoRoot
try {
    if (-not $env:SECRET_KEY) {
        $env:SECRET_KEY = & $PythonPath -c 'import secrets; print(secrets.token_urlsafe(50))'
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the local scanner key.' }
    }
    $env:QOYMA_DB_PATH = 'stock-demo.sqlite3'
    $env:QOYMA_DEMO_PAYMENTS = '1'
    $env:ALLOWED_HOSTS = $Address
    $env:SCANNER_PUBLIC_BASE_URL = "https://$($Address):$Port"

    & $PythonPath manage.py setup_scanner_tls --host $Address
    if ($LASTEXITCODE -ne 0) { throw 'The scanner certificate could not be prepared.' }

    Write-Host "Click & Collect (simulated payments): $env:SCANNER_PUBLIC_BASE_URL/shop/"
    Write-Host "Phone app: $env:SCANNER_PUBLIC_BASE_URL/app/"
    Write-Host "Desktop receiving: $env:SCANNER_PUBLIC_BASE_URL/receive/"
    if (-not $PrepareOnly) {
        & $PythonPath manage.py runscanner_tls "$($Address):$Port" --noreload
        if ($LASTEXITCODE -ne 0) { throw 'The scanner HTTPS server exited with an error.' }
    }
}
finally {
    foreach ($name in $variables) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
    Pop-Location
}
