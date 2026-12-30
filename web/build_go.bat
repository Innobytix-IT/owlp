@echo off
echo Eulennetzwerk — Go-Binary bauen
echo ================================
echo.

where go >nul 2>nul
if %errorlevel% neq 0 (
    echo FEHLER: Go nicht gefunden.
    echo Bitte go.dev/dl aufrufen und Go installieren.
    pause
    exit /b 1
)

echo Baue fuer Windows (x64)...
set GOOS=windows
set GOARCH=amd64
go build -ldflags="-s -w" -o OWLP_Server.exe signaling_server.go
if %errorlevel%==0 (echo   OK: OWLP_Server.exe) else (echo   FEHLER)

echo Baue fuer Linux (x64)...
set GOOS=linux
set GOARCH=amd64
go build -ldflags="-s -w" -o owlp_server signaling_server.go
if %errorlevel%==0 (echo   OK: owlp_server) else (echo   FEHLER)

echo Baue fuer Linux / Raspberry Pi (ARM64)...
set GOOS=linux
set GOARCH=arm64
go build -ldflags="-s -w" -o owlp_server_arm signaling_server.go
if %errorlevel%==0 (echo   OK: owlp_server_arm) else (echo   FEHLER)

set GOOS=
set GOARCH=

echo.
echo Fertig! Dateien: OWLP_Server.exe, owlp_server, owlp_server_arm
echo Diese Binaries sind nun im Eulennetzwerk.zip enthalten.
pause
