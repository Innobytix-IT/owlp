"""
OWLP Bluetooth-Transport (BLE Mesh / Classic).

Sehr kurze Reichweite (10–30 m), aber kein WiFi-Access-Point nötig.
Nützlich für direkte Gerät-zu-Gerät-Kommunikation auf kurze Distanz —
z.B. Evakuierung in Gebäude wo WLAN ausgefallen ist.

Zwei Modi (zukünftig):
  A. BLE Advertising: passiv — eigene Peer-ID in BLE-Beacons senden,
     Sticks in der Nähe hören zu ohne Verbindungsaufbau
  B. BLE GATT: aktiv — Verbindung aufbauen, Nachrichten übertragen,
     höherer Durchsatz als Advertising

Implementierung: Python bleak-Bibliothek (plattformübergreifend).
                 `pip install bleak` auf dem Genesis-Stick.

Bandbreite: ~27.500 bps (~220 kbit/s BLE 4.2 Data Rate / 8)
Latenz:     ~50 ms (Connection) oder ~100 ms (Advertising)
Reichweite: 10–30 m (Indoor), bis 100 m (Outdoor LoS)

Status: IMPLEMENTIERUNG AUSSTEHEND
  → bleak-Bibliothek installieren
  → BLE GATT Service UUID definieren (OWLP-spezifisch)
  → Android/iOS Companion-App für direkte BLE-Verbindung zu Sticks
"""

import threading
import time
from typing import Optional

from .basis import BasisTransport, OWLPNachricht


OWLP_BLE_UUID    = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"  # Nordic UART (Platzhalter)
MAX_BLE_BYTES    = 512   # BLE MTU Maximum (ATT)
SCAN_INTERVAL_S  = 10    # Sekunden zwischen BLE-Scans


class BluetoothTransport(BasisTransport):
    """
    Bluetooth Low Energy Transport für Nahbereich-Kommunikation.

    stick_name: Gerätename der in BLE-Werbung erscheint
    """

    def __init__(self, stick_name: str = "OWLP-Stick"):
        super().__init__("Bluetooth LE")
        self._stick_name   = stick_name
        self._bleak_da     = False
        self._peers: dict  = {}  # addr → client
        self._lock         = threading.Lock()
        self._scan_thread: Optional[threading.Thread] = None

    # ── BasisTransport ───────────────────────────────────────

    def starten(self) -> bool:
        self._bleak_da = self._bleak_verfuegbar()
        if not self._bleak_da:
            return False
        self._aktiv = True
        self._scan_thread = threading.Thread(
            target=self._scan_schleife, daemon=True,
            name="owlp-ble-scan"
        )
        self._scan_thread.start()
        return True

    def stoppen(self):
        self._aktiv = False
        with self._lock:
            self._peers.clear()

    def senden(self, nachricht: OWLPNachricht) -> bool:
        if not self.verfuegbar():
            return False

        text = nachricht.inhalt
        if len(text.encode()) > MAX_BLE_BYTES:
            text = text.encode()[:MAX_BLE_BYTES - 3].decode(errors='ignore') + '…'

        # TODO: BLE GATT Write an alle verbundenen Peers
        # for addr, client in self._peers.items():
        #     await client.write_gatt_char(OWLP_BLE_UUID, text.encode())
        return False  # bis bleak-Integration fertig ist

    def verfuegbar(self) -> bool:
        return self._bleak_da and self._aktiv

    def bandbreite_bytes_s(self) -> int:
        return 27_500  # ~220 kbit/s / 8

    def latenz_ms(self) -> int:
        return 50

    # ── Intern ──────────────────────────────────────────────

    def _scan_schleife(self):
        """Sucht regelmäßig nach anderen OWLP-BLE-Geräten in der Nähe."""
        while self._aktiv:
            try:
                # TODO: asyncio + bleak scan
                # devices = await BleakScanner.discover(timeout=5)
                # owlp_devs = [d for d in devices if 'OWLP' in (d.name or '')]
                pass
            except Exception:
                pass
            time.sleep(SCAN_INTERVAL_S)

    def _bleak_verfuegbar(self) -> bool:
        try:
            import importlib
            importlib.import_module('bleak')
            return True
        except ImportError:
            return False
