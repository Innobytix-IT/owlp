#!/bin/bash
cd "$(dirname "$0")"

# Portables Python vom Stick nutzen (ARM64 für Pi, x64 für andere)
ARCH=$(uname -m)
if [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]]; then
    PYTHON="tools/python-linux-arm64/bin/python3"
else
    PYTHON="tools/python-linux-x64/bin/python3"
fi

if [ ! -f "$PYTHON" ]; then
    # Fallback: System-Python nutzen
    PYTHON=$(which python3)
fi

if [ -z "$PYTHON" ]; then
    echo "Python nicht gefunden. Bitte Python 3.8+ installieren."
    read -p "Drücke Enter..."
    exit 1
fi

"$PYTHON" tools/start.py
