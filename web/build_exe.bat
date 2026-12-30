@echo off
echo Eulennetzwerk — Windows-EXE bauen (PyInstaller)
echo ================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo FEHLER: Python nicht gefunden.
    echo Bitte zuerst build_go.bat verwenden (kein Python noetig).
    pause
    exit /b 1
)

echo Installiere PyInstaller (falls noetig)...
pip install --quiet pyinstaller
if %errorlevel% neq 0 (
    echo FEHLER beim Installieren von PyInstaller.
    pause
    exit /b 1
)

echo Baue OWLP_Server.exe...
pyinstaller --onefile --name OWLP_Server --clean --noconfirm signaling_server.py

if exist "dist\OWLP_Server.exe" (
    copy /y "dist\OWLP_Server.exe" "OWLP_Server.exe" >nul
    rmdir /s /q dist build 2>nul
    del OWLP_Server.spec 2>nul
    echo.
    echo Fertig! OWLP_Server.exe ist bereit.
    echo Diese EXE ist nun im Eulennetzwerk.zip enthalten.
) else (
    echo FEHLER: OWLP_Server.exe wurde nicht erstellt.
)

pause
