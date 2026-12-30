@echo off
:: OWLP v1<->v2 Brücke starten (Windows)
:: Voraussetzungen: owlp2d.py + signaling_server.py laufen bereits, Node.js 18+
cd /d "%~dp0"

set SIGNALING=http://localhost:8080/signaling.php
set OWLP_PORT=4712

if not exist node_modules (
    echo Installiere Abhaengigkeiten...
    call npm install
)

echo.
echo ============================================
echo   OWLP v1^<-^>v2 Bruecke
echo   Signaling: %SIGNALING%
echo   v2-Mesh:   localhost:%OWLP_PORT%
echo ============================================
echo.

node run_v1_v2_gateway.js --signaling %SIGNALING% --owlp-port %OWLP_PORT%
pause
