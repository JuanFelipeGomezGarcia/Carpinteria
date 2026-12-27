@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [AVISO] Aun no se han instalado las dependencias.
    echo Ejecuta primero "instalar.bat" (instalacion automatica en 1 clic).
    pause
    exit /b 1
)

REM Evitar que Streamlit se quede congelado pidiendo correo en la primera ejecucion
if not exist "%USERPROFILE%\.streamlit" mkdir "%USERPROFILE%\.streamlit" >NUL 2>&1
if not exist "%USERPROFILE%\.streamlit\credentials.toml" (
    (
        echo [general]
        echo email = ""
    ) > "%USERPROFILE%\.streamlit\credentials.toml"
)

REM Si la aplicacion ya esta corriendo en el puerto 8501, abrir directamente la pestana en Brave
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8501/_stcore/health' -TimeoutSec 1 -UseBasicParsing; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >NUL 2>&1
if not errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0scripts\abrir_navegador.ps1" -Now
    exit /b 0
)

REM Si Ollama esta instalado y no esta corriendo, iniciarlo oculto en segundo plano
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    tasklist /FI "IMAGENAME eq ollama.exe" 2>NUL | find /I /N "ollama.exe" >NUL
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%LOCALAPPDATA%\Programs\Ollama\ollama.exe' -ArgumentList 'serve' -WindowStyle Hidden" >NUL 2>&1
    )
)

echo ============================================================
echo   Organizador de Contratos Escolares
echo   Abriendo Brave en http://127.0.0.1:8501 ...
echo   No cierres esta ventana mientras uses la aplicacion.
echo ============================================================
echo.

REM Esperar a que Streamlit responda y abrir Brave automaticamente
start "" /MIN powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0scripts\abrir_navegador.ps1"

".venv\Scripts\python.exe" -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false
pause
