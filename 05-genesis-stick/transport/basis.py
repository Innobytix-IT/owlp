"""
OWLP Transport-Basisklasse.

Jeder Kanal (WiFi, LoRa, Packet Radio, Satellit, ...) implementiert
dieses Interface. Der Router darüber weiß nichts über das physische Medium —
er sieht nur OWLPNachricht rein und raus.
"""

import json
import time
import uuid
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class OWLPNachricht:
    """
    Transportneutrale Nachricht zwischen OWLP-Knoten.

    Dieselbe Struktur wandert über WiFi, LoRa, Kurzwelle oder Satellit —
    der Transport verändert den Inhalt nicht, nur das Trägersignal.
    """
    # Kanalnamen sind dieselben wie auf dem Draht (Browser, Brücke, Spec
    # §13.4) — nicht eindeutschen. 'allgemein' hieß der Allgemein-Kanal
    # bis 08/2026 nur hier; er heißt überall sonst 'general', und eine
    # Nachricht mit dem falschen Namen landet beim Empfänger in einem
    # eigenen, leeren Kanal statt im gemeinten.
    # 'kategorie' beschreibt die ART der Nachricht, 'kanal' das THEMA.
    # Bis 08/2026 hiess das Feld 'typ' — zwei Probleme auf einmal:
    #   1. 'typ' klang nach dem 'type' aus §5 der Spec (chat_broadcast,
    #      compute_request …). Das ist eine andere Achse.
    #   2. 'notfall' stand als Wert in BEIDEN Feldern. Dasselbe Wort meinte
    #      eine Zeile auseinander zwei verschiedene Dinge.
    # Der Notfall ist ein Kanal, keine Kategorie — siehe §15.4 der Spec.
    # Alter Feldname wird beim Einlesen weiter angenommen (§14.4).
    kategorie:   str    # "chat" | "heartbeat" | "signal" | "ki"
    kanal:       str    # "general" | "notfall" | "meshtastic" | "lagebericht"
                        #  | "viertel" | "national" | "global"
    absender:    str    # Peer-ID oder Stick-Name
    inhalt:      str    # JSON-String oder Rohtext
    prioritaet:  int  = 5     # 1=Notfall (alle Kanäle), 5=Normal, 10=Bulk
    ttl:         int  = 8     # Max. Weiterleitungssprünge (§3: Vorgabe 8, max 16)
    msg_id:      str  = field(default_factory=lambda: uuid.uuid4().hex[:16])
    zeitstempel: int  = field(default_factory=lambda: int(time.time() * 1000))

    def zu_json(self) -> str:
        return json.dumps(self.__dict__, ensure_ascii=False)

    @staticmethod
    def von_json(raw: str) -> 'OWLPNachricht':
        d = json.loads(raw)
        # Alter Feldname wird weiter angenommen (§14.4: Alias beim Empfang,
        # gesendet wird nur der neue). Die Zeile darf erst weg, wenn keine
        # alten Knoten mehr laufen — sie kostet nichts.
        if "typ" in d and "kategorie" not in d:
            d["kategorie"] = d.pop("typ")
        # Frueher konnte 'notfall' als Kategorie ankommen. Der Notfall ist
        # ein Kanal; die Nachricht wandert entsprechend um, statt verworfen
        # zu werden.
        #
        # Ein ausdruecklich mitgeschickter Kanal gewinnt — nur wenn keiner
        # dabei ist, wird 'notfall' daraus. Die Dringlichkeit geht in beiden
        # Faellen mit (prioritaet=1, also ueber alle Wege gleichzeitig):
        # Lieber im falschen Reiter ankommen als gar nicht.
        #
        # Im Baum erzeugt niemand 'typ=notfall' — die alte Dokumentation
        # liess den Wert zu, ein Absender dafuer existierte nie. Diese
        # Behandlung ist Vorsorge, kein Umbau eines laufenden Pfades.
        if d.get("kategorie") == "notfall":
            d["kategorie"] = "chat"
            d.setdefault("kanal", "notfall")
            d.setdefault("prioritaet", 1)
        # Unbekannte Felder ignorieren (Vorwärtskompatibilität)
        bekannte = OWLPNachricht.__dataclass_fields__.keys()
        return OWLPNachricht(**{k: v for k, v in d.items() if k in bekannte})

    def __repr__(self):
        return f"[{self.kanal}/{self.kategorie}] {self.absender}: {self.inhalt[:60]}"


class BasisTransport(ABC):
    """
    Abstrakte Basisklasse für alle OWLP-Transporte.

    Unterklassen implementieren starten/stoppen/senden/verfuegbar
    und rufen self._liefere_ein() auf wenn eine Nachricht ankommt.
    """

    def __init__(self, name: str):
        self.name = name
        self._aktiv = False
        self._cb: Optional[Callable[[OWLPNachricht], None]] = None
        self._lock = threading.Lock()

    def bei_empfang(self, callback: Callable[[OWLPNachricht], None]):
        self._cb = callback

    # ── Pflichtmethoden ──────────────────────────────────────

    @abstractmethod
    def starten(self) -> bool:
        """Startet den Transport. True = erfolgreich."""

    @abstractmethod
    def stoppen(self):
        """Stoppt den Transport sauber."""

    @abstractmethod
    def senden(self, nachricht: OWLPNachricht) -> bool:
        """Sendet eine Nachricht. True = zugestellt."""

    @abstractmethod
    def verfuegbar(self) -> bool:
        """True wenn dieser Transport aktuell nutzbar ist."""

    @abstractmethod
    def bandbreite_bytes_s(self) -> int:
        """Geschätzte Bandbreite in **Byte pro Sekunde**.

        Hieß bis 08/2026 `bandbreite_bps()` und lieferte trotzdem Byte/s —
        die Ausgabe schrieb „bps" dazu, was um den Faktor 8 danebenlag
        (Packet Radio erschien als „37 bps" statt 300 bit/s). Der Name
        sagt die Einheit jetzt selbst; wer in bit/s rechnet, multipliziert
        mit 8.
        """

    @abstractmethod
    def latenz_ms(self) -> int:
        """Geschätzte Latenz in Millisekunden (Einweg)."""

    # ── Abgeleitete Eigenschaften ────────────────────────────

    def prioritaet(self) -> float:
        """
        Niedrigere Zahl = bevorzugter Transport.
        Berechnet aus Latenz und Bandbreite: schneller + breiter = besser.
        """
        if not self.verfuegbar():
            return float('inf')
        bw = max(self.bandbreite_bytes_s(), 1)
        lt = max(self.latenz_ms(), 1)
        return lt / bw  # ms pro Byte: niedrig ist gut

    # ── Hilfsmethoden für Unterklassen ──────────────────────

    def _liefere_ein(self, nachricht: OWLPNachricht):
        """Leitet eine empfangene Nachricht an den Router weiter."""
        if self._cb:
            try:
                self._cb(nachricht)
            except Exception:
                pass

    def __repr__(self):
        symbol = "✅" if self.verfuegbar() else "❌"
        bw = self.bandbreite_bytes_s()
        bw_str = f"{bw//1000}k" if bw >= 1000 else f"{bw}"
        return f"{symbol} {self.name:20s}  {bw_str} B/s  {self.latenz_ms()}ms"
