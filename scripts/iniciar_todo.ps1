$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$venvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$appFile = Join-Path $RootDir "app.py"
$browserScript = Join-Path $PSScriptRoot "abrir_navegador.ps1"
$appUrl = "http://127.0.0.1:8501"
$healthUrl = "$appUrl/_stcore/health"

if (-not (Test-Path $venvPython)) {
    Write-Host "[AVISO] Aun no se han instalado las dependencias." -ForegroundColor Yellow
    Write-Host "Ejecuta primero 'instalar.bat' para instalar todo automaticamente." -ForegroundColor Yellow
    Read-Host "Presiona Enter para salir"
    exit 1
}

# Evitar que Streamlit se bloquee pidiendo correo en el primer arranque
$stDir = Join-Path $env:USERPROFILE ".streamlit"
$stCreds = Join-Path $stDir "credentials.toml"
if (-not (Test-Path $stCreds)) {
    New-Item -ItemType Directory -Path $stDir -Force | Out-Null
    Set-Content -Path $stCreds -Value "[general]`r`nemail = `"`"`r`n" -Encoding UTF8
}

# Si ya esta corriendo en el puerto 8501, abrir directamente Brave en esa pestana
$alreadyUp = $false
try {
    $resp = Invoke-WebRequest -Uri $healthUrl -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
    if ($resp.StatusCode -eq 200) { $alreadyUp = $true }
} catch {}

if ($alreadyUp) {
    Write-Host "La aplicacion ya esta abierta. Abriendo pestana en Brave..." -ForegroundColor Green
    & powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $browserScript -Url $appUrl -Now
    exit 0
}

# Iniciar Ollama oculto en segundo plano si esta instalado y apagado
$ollamaPaths = @(
    "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
    "C:\Program Files\Ollama\ollama.exe"
)
foreach ($ollamaExe in $ollamaPaths) {
    if (Test-Path $ollamaExe) {
        $running = Get-Process -Name "ollama" -ErrorAction SilentlyContinue
        if (-not $running) {
            Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden
        }
        break
    }
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Organizador de Contratos Escolares" -ForegroundColor Cyan
Write-Host "  Abriendo Brave en $appUrl ..." -ForegroundColor Cyan
Write-Host "  No cierres esta ventana mientras uses la aplicacion." -ForegroundColor Yellow
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Abrir Brave en segundo plano apenas Streamlit este listo
Start-Process -FilePath "powershell.exe" -ArgumentList @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-WindowStyle", "Hidden",
    "-File", $browserScript,
    "-Url", $appUrl
) -WindowStyle Hidden

& $venvPython -m streamlit run $appFile --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false
$exitCode = $LASTEXITCODE
if ($exitCode -ne 0) {
    Write-Host ""
    Write-Host "[ERROR] La aplicacion se detuvo con codigo $exitCode." -ForegroundColor Red
    Read-Host "Presiona Enter para cerrar"
}
exit $exitCode
