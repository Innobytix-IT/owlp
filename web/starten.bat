@echo off
echo Starte Eulennetzwerk...
python signaling_server.py 2>nul && goto :done
python3 signaling_server.py 2>nul && goto :done
if exist OWLP_Server.exe ( OWLP_Server.exe && goto :done )
echo FEHLER: Weder Python noch OWLP_Server.exe gefunden.
echo Bitte lies LIES_MICH.txt fuer Anweisungen.
pause
:done
