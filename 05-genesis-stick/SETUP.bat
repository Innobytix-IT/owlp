@echo off
title Ilija — Ersteinrichtung
cd /d "%~dp0"

echo ============================================
echo  Ilija — Ersteinrichtung
echo ============================================
echo.
echo Pruefe ob Python verfuegbar ist...

:: Portables Python pruefen
set PYTHON=tools\python-win\python.exe
if not exist "%PYTHON%" (
    :: System-Python versuchen
    where python3 >nul 2>&1
    if %errorlevel% == 0 (
        set PYTHON=python3
    ) else (
        where python >nul 2>&1
        if %errorlevel% == 0 (
            set PYTHON=python
        ) else (
            echo.
            echo Python nicht gefunden!
            echo Bitte Python 3.8+ von https://python.org herunterladen.
            echo Bei Installation: "Add Python to PATH" anhaeken!
            pause
            exit /b 1
        )
    )
)

:: bcrypt installieren falls noetig
"%PYTHON%" -c "import bcrypt" >nul 2>&1
if %errorlevel% neq 0 (
    echo Installiere bcrypt...
    "%PYTHON%" -m pip install bcrypt --quiet
)

"%PYTHON%" setup.py
