#!/bin/bash
# OWLP Pi Hotspot — offenes WLAN mit Captive Portal
#
# Erstellt ein offenes WLAN "OWLP-Netz" auf dem Raspberry Pi.
# Verbindende Geräte sehen sofort die OWLP-Willkommensseite (kein Passwort,
# kein manuelles Browser-Öffnen nötig).
#
# Aufruf:  sudo bash pi_hotspot.sh [interface]
# Beispiel: sudo bash pi_hotspot.sh wlan0
#
# Voraussetzungen: Raspberry Pi OS, hostapd, dnsmasq, python3

set -euo pipefail

IFACE="${1:-wlan0}"
SSID="OWLP-Netz"
HOTSPOT_IP="192.168.4.1"
DHCP_START="192.168.4.2"
DHCP_END="192.168.4.20"
OWLP_PORT=80

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOSTAPD_CONF="/etc/hostapd/owlp.conf"
DNSMASQ_CONF="/etc/dnsmasq.d/owlp-hotspot.conf"
HOSTAPD_PID="/run/hostapd-owlp.pid"

# ── Root-Prüfung ──────────────────────────────────────────────────────────────
if [[ $EUID -ne 0 ]]; then
    echo "Fehler: Dieses Skript muss als root ausgeführt werden."
    echo "  sudo bash $0 $*"
    exit 1
fi

echo ""
echo "============================================"
echo "  OWLP Pi Hotspot"
echo "  WLAN:      $SSID  (kein Passwort)"
echo "  Interface: $IFACE"
echo "  IP:        $HOTSPOT_IP"
echo "============================================"
echo ""

# ── Aufräumen beim Beenden ────────────────────────────────────────────────────
cleanup() {
    echo ""
    echo "  Hotspot wird beendet..."
    [[ -f "$HOSTAPD_PID" ]] && kill "$(cat "$HOSTAPD_PID")" 2>/dev/null || true
    systemctl stop dnsmasq 2>/dev/null || true
    rm -f "$DNSMASQ_CONF" "$HOSTAPD_CONF" "$HOSTAPD_PID"
    ip addr flush dev "$IFACE" 2>/dev/null || true
    echo "  Beendet."
}
trap cleanup EXIT INT TERM

# ── Pakete prüfen ─────────────────────────────────────────────────────────────
for PKG in hostapd dnsmasq python3; do
    if ! command -v "$PKG" &>/dev/null; then
        echo "  Installiere $PKG..."
        apt-get install -y "$PKG" -q 2>/dev/null
    fi
done

# ── dhcpcd zurückhalten ───────────────────────────────────────────────────────
# Verhindert dass dhcpcd wlan0 zurücknimmt während wir es als AP betreiben
if [[ -f /etc/dhcpcd.conf ]]; then
    if ! grep -q "denyinterfaces $IFACE" /etc/dhcpcd.conf; then
        echo "denyinterfaces $IFACE" >> /etc/dhcpcd.conf
        systemctl restart dhcpcd 2>/dev/null || true
    fi
fi

# ── Interface einrichten ──────────────────────────────────────────────────────
echo "  Interface $IFACE konfigurieren..."
systemctl stop hostapd dnsmasq 2>/dev/null || true
wpa_cli -i "$IFACE" disconnect 2>/dev/null || true
rfkill unblock wifi 2>/dev/null || true
ip link set "$IFACE" down
sleep 0.5
ip addr flush dev "$IFACE"
ip addr add "$HOTSPOT_IP/24" dev "$IFACE"
ip link set "$IFACE" up
echo "  → $HOTSPOT_IP/24 auf $IFACE gesetzt"

# ── hostapd — offenes WLAN ────────────────────────────────────────────────────
cat > "$HOSTAPD_CONF" << EOF
interface=$IFACE
driver=nl80211
ssid=$SSID
hw_mode=g
channel=6
auth_algs=1
ignore_broadcast_ssid=0
wmm_enabled=1
EOF
echo "  → hostapd: SSID '$SSID' (offen, kein Passwort)"

# ── dnsmasq — DHCP + DNS-Umleitung ───────────────────────────────────────────
# address=/#/IP leitet ALLE DNS-Anfragen auf unseren Server um.
# Das ist der Kern des Captive Portals: Das Gerät kann keinen "echten" Host
# auflösen und weiß dadurch, dass ein Login-Portal im Weg ist.
cat > "$DNSMASQ_CONF" << EOF
# OWLP Hotspot — erzeugt automatischen Browser-Popup auf verbundenen Geräten
interface=$IFACE
bind-interfaces
dhcp-range=$DHCP_START,$DHCP_END,255.255.255.0,1h
dhcp-option=3,$HOTSPOT_IP
dhcp-option=6,$HOTSPOT_IP
address=/#/$HOTSPOT_IP
no-resolv
EOF
echo "  → dnsmasq: DHCP $DHCP_START–$DHCP_END, alle DNS → $HOTSPOT_IP"

# ── Dienste starten ───────────────────────────────────────────────────────────
echo ""
echo "  Starte dnsmasq..."
systemctl start dnsmasq

echo "  Starte hostapd..."
systemctl unmask hostapd 2>/dev/null || true
hostapd -B "$HOSTAPD_CONF" -P "$HOSTAPD_PID"
sleep 1

if ip link show "$IFACE" | grep -q "UP"; then
    echo "  ✓ Hotspot läuft"
else
    echo "  Warnung: Interface $IFACE scheint nicht aktiv."
    echo "  Bitte prüfen: ip link show $IFACE"
fi

# ── OWLP-Server finden und starten ───────────────────────────────────────────
OWLP_SERVER=""
for CANDIDATE in \
    "$SCRIPT_DIR/signaling_server.py" \
    "$SCRIPT_DIR/../05-genesis-stick/signaling_server.py"; do
    if [[ -f "$CANDIDATE" ]]; then
        OWLP_SERVER="$(realpath "$CANDIDATE")"
        break
    fi
done

if [[ -z "$OWLP_SERVER" ]]; then
    echo ""
    echo "  OWLP-Server nicht gefunden. Manuell starten:"
    echo "    sudo python3 /pfad/zu/signaling_server.py $OWLP_PORT /pfad/zu/web/"
    echo ""
    echo "============================================"
    echo "  Hotspot läuft — Server noch nicht gestartet."
    echo "  WLAN-Name: $SSID  •  Kein Passwort"
    echo "============================================"
    # Warten bis Ctrl+C
    while true; do sleep 1; done
fi

OWLP_DIR="$(dirname "$OWLP_SERVER")"

echo ""
echo "============================================"
echo "  Hotspot bereit!"
echo ""
echo "  WLAN-Name:  $SSID"
echo "  Kein Passwort — einfach verbinden"
echo ""
echo "  Verbundene Geräte öffnen automatisch"
echo "  die OWLP-Willkommensseite."
echo "============================================"
echo ""

# Port 80 braucht root — exec ersetzt diese Shell durch den Server-Prozess
exec python3 "$OWLP_SERVER" "$OWLP_PORT" "$OWLP_DIR"
