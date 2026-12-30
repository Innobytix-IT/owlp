@echo off
title Ilija — Start
cd /d "%~dp0"

:: Portables Python pruefen (identische Logik wie SETUP.bat -- sonst
:: schlaegt START auf jedem Stick ohne mitgeliefertes Python fehl, obwohl
:: SETUP zuvor erfolgreich mit System-Python durchgelaufen ist)
set PYTHON=tools\python-win\python.exe
if not exist "%PYTHON%" (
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

:: Starten
"%PYTHON%" start.py
