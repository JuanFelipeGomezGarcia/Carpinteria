param(
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$RepoZipUrl = "https://github.com/JuanFelipeGomezGarcia/Carpinteria/archive/refs/heads/main.zip"
$Preservar = @(".venv", ".git", "config.json", "historial.json", "aprendizaje.json", "aprendizaje_firmas.json", "aprendizaje_orden.json", "muestra", "instituciones", "_muestras")

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Actualizador - Organizador de Contratos Escolares" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Carpeta: $RootDir"
Write-Host ""

$tieneGitDir = Test-Path (Join-Path $RootDir ".git")
$gitCmd = Get-Command git -ErrorAction SilentlyContinue

if ($tieneGitDir -and $gitCmd) {
    Write-Host "[1/2] Descargando ultimos cambios desde GitHub (git pull)..." -ForegroundColor Cyan
    & git pull --ff-only origin main
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] No se pudo actualizar con git pull. Verifica tu conexion a internet." -ForegroundColor Red
        if (-not $NoPause) { Read-Host "Presiona Enter para salir" }
        exit 1
    }
    Write-Host "OK: Codigo actualizado desde GitHub." -ForegroundColor Green
} else {
    Write-Host "[1/2] Descargando ultima version desde GitHub (ZIP)..." -ForegroundColor Cyan
    $tmpDir = Join-Path $env:TEMP ("carpinteria_update_" + [guid]::NewGuid().ToString("N"))
    $zipPath = Join-Path $tmpDir "main.zip"
    New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null

    try {
        Invoke-WebRequest -Uri $RepoZipUrl -OutFile $zipPath -UseBasicParsing
        Expand-Archive -Path $zipPath -DestinationPath $tmpDir -Force

        $extracted = Get-ChildItem -Path $tmpDir -Directory | Select-Object -First 1
        if (-not $extracted) {
            throw "No se encontro contenido dentro del ZIP descargado."
        }

        foreach ($item in Get-ChildItem -Path $extracted.FullName -Force) {
            if ($Preservar -contains $item.Name) {
                continue
            }
            $dest = Join-Path $RootDir $item.Name
            if ($item.PSIsContainer) {
                Copy-Item -Path $item.FullName -Destination $RootDir -Recurse -Force
            } else {
                Copy-Item -Path $item.FullName -Destination $dest -Force
            }
        }
        Write-Host "OK: Archivos actualizados conservando tu config.json e historial.json." -ForegroundColor Green
    } catch {
        Write-Host "[ERROR] No se pudo descargar la actualizacion: $($_.Exception.Message)" -ForegroundColor Red
        if (-not $NoPause) { Read-Host "Presiona Enter para salir" }
        exit 1
    } finally {
        if (Test-Path $tmpDir) {
            Remove-Item -Path $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host ""
Write-Host "[2/2] Actualizando dependencias de Python (si hubo cambios)..." -ForegroundColor Cyan
$venvPip = Join-Path $RootDir ".venv\Scripts\pip.exe"
if (Test-Path $venvPip) {
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $venvPip install -r (Join-Path $RootDir "requirements.txt") --quiet
    $pipExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEAP
    if ($pipExit -eq 0) {
        Write-Host "OK: Dependencias al dia." -ForegroundColor Green
    } else {
        Write-Host "AVISO: Hubo un problema actualizando dependencias; intenta ejecutar instalar.bat." -ForegroundColor Yellow
    }
} else {
    Write-Host "AVISO: No se encontro .venv. Ejecuta instalar.bat para completar la instalacion." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  ACTUALIZACION COMPLETADA!" -ForegroundColor Green
Write-Host "  Tu configuracion (config.json) e historial quedaron intactos." -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green

if (-not $NoPause) {
    Read-Host "Presiona Enter para cerrar"
}
