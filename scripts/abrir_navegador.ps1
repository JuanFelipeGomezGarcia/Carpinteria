param(
    [string]$Url = "http://127.0.0.1:8501",
    [int]$TimeoutSeconds = 35,
    [switch]$Now
)

$ErrorActionPreference = "SilentlyContinue"

function Open-InBrowser([string]$TargetUrl) {
    $braveCandidates = @(
        "$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe",
        "${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe",
        "$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe"
    )
    foreach ($b in $braveCandidates) {
        if ($b -and (Test-Path $b)) {
            Start-Process -FilePath $b -ArgumentList $TargetUrl
            return
        }
    }
    Start-Process $TargetUrl
}

if ($Now) {
    Open-InBrowser $Url
    exit 0
}

$healthUrl = $Url.TrimEnd("/") + "/_stcore/health"
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)

while ((Get-Date) -lt $deadline) {
    try {
        $resp = Invoke-WebRequest -Uri $healthUrl -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) {
            Start-Sleep -Milliseconds 300
            Open-InBrowser $Url
            exit 0
        }
    } catch {}
    Start-Sleep -Milliseconds 500
}

# Respaldo: intentar abrir igualmente al agotarse la espera
Open-InBrowser $Url
