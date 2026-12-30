#!/bin/bash
echo 'Starte Eulennetzwerk...'
python3 signaling_server.py 2>/dev/null && exit 0
python signaling_server.py 2>/dev/null && exit 0
if [ -f ./owlp_server_arm ]; then chmod +x ./owlp_server_arm && ./owlp_server_arm && exit 0; fi
if [ -f ./owlp_server ]; then chmod +x ./owlp_server && ./owlp_server && exit 0; fi
echo 'FEHLER: Kein startbares Programm gefunden.'
echo 'Bitte lies LIES_MICH.txt'
