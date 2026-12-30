"""
OWLP Transport-Router.

Verwaltet alle verfügbaren Transporte und entscheidet wer eine
Nachricht trägt. Drei Prinzipien:

  1. Notfall (priorität=1) → alle verfügbaren Kanäle gleichzeitig
  2. Normal               → schnellster verfügbarer Kanal
  3. Kein Kanal offen    → Store-and-Forward: warten bis einer aufmacht

Deduplizierung verhindert dass dieselbe Nachricht mehrfach zugestellt
wird wenn sie über verschiedene Transporte eintrifft.
"""

import json
import os
import threading
import time
from typing import Callable, List, Optional

from .basis import BasisTransport, OWLPNachricht


DEDUPE_FENSTER_S  = 300   # Sekunden in denen msg_id als "gesehen" gilt
SF_MAX_NACHRICHTEN = 500  # Store-and-Forward Puffer-Grenze
SF_RETRY_INTERVAL  = 10   # Sekunden zwischen Wiederholungsversuchen


class TransportRouter:
    """
    Zentrale Verteilstelle für alle OWLP-Transporte.

    Nutzung:
        router = TransportRouter(sf_pfad="store_forward.json")
        router.transport_hinzufuegen(HTTPTransport(...))
        router.transport_hinzufuegen(MeshtasticTransport(...))
        router.bei_empfang(mein_handler)
        router.starten()
        router.senden(OWLPNachricht(...))
    """

    def __init__(self, sf_pfad: Optional[str] = None):
        self._transporte: List[BasisTransport] = []
        self._gesehen:    dict[str, float]     = {}
        self._puffer:     List[OWLPNachricht]  = []
        self._lock        = threading.Lock()
        self._cb: Optional[Callable[[OWLPNachricht, str], None]] = None
        self._laeuft      = False
        self._sf_pfad     = sf_pfad
        self._sf_thread:  Optional[threading.Thread] = None

        if sf_pfad:
            self._puffer_laden()

    # ── Konfiguration ────────────────────────────────────────

    def transport_hinzufuegen(self, t: BasisTransport):
        t.bei_empfang(self._eingehend)
        with self._lock:
            self._transporte.append(t)

    def bei_empfang(self, cb: Callable[[OWLPNachricht, str], None]):
        """cb(nachricht, transport_name) wird bei jeder eingehenden Nachricht aufgerufen."""
        self._cb = cb

    # ── Lebenszykl ───────────────────────────────────────────

    def starten(self) -> int:
        """Startet alle Transporte. Gibt Anzahl erfolgreich gestarteter zurück."""
        self._laeuft = True
        n = 0
        for t in self._transporte:
            try:
                if t.starten():
                    n += 1
            except Exception:
                pass
        self._sf_thread = threading.Thread(
            target=self._sf_schleife, daemon=True, name="owlp-sf"
        )
        self._sf_thread.start()
        return n

    def stoppen(self):
        self._laeuft = False
        for t in self._transporte:
            try:
                t.stoppen()
            except Exception:
                pass
        if self._sf_pfad:
            self._puffer_speichern()

    # ── Senden ──────────────────────────────────────────────

    def senden(self, nachricht: OWLPNachricht) -> bool:
        """
        Routet die Nachricht.
        Gibt True zurück wenn mindestens ein Transport sie angenommen hat.
        False bedeutet: im Store-and-Forward Puffer.
        """
        self._gesehen_merken(nachricht.msg_id)

        verfuegbar = self._sortierte_transporte()

        if not verfuegbar:
            self._puffern(nachricht)
            return False

        if nachricht.prioritaet <= 1:
            # NOTFALL: alle Kanäle gleichzeitig — maximale Redundanz.
            #
            # Bis 08/2026 stand hier ein bedingungsloses `return True`, und
            # `erfolg` wurde gesetzt, aber nie gelesen. Zwei Folgen, beide
            # ausgerechnet auf dem Notfallweg:
            #   1. Eine Notfallmeldung, die KEIN Transport annehmen konnte,
            #      galt als zugestellt.
            #   2. Sie landete dadurch auch nicht im Store-and-Forward-
            #      Puffer — normale Nachrichten wurden gepuffert und später
            #      erneut versucht, Notfallmeldungen nicht.
            # Die dringendste Nachricht war damit die einzige, die still
            # verlorenging.
            ergebnisse = {}
            threads = []
            for t in verfuegbar:
                th = threading.Thread(
                    target=self._sende_an,
                    args=(t, nachricht, ergebnisse),
                    daemon=True
                )
                th.start()
                threads.append(th)
            frist = time.time() + 5
            for th in threads:
                th.join(timeout=max(0.1, frist - time.time()))

            if any(ergebnisse.values()):
                return True
            # Kein Weg hat sie angenommen — aufheben und später erneut
            # versuchen, statt sie fallen zu lassen.
            self._puffern(nachricht)
            return False
        else:
            # Normal: bester Kanal, Fallback auf nächsten
            for t in verfuegbar:
                try:
                    if t.senden(nachricht):
                        return True
                except Exception:
                    continue
            self._puffern(nachricht)
            return False

    # ── Status ──────────────────────────────────────────────

    def status(self) -> list:
        """Gibt den Zustand aller Transporte zurück (für UI und Logging)."""
        return [
            {
                'name':        t.name,
                'verfuegbar':  t.verfuegbar(),
                'bandbreite':  t.bandbreite_bytes_s(),
                'latenz_ms':   t.latenz_ms(),
                'prioritaet':  round(t.prioritaet(), 6),
            }
            for t in self._transporte
        ]

    def puffer_groesse(self) -> int:
        with self._lock:
            return len(self._puffer)

    # ── Intern ──────────────────────────────────────────────

    def _sortierte_transporte(self) -> List[BasisTransport]:
        with self._lock:
            ts = [t for t in self._transporte if t.verfuegbar()]
        return sorted(ts, key=lambda t: t.prioritaet())

    def _sende_an(self, t: BasisTransport, n: OWLPNachricht, ergebnisse: dict = None):
        """Senden über einen Transport; Ergebnis in 'ergebnisse' vermerken.

        Das Ergebnis wird gebraucht, damit der Notfall-Zweig in senden()
        erkennt, ob überhaupt ein Weg funktioniert hat (dict-Zuweisung ist
        in CPython atomar, deshalb kein zusätzliches Schloss nötig).
        """
        ok = False
        try:
            ok = bool(t.senden(n))
        except Exception as e:
            print(f"[Transport] {t.name}: {type(e).__name__}: {e}", flush=True)
        if ergebnisse is not None:
            ergebnisse[t.name] = ok

    def _eingehend(self, nachricht: OWLPNachricht):
        if self._schon_gesehen(nachricht.msg_id):
            return
        self._gesehen_merken(nachricht.msg_id)
        if self._cb:
            try:
                self._cb(nachricht, "")
            except Exception:
                pass

    def _schon_gesehen(self, msg_id: str) -> bool:
        with self._lock:
            return msg_id in self._gesehen

    def _gesehen_merken(self, msg_id: str):
        now = time.time()
        with self._lock:
            self._gesehen[msg_id] = now
            if len(self._gesehen) > 4000:
                grenze = now - DEDUPE_FENSTER_S
                self._gesehen = {k: v for k, v in self._gesehen.items()
                                 if v >= grenze}

    def _puffern(self, nachricht: OWLPNachricht):
        with self._lock:
            self._puffer.append(nachricht)
            if len(self._puffer) > SF_MAX_NACHRICHTEN:
                # Älteste nicht-Notfall-Nachricht entfernen
                for i, m in enumerate(self._puffer):
                    if m.prioritaet > 1:
                        self._puffer.pop(i)
                        break
                else:
                    self._puffer.pop(0)

    def _sf_schleife(self):
        """Versucht regelmäßig gepufferte Nachrichten erneut zu senden."""
        while self._laeuft:
            time.sleep(SF_RETRY_INTERVAL)
            with self._lock:
                if not self._puffer:
                    continue
                batch = list(self._puffer)
                self._puffer = []

            nicht_gesendet = []
            for m in batch:
                m.ttl -= 1
                if m.ttl <= 0:
                    continue  # abgelaufen, verwerfen
                if not self.senden(m):
                    nicht_gesendet.append(m)

            with self._lock:
                # Nicht-gesendete wieder vorne einreihen
                self._puffer = nicht_gesendet + self._puffer

    def _puffer_laden(self):
        """Liest den Store-and-Forward-Puffer von der Platte.

        Zwei Dinge waren hier falsch, beide still:

        1. `OWLPNachricht(**d)` umging die Feld-Aliase aus `von_json()`. Ein
           Puffer, der vor der Umbenennung von `typ` zu `kategorie` (08/2026)
           geschrieben wurde, warf einen TypeError.
        2. Der Versuch stand um die GANZE Liste. Ein einziger unlesbarer
           Eintrag ließ damit alle anderen mit verschwinden — ausgerechnet
           beim Puffer für Nachrichten, die noch niemand zustellen konnte.

        Jetzt Eintrag für Eintrag, über denselben Weg wie beim Empfang vom
        Draht, damit die Alias-Regeln an genau einer Stelle stehen.
        """
        if not self._sf_pfad or not os.path.exists(self._sf_pfad):
            return
        try:
            with open(self._sf_pfad, encoding='utf-8') as f:
                daten = json.loads(f.read())
        except Exception:
            return
        if not isinstance(daten, list):
            return
        geladen, verworfen = [], 0
        for d in daten:
            try:
                geladen.append(OWLPNachricht.von_json(json.dumps(d)))
            except Exception:
                verworfen += 1
        self._puffer = geladen
        if verworfen:
            print(f"[Router] Store-and-Forward: {verworfen} unlesbare "
                  f"Eintraege uebersprungen, {len(geladen)} geladen.")

    def _puffer_speichern(self):
        if not self._sf_pfad:
            return
        try:
            with open(self._sf_pfad, 'w', encoding='utf-8') as f:
                json.dump([m.__dict__ for m in self._puffer], f, ensure_ascii=False)
        except Exception:
            pass
