# set_lm_token.ps1 - configure LM Studio API key and verify local server access
param(
    [string]$Token,
    [string]$BaseUrl = "http://127.0.0.1:1234/v1"
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($Token)) {
    $secureToken = Read-Host "Enter LM Studio API token" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    try {
        $Token = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

if ([string]::IsNullOrWhiteSpace($Token)) {
    Write-Host "Usage: .\set_lm_token.ps1 [-Token <paste-your-token-here>] [-BaseUrl <url>]"
    exit 1
}

$Token = $Token.Trim()
$BaseUrl = $BaseUrl.TrimEnd("/")

[Environment]::SetEnvironmentVariable("LM_STUDIO_API_KEY", $Token, "User")
$env:LM_STUDIO_API_KEY = $Token
Write-Host "Set LM_STUDIO_API_KEY for current user (persists after restart)."
Write-Host "Testing LM Studio at $BaseUrl/models..."

try {
    $headers = @{
        "Authorization" = "Bearer $Token"
        "Content-Type"  = "application/json"
    }
    $response = Invoke-WebRequest -Uri "$BaseUrl/models" -Headers $headers -TimeoutSec 5 -UseBasicParsing
    Write-Host "SUCCESS: LM Studio accepted token ($($response.StatusCode))"
    ($response.Content | ConvertFrom-Json | ConvertTo-Json -Depth 2) -split "\r?\n" | Select-Object -First 20
} catch {
    Write-Host "FAIL: $($_.Exception.Message)"
    if ($_.ErrorDetails.Message) {
        Write-Host $_.ErrorDetails.Message
    }
    exit 1
}
