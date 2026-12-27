param(
    [switch]$SkipDesktopShortcut,
    [switch]$NoPause,
    [switch]$NoLaunchPrompt
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

function Write-Step($num, $total, $msg) {
    Write-Host ""
    Write-Host "[$num/$total] $msg" -ForegroundColor Cyan
    Write-Host ("-" * 60) -ForegroundColor DarkGray
}

function Refresh-ProcessPath {
    $machine = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Find-PythonExe {
    $candidates = @()
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and ($cmd.Source -notmatch "WindowsApps\\python\.exe$")) {
        $candidates += $cmd.Source
    }
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd -and $pyCmd.Source) {
        try {
            $resolved = & $pyCmd.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($resolved -and (Test-Path $resolved)) { $candidates += $resolved.Trim() }
        } catch {}
    }
    $searchDirs = @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe",
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python313\python.exe",
        "C:\Program Files\Python314\python.exe",
        "C:\Program Files\Python311\python.exe",
        "C:\Program Files\Python310\python.exe"
    )
    foreach ($p in $searchDirs) {
        if (Test-Path $p) { $candidates += $p }
    }

    foreach ($exe in ($candidates | Select-Object -Unique)) {
        try {
            $ver = & $exe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($ver -match "^3\.(1[0-9]|[2-9][0-9])$") {
                return $exe
            }
        } catch {}
    }
    return $null
}

function Find-OllamaExe {
    $paths = @(
        "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
        "C:\Program Files\Ollama\ollama.exe"
    )
    foreach ($p in $paths) {
        if (Test-Path $p) { return $p }
    }
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { return $cmd.Source }
    return $null
}

function Wait-OllamaReady($timeoutSeconds = 30) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
            if ($resp.StatusCode -eq 200) { return $true }
        } catch {}
        Start-Sleep -Seconds 2
    }
    return $false
}

Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Instalador Todo-en-Uno - Organizador de Contratos" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "Carpeta del proyecto: $RootDir"

$hasWinget = [bool](Get-Command winget -ErrorAction SilentlyContinue)

# ------------------------------------------------------------------
# PASO 1: Python 3.10+
# ------------------------------------------------------------------
Write-Step 1 6 "Verificando Python 3.10 o superior..."
$pythonExe = Find-PythonExe

if (-not $pythonExe) {
    if ($hasWinget) {
        Write-Host "Python no esta instalado. Instalando Python 3.12 automaticamente con winget..." -ForegroundColor Yellow
        winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
        Refresh-ProcessPath
        Start-Sleep -Seconds 2
        $pythonExe = Find-PythonExe
    }
    if (-not $pythonExe) {
        Write-Host "[ERROR] No se pudo instalar Python automaticamente." -ForegroundColor Red
        Write-Host "Descargalo manualmente desde https://www.python.org/downloads/ (marca 'Add python.exe to PATH') y vuelve a ejecutar instalar.bat." -ForegroundColor Yellow
        if (-not $NoPause) { Read-Host "Presiona Enter para salir" }
        exit 1
    }
}
$pyVerOut = & $pythonExe --version
Write-Host "OK: $pyVerOut ($pythonExe)" -ForegroundColor Green

# ------------------------------------------------------------------
# PASO 2: Entorno virtual y librerias de Python
# ------------------------------------------------------------------
Write-Step 2 6 "Creando entorno virtual (.venv) e instalando dependencias..."
$venvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$venvPip = Join-Path $RootDir ".venv\Scripts\pip.exe"

if (-not (Test-Path $venvPython)) {
    & $pythonExe -m venv (Join-Path $RootDir ".venv")
    if (-not (Test-Path $venvPython)) {
        Write-Host "[ERROR] No se pudo crear el entorno virtual .venv." -ForegroundColor Red
        if (-not $NoPause) { Read-Host "Presiona Enter para salir" }
        exit 1
    }
}

$prevEAP = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $venvPython -m pip install --upgrade pip --quiet
& $venvPip install -r (Join-Path $RootDir "requirements.txt")
$pipExit = $LASTEXITCODE
$ErrorActionPreference = $prevEAP
if ($pipExit -ne 0) {
    Write-Host "[ERROR] Fallo la instalacion de dependencias de Python." -ForegroundColor Red
    if (-not $NoPause) { Read-Host "Presiona Enter para salir" }
    exit 1
}
Write-Host "OK: Dependencias de Python instaladas." -ForegroundColor Green

# ------------------------------------------------------------------
# PASO 3: Verificar OCR nativo de Windows en espanol (informativo)
# ------------------------------------------------------------------
Write-Step 3 6 "Verificando OCR nativo en espanol de Windows..."
try {
    $ocrCheck = & $venvPython -c "from winrt.windows.media.ocr import OcrEngine; langs=[l.language_tag for l in OcrEngine.available_recognizer_languages]; print(','.join(langs))" 2>$null
    if ($ocrCheck -match "es") {
        Write-Host "OK: Windows OCR en espanol detectado ($ocrCheck). Velocidad maxima activada." -ForegroundColor Green
    } else {
        Write-Host "AVISO: No se detecto idioma espanol en Windows OCR (idiomas: $ocrCheck)." -ForegroundColor Yellow
        Write-Host "La app funcionara igual usando RapidOCR, o puedes agregar Espanol en Configuracion de Windows -> Idioma." -ForegroundColor Yellow
    }
} catch {
    Write-Host "AVISO: Se usara RapidOCR local automaticamente." -ForegroundColor Yellow
}

# ------------------------------------------------------------------
# PASO 4: Instalar Ollama y descargar modelo visual gemma3:4b
# ------------------------------------------------------------------
Write-Step 4 6 "Verificando Ollama y modelo visual gemma3:4b..."
$ollamaExe = Find-OllamaExe

if (-not $ollamaExe) {
    if ($hasWinget) {
        Write-Host "Ollama no esta instalado. Instalando Ollama automaticamente con winget (puede tardar 2-4 min)..." -ForegroundColor Yellow
        winget install --id Ollama.Ollama -e --silent --accept-package-agreements --accept-source-agreements
        Refresh-ProcessPath
        Start-Sleep -Seconds 3
        $ollamaExe = Find-OllamaExe
    }
}

if ($ollamaExe) {
    Write-Host "OK: Ollama encontrado en $ollamaExe" -ForegroundColor Green

    if (-not (Wait-OllamaReady 4)) {
        Write-Host "Iniciando servicio de Ollama en segundo plano..." -ForegroundColor Yellow
        Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden
        $ready = Wait-OllamaReady 25
        if (-not $ready) {
            $ollamaApp = "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
            if (Test-Path $ollamaApp) {
                Start-Process -FilePath $ollamaApp
                $ready = Wait-OllamaReady 20
            }
        }
    } else {
        $ready = $true
    }

    if ($ready) {
        $modelsOut = (& $ollamaExe list 2>$null | Out-String)
        if ($modelsOut -match "gemma3:4b") {
            Write-Host "OK: El modelo gemma3:4b ya esta descargado." -ForegroundColor Green
        } else {
            Write-Host "Descargando modelo visual gemma3:4b (~3.4 GB, solo se hace una vez)..." -ForegroundColor Yellow
            & $ollamaExe pull gemma3:4b
            if ($LASTEXITCODE -eq 0) {
                Write-Host "OK: Modelo gemma3:4b descargado correctamente." -ForegroundColor Green
            } else {
                Write-Host "AVISO: No se pudo descargar gemma3:4b ahora. Luego ejecuta: ollama pull gemma3:4b" -ForegroundColor Yellow
            }
        }
    } else {
        Write-Host "AVISO: Ollama instalado pero aun no responde. Abre Ollama desde Inicio y corre: ollama pull gemma3:4b" -ForegroundColor Yellow
    }
} else {
    Write-Host "AVISO: No se pudo instalar Ollama automaticamente. La app igual funciona en modo OCR + OpenCV." -ForegroundColor Yellow
    Write-Host "Si quieres respaldo Ollama luego, instalalo desde https://ollama.com/download y corre: ollama pull gemma3:4b" -ForegroundColor Yellow
}

# ------------------------------------------------------------------
# PASO 5: Configuracion local (config.json)
# ------------------------------------------------------------------
Write-Step 5 6 "Preparando configuracion local (config.json)..."
$configFile = Join-Path $RootDir "config.json"
$configExample = Join-Path $RootDir "config.example.json"
if (-not (Test-Path $configFile)) {
    Copy-Item -Path $configExample -Destination $configFile -Force
    Write-Host "OK: Se creo config.json (podras editar la ruta de 'instituciones' dentro de la app)." -ForegroundColor Green
} else {
    Write-Host "OK: Se conserva tu config.json actual." -ForegroundColor Green
}

# Evitar que Streamlit pida correo en el primer arranque
$stDir = Join-Path $env:USERPROFILE ".streamlit"
$stCreds = Join-Path $stDir "credentials.toml"
if (-not (Test-Path $stCreds)) {
    New-Item -ItemType Directory -Path $stDir -Force | Out-Null
    Set-Content -Path $stCreds -Value "[general]`r`nemail = `"`"`r`n" -Encoding UTF8
}

# ------------------------------------------------------------------
# PASO 6: Crear acceso directo en el Escritorio
# ------------------------------------------------------------------
Write-Step 6 6 "Creando acceso directo 'Organizar Contratos' en el Escritorio..."
if (-not $SkipDesktopShortcut) {
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shortcutPath = Join-Path $desktop "Organizar Contratos.lnk"
        $targetBat = Join-Path $RootDir "iniciar_app.bat"
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut($shortcutPath)
        $sc.TargetPath = $targetBat
        $sc.WorkingDirectory = $RootDir
        $sc.Description = "Organizador y Auditor de Contratos Escolares"
        $sc.IconLocation = "$env:SystemRoot\System32\SHELL32.dll,4"
        $sc.Save()
        Write-Host "OK: Acceso directo creado en: $shortcutPath" -ForegroundColor Green
    } catch {
        Write-Host "AVISO: No se pudo crear el acceso directo automatico ($($_.Exception.Message))." -ForegroundColor Yellow
        Write-Host "Puedes crearlo manualmente con clic derecho sobre iniciar_app.bat -> Enviar a -> Escritorio." -ForegroundColor Yellow
    }
} else {
    Write-Host "Omitido por parametro -SkipDesktopShortcut." -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  INSTALACION COMPLETADA CON EXITO!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "Siguiente paso: abre 'Organizar Contratos' desde el Escritorio"
Write-Host "y configura la ruta de tu carpeta 'instituciones' en el menu izquierdo."
Write-Host ""

if (-not $NoLaunchPrompt) {
    $abrir = Read-Host "Deseas abrir la aplicacion ahora mismo? (S/N)"
    if ($abrir -match "^[sSyY]") {
        Start-Process -FilePath (Join-Path $RootDir "iniciar_app.bat") -WorkingDirectory $RootDir
    }
}
if (-not $NoPause) {
    Read-Host "Presiona Enter para cerrar el instalador"
}
