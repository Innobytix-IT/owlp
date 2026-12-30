#!/bin/bash
# OWLP v1<->v2 Brücke starten
# Verbindet Browser-Nutzer (v1) mit dem Pi-Mesh (v2)
#
# Voraussetzungen:
#   1. owlp2d.py läuft bereits:  python3 ../02-owlp-v2-nativ/owlp2d.py run --tcp-port 4712
#   2. signaling_server.py läuft: python3 ../web/signaling_server.py 8080 ../web
#   3. Node.js 18+ installiert
#
# Aufruf:
#   bash start_bruecke.sh                        # lokaler Signaling-Server
#   bash start_bruecke.sh https://mein-server.de/signaling.php   # externer Server

set -euo pipefail
cd "$(dirname "$0")"

SIGNALING="${1:-http://localhost:8080/signaling.php}"
OWLP_PORT="${2:-4712}"

# Abhängigkeiten installieren falls fehlend
if [[ ! -d node_modules ]]; then
    echo "  Installiere Abhängigkeiten (einmalig)..."
    npm install
fi

echo ""
echo "============================================"
echo "  OWLP v1<->v2 Brücke"
echo "  Signaling: $SIGNALING"
echo "  v2-Mesh:   localhost:$OWLP_PORT"
echo "============================================"
echo ""

exec node run_v1_v2_gateway.js \
    --signaling "$SIGNALING" \
    --owlp-port "$OWLP_PORT"
