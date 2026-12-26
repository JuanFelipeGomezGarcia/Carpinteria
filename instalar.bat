@echo off
chcp 65001 >nul
echo ============================================================
echo   Instalador - Organizador de Contratos Escolares
echo ============================================================
echo.

cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python no esta instalado o no esta en el PATH.
    echo Instala Python 3.10 o superior desde https://www.python.org/downloads/
    echo y marca la casilla "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/3] Creando entorno virtual .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] No se pudo crear el entorno virtual.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Entorno virtual .venv ya existe.
)

echo [2/3] Instalando dependencias de Python (esto puede tardar 1-2 minutos)...
call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Fallo la instalacion de dependencias.
    pause
    exit /b 1
)

if not exist "config.json" (
    echo [3/3] Creando config.json a partir de config.example.json...
    copy /Y "config.example.json" "config.json" >nul
) else (
    echo [3/3] config.json ya existe, se conserva tu configuracion actual.
)

echo.
echo ============================================================
echo   Instalacion completada con exito!
echo   Ahora ejecuta "iniciar_app.bat" para abrir la aplicacion.
echo ============================================================
pause
