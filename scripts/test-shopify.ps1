$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"
if (-not (Test-Path $python)) {
    $pythonCommand = Get-Command python -ErrorAction Stop
    $python = $pythonCommand.Source
}

$domain = (Read-Host "Shopify test-store domain (for example shop.myshopify.com)").Trim()
if (-not $domain) {
    throw "Shopify test-store domain is required."
}

$secureToken = Read-Host "Admin API access token (input is hidden)" -AsSecureString
if ($secureToken.Length -eq 0) {
    throw "Admin API access token is required."
}

$tokenPointer = [IntPtr]::Zero
$locationPushed = $false
try {
    $tokenPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    $env:SHOPIFY_TEST_DOMAIN = $domain
    $env:SHOPIFY_TEST_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($tokenPointer)
    Push-Location $repoRoot
    $locationPushed = $true
    & $python -m pytest -q tests/test_external_real.py
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
finally {
    Remove-Item Env:\SHOPIFY_TEST_DOMAIN -ErrorAction SilentlyContinue
    Remove-Item Env:\SHOPIFY_TEST_TOKEN -ErrorAction SilentlyContinue
    if ($tokenPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($tokenPointer)
    }
    if ($locationPushed) {
        Pop-Location
    }
}
