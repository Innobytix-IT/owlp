#!/bin/bash
# Passwort zurücksetzen — nur lokal am Gerät ausführbar
# Kein Netzwerkzugriff nötig oder möglich
cd "$(dirname "$0")"
PYTHON=$(which python3 2>/dev/null || which python)
"$PYTHON" tools/setup.py --reset-password
