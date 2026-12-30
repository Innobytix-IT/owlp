"""
OWLP Meshtastic/LoRa-Transport.

Schmalband-Kanal über LoRa-Funk. Brückt zu vorhandener meshtastic_bridge.py
via der signaling.php bruecke/bruecke_raus Mechanik, oder direkt über
serielle Verbindung wenn die meshtastic Python-Bibliothek installiert ist.

Bandbreite: ~200 bps (LoRa SF10, 250kHz BW — typisch Meshtastic)
Latenz:     ~500ms bis mehrere Sekunden
Reichweite: 2–40 km (abhängig von Gelände und Antenne)

Nur Textnachrichten — keine WebRTC-Signaling-Pakete (zu groß).
"""

import json
import threading
import time
import urllib.request
from typing import Optional

from .basis import BasisTransport, OWLPNachricht

# Textbudget, nicht Paketgröße. Die Kette dahinter (Nachtrag E §E.2.3):
#   228 Byte  LoRa-Paket gesamt (Meshtastic-Hardlimit)
#  − 18 Byte  OWLP-SB-v1-Kopf
#  = 210 Byte fuer den Text
# Bis 08/2026 standen hier 200 ohne Herleitung — eine dritte Zahl neben
# 228 und 237, die niemand mehr zuordnen konnte. Wer sie aendert, muss
# `schmal_pack()` in meshtastic_bridge.py mitziehen (dort ebenfalls 210).
MAX_NACHRICHT_BYTES = 210
POLL_INTERVAL_S     = 5     # Meshtastic ist langsam — häufigeres Pollen schadet dem Kanal


class MeshtasticTransport(BasisTransport):
    """
    LoRa/Meshtastic-Kanal über die vorhandene Bridge-Infrastruktur.

    bruecke_url: URL der lokalen signaling.php für bruecke/bruecke_raus
    """

    def __init__(self, bruecke_url: str, stick_name: str = "Genesis-Stick"):
        super().__init__("LoRa/Meshtastic")
        self._bruecke_url = bruecke_url
        self._stick_name  = stick_name
        self._poll_thread: Optional[threading.Thread] = None
        self._verfuegbar  = False

    # ── BasisTransport ───────────────────────────────────────

    def starten(self) -> bool:
        self._aktiv     = True
        self._verfuegbar = self._bruecke_erreichbar()
        self._poll_thread = threading.Thread(
            target=self._poll_schleife, daemon=True, name="owlp-lora-poll"
        )
        self._poll_thread.start()
        return self._verfuegbar

    def stoppen(self):
        self._aktiv = False

    def senden(self, nachricht: OWLPNachricht) -> bool:
        if not self._verfuegbar:
            return False

        # LoRa-Pakete sind klein — Nachricht kürzen wenn nötig
        text = nachricht.inhalt
        if len(text.encode()) > MAX_NACHRICHT_BYTES:
            text = text.encode()[:MAX_NACHRICHT_BYTES - 3].decode(errors='ignore') + '…'

        payload = {
            'from':        nachricht.absender,
            'text':        text,
            'channel':     nachricht.kanal,
            'sender_name': self._stick_name,
            'msg_id':      nachricht.msg_id,
            'timestamp':   nachricht.zeitstempel,
        }
        return self._http_post(
            self._bruecke_url + '?action=bruecke_raus',
            {'methode': 'ablegen', **payload}
        )

    def verfuegbar(self) -> bool:
        return self._verfuegbar and self._aktiv

    def bandbreite_bytes_s(self) -> int:
        return 25   # ~200 bps / 8 bit pro Byte = ~25 Byte/s Nutzlast

    def latenz_ms(self) -> int:
        return 800  # LoRa ist langsam aber zuverlässig

    # ── Intern ──────────────────────────────────────────────

    def _poll_schleife(self):
        """Prüft laufend, ob die Brücke erreichbar ist.

        Warum hier NICHT empfangen wird
        -------------------------------
        Bis 2026-08-04 leerte diese Schleife `bruecke_raus` und reichte den
        Inhalt als eingehende Nachrichten an den Router weiter. Das war in
        zweifacher Hinsicht falsch, und beide Fehler sind erst zusammen
        sichtbar:

        1. `bruecke_raus` ist die AUSGEHENDE Warteschlange — genau die, die
           `senden()` acht Zeilen weiter oben befüllt. Der Transport las also
           seine eigenen abgehenden Nachrichten zurück und meldete sie als
           empfangen. Eine Nachricht Richtung Funk wäre als Funkempfang im
           Netz wieder aufgetaucht.

        2. `meshtastic_bridge.py` pollt dieselbe Warteschlange, um sie
           tatsächlich über LoRa zu senden. Zwei Abholer an einer Schlange,
           die beim Lesen geleert wird — wer zuerst kommt, nimmt alles. Jede
           vom Transport abgefangene Nachricht wurde nie gefunkt.

        Aufgefallen ist es nie, weil zwei andere Fehler es verdeckten: Der
        GET-Aufruf mit `methode` in der Query lieferte auf den Stick-Servern
        ohnehin nichts, und der Konstruktor darunter warf einen TypeError
        (Feld `typ` statt `kategorie`), den ein blankes `except` verschluckte.
        Drei Fehler, die sich gegenseitig unsichtbar machten.

        Für den Empfang von LoRa gibt es derzeit keinen Endpunkt, den ein
        Nicht-Browser abfragen könnte: `meshtastic_bridge.py` speist über
        `?action=bruecke` ein, und der Server verteilt das ausschließlich als
        `relay_messages` an registrierte Browser-Peers. Diese Lücke zu
        schließen heißt, dem Server einen neuen Endpunkt zu geben — das ist
        ein Entwurf, keine Fehlerbehebung, und steht als **A11** im
        Projektplan. Bis dahin ist dieser Transport bewusst nur sendend.
        """
        while self._aktiv:
            self._verfuegbar = self._bruecke_erreichbar()
            time.sleep(POLL_INTERVAL_S)

    def _bruecke_erreichbar(self) -> bool:
        # Nicht nur "irgendeine Antwort" — eine Fehlerseite ist auch eine
        # Antwort. Der Server sagt bei ?action=stats ausdruecklich ok:true.
        try:
            raw = self._http_get(self._bruecke_url + '?action=stats')
            return bool(raw and json.loads(raw).get('ok'))
        except Exception:
            return False

    def _http_post(self, url: str, daten: dict) -> bool:
        """True nur, wenn der Server die Nachricht auch ANGENOMMEN hat.

        Vorher stand hier `return r.status == 200`. Der Server antwortet auf
        eine abgelehnte Nachricht aber mit HTTP 200 und `{"ok": false}` —
        etwa wenn `from` oder `text` fehlt. Der Router hielt sie damit für
        zugestellt und legte sie nicht in den Store-and-Forward-Puffer.
        Über LoRa wiegt das schwerer als anderswo: Dieser Weg ist oft der
        letzte, der noch geht.
        """
        try:
            body = json.dumps(daten).encode()
            req  = urllib.request.Request(
                url, data=body,
                headers={'Content-Type': 'application/json'}
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                antwort = json.loads(r.read().decode('utf-8', errors='replace'))
                return bool(antwort.get('ok'))
        except Exception:
            return False

    def _http_get(self, url: str) -> Optional[str]:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                return r.read().decode()
        except Exception:
            return None
