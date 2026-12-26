@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [AVISO] Aun no se han instalado las dependencias.
    echo Ejecuta primero "instalar.bat".
    pause
    exit /b 1
)

echo Iniciando Organizador de Contratos Escolares...
echo No cierres esta ventana negra mientras uses la aplicacion en el navegador.
echo.
".venv\Scripts\python.exe" -m streamlit run app.py
pause
