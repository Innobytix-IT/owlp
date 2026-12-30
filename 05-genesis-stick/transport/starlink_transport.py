"""
OWLP Starlink/Satellit-Transport.

Satelliteninternet als globaler Rückkanal wenn alles andere ausfällt.
Starlink: ~20–100 ms Latenz (Low Earth Orbit), ~50 Mbit/s Downstream.

Implementierung: Starlink selbst liefert normales Internet — der HTTP-Transport
übernimmt die eigentliche Übertragung. Dieser Transport überwacht nur ob
Starlink die aktive Verbindung ist und meldet es dem Router.

Warum ein eigener Transport:
  - Router-Logik: Starlink ist teuer (Datenvolumen) → niedrigere Priorität
    als lokales LAN, aber höher als LoRa oder Packet Radio
  - Zukunft: Starlink Direct-to-Cell (2025+) ermöglicht Direktverbindung
    ohne Bodenstationsinfrastruktur — dann eigener Kanal sinnvoll

Bandbreite: ~6.250.000 bps (~50 Mbit/s)
Latenz:     25 ms (LEO) bis 600 ms (GEO/Starlink unter Last)
Abdeckung:  global (außer Pole)

Status: IMPLEMENTIERUNG AUSSTEHEND
  → Erkennung: netstat / ip route zeigt Starlink-Gateway (192.168.100.x)
  → Zukünftig: Starlink gRPC API für Verbindungsstatus
"""

import threading
import time
from typing import Optional

from .basis import BasisTransport, OWLPNachricht


CHECK_INTERVAL_S = 60  # Starlink-Status seltener prüfen (teuer)


class StarlinkTransport(BasisTransport):
    """
    Satellit-Transport über Starlink-Verbindung.

    Delegiert tatsächliches Senden/Empfangen an den HTTP-Transport —
    dieser Transport ist rein für Erkennung und Priorisierung zuständig.

    http_transport: Referenz auf den laufenden HTTPTransport,
                    der die Netzwerkverbindung nutzt.
    """

    def __init__(self, http_transport: Optional[object] = None):
        super().__init__("Starlink (Satellit)")
        self._http        = http_transport
        self._starlink_da = False
        self._check_thread: Optional[threading.Thread] = None

    # ── BasisTransport ───────────────────────────────────────

    def starten(self) -> bool:
        self._aktiv = True
        self._starlink_da = self._starlink_erkennen()
        self._check_thread = threading.Thread(
            target=self._check_schleife, daemon=True,
            name="owlp-starlink-check"
        )
        self._check_thread.start()
        return self._starlink_da

    def stoppen(self):
        self._aktiv = False

    def senden(self, nachricht: OWLPNachricht) -> bool:
        if not self.verfuegbar():
            return False
        if self._http:
            return self._http.senden(nachricht)
        return False

    def verfuegbar(self) -> bool:
        return self._starlink_da and self._aktiv

    def bandbreite_bytes_s(self) -> int:
        return 6_250_000  # ~50 Mbit/s Starlink-Durchschnitt

    def latenz_ms(self) -> int:
        return 40  # LEO ist deutlich besser als GEO (600ms)

    # ── Intern ──────────────────────────────────────────────

    def _check_schleife(self):
        while self._aktiv:
            time.sleep(CHECK_INTERVAL_S)
            self._starlink_da = self._starlink_erkennen()

    def _starlink_erkennen(self) -> bool:
        """
        Erkennt ob Starlink die aktive Route ist.

        Starlink-Dish hat Standard-Gateway 192.168.100.1.
        TODO: Starlink gRPC API (port 9200 auf 192.168.100.1) für
              Signalqualität, Tilt, Obstruktionen etc.
        """
        try:
            import subprocess
            # Windows: route print
            result = subprocess.run(
                ['route', 'print', '0.0.0.0'],
                capture_output=True, text=True, timeout=3
            )
            # Starlink Gateway ist typisch 192.168.100.1
            return '192.168.100.1' in result.stdout
        except Exception:
            pass

        try:
            # Linux: ip route
            import subprocess
            result = subprocess.run(
                ['ip', 'route', 'show', 'default'],
                capture_output=True, text=True, timeout=3
            )
            return '192.168.100.1' in result.stdout
        except Exception:
            return False
