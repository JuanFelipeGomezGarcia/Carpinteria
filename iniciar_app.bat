@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [AVISO] Aun no se han instalado las dependencias.
    echo Ejecuta primero "instalar.bat" (instalacion automatica en 1 clic).
    pause
    exit /b 1
)

REM Si Ollama esta instalado y no esta corriendo, iniciarlo silenciosamente
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    tasklist /FI "IMAGENAME eq ollama.exe" 2>NUL | find /I /N "ollama.exe" >NUL
    if errorlevel 1 (
        start /B "" "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve >NUL 2>&1
    )
)

echo ============================================================
echo   Organizador de Contratos Escolares
echo   No cierres esta ventana mientras uses la app en el navegador.
echo ============================================================
echo.
".venv\Scripts\python.exe" -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
pause
