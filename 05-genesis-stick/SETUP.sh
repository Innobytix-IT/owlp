#!/bin/bash
cd "$(dirname "$0")"

echo "============================================"
echo " Ilija — Ersteinrichtung"
echo "============================================"
echo ""

# Python finden
PYTHON=$(which python3 2>/dev/null || which python 2>/dev/null)
if [ -z "$PYTHON" ]; then
    echo "Python nicht gefunden!"
    echo "Bitte Python 3.8+ installieren:"
    echo "  Ubuntu/Pi: sudo apt install python3"
    echo "  Mac: brew install python3"
    read -p "Drücke Enter..."
    exit 1
fi

# bcrypt installieren falls nötig
"$PYTHON" -c "import bcrypt" 2>/dev/null
if [ $? -ne 0 ]; then
    echo "Installiere bcrypt..."
    "$PYTHON" -m pip install bcrypt --quiet --break-system-packages 2>/dev/null \
        || "$PYTHON" -m pip install bcrypt --quiet
fi

"$PYTHON" tools/setup.py
