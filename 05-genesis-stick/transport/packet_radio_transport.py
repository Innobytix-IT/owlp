"""
OWLP Packet-Radio-Transport (AX.25 / Kurzwelle / VHF).

Verbindet OWLP mit dem weltweiten Netz der Amateur-Funker.
Reichweite auf Kurzwelle (HF): bis 10.000 km ohne Infrastruktur.

Implementierung über Dire Wolf KISS-TCP (läuft lokal, Port 8001).
Dire Wolf kann mit jedem Soundkarten-Funkgerät betrieben werden.

Bandbreite: ~37 bps (300 bps AX.25 / 8 bit = ~37 Byte/s auf HF)
            ~112 bps (1200 bps AX.25 auf VHF/UHF)
Latenz:     2.000–10.000 ms (Kanal-Zugriff + Ausbreitung)
Reichweite: 50 km (VHF) bis 10.000 km (HF/Kurzwelle)

Status: IMPLEMENTIERUNG AUSSTEHEND
  → packet_bridge.py (08-packet-bruecke/) verbindet sich mit Dire Wolf
  → Dieser Transport wrappte packet_bridge sobald fertig
"""

import threading
import time
from typing import Optional

from .basis import BasisTransport, OWLPNachricht


MAX_FRAME_BYTES   = 256    # AX.25 Nutzlastlimit
POLL_INTERVAL_S   = 8      # Kanal schonen — keine unnötigen Abfragen


class PacketRadioTransport(BasisTransport):
    """
    AX.25/Kurzwelle-Transport über Dire Wolf KISS-TCP.

    kiss_host: Dire Wolf Adresse (Standard: localhost)
    kiss_port: KISS-TCP Port (Standard: 8001)
    rufzeichen: HAM-Rufzeichen des Betreibers (z.B. "DL1ABC-9")
    """

    def __init__(self, kiss_host: str = 'localhost',
                 kiss_port: int = 8001,
                 rufzeichen: str = 'OWLP-1'):
        super().__init__("Packet Radio (AX.25)")
        self._host       = kiss_host
        self._port       = kiss_port
        self._rufzeichen = rufzeichen
        self._socket     = None
        self._poll_thread: Optional[threading.Thread] = None

    # ── BasisTransport ───────────────────────────────────────

    def starten(self) -> bool:
        """Verbindet mit Dire Wolf KISS-TCP."""
        if self._verbinden():
            self._aktiv = True
            self._poll_thread = threading.Thread(
                target=self._empfangs_schleife, daemon=True,
                name="owlp-packet-rx"
            )
            self._poll_thread.start()
            return True
        return False

    def stoppen(self):
        self._aktiv = False
        if self._socket:
            try:
                self._socket.close()
            except Exception:
                pass
            self._socket = None

    def senden(self, nachricht: OWLPNachricht) -> bool:
        if not self.verfuegbar():
            return False

        # Nur Textnachrichten — AX.25 ist schmalbandig.
        # Frueher stand hier ('chat', 'notfall'): 'notfall' war nie eine
        # Kategorie, sondern ein Kanal — die Notfall-Bedingung lief also ins
        # Leere und Notfallmeldungen kamen nur durch, weil sie ohnehin
        # 'chat' waren. Jetzt steht die Absicht da: Text geht raus, und
        # Notfall geht in jedem Fall raus.
        if nachricht.kategorie != 'chat' and nachricht.kanal != 'notfall':
            return False

        text = nachricht.inhalt
        if len(text.encode()) > MAX_FRAME_BYTES:
            text = text.encode()[:MAX_FRAME_BYTES - 3].decode(errors='ignore') + '…'

        # TODO: KISS-Frame aufbauen und senden
        # frame = kiss_encode(self._rufzeichen, 'OWLP', text)
        # self._socket.send(frame)
        return False  # bis packet_bridge.py fertig ist

    def verfuegbar(self) -> bool:
        return self._socket is not None and self._aktiv

    def bandbreite_bytes_s(self) -> int:
        return 37   # 300 bps HF / 8 bit

    def latenz_ms(self) -> int:
        return 5000  # Kanal-Zugriff + Ausbreitung

    # ── Intern ──────────────────────────────────────────────

    def _verbinden(self) -> bool:
        """Verbindung zu Dire Wolf KISS-TCP aufbauen."""
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(3)
            s.connect((self._host, self._port))
            self._socket = s
            return True
        except Exception:
            return False

    def _empfangs_schleife(self):
        """Liest eingehende AX.25-Frames von Dire Wolf."""
        while self._aktiv and self._socket:
            try:
                # TODO: KISS-Frame lesen und dekodieren
                # data = self._socket.recv(512)
                # if data: msg = kiss_decode(data) ...
                time.sleep(POLL_INTERVAL_S)
            except Exception:
                self._socket = None
                # Wiederverbindung versuchen
                time.sleep(30)
                self._verbinden()
