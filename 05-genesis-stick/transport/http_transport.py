"""
OWLP HTTP-Transport (WiFi / LAN / Internet).

Schnellster und standardmäßiger Kanal. Nutzt die vorhandene signaling.php:
  - Ausgehend:  POST ?action=bruecke        → verteilt an lokale Browser-Clients
  - Ausgehend:  POST ?action=bruecke (fern) → direkt an anderen Stick
  - Eingehend:  GET  ?action=bruecke_raus   → Nachrichten die Browser gesendet haben

Für Stick-zu-Stick-Kommunikation postet dieser Transport direkt an die
signaling.php des Ziel-Sticks — kein Umweg über einen zentralen Server.

Bandbreite: ~10 Mbit/s (typisch für LAN/WiFi)
Latenz:     ~5ms lokal, ~50ms Internet
"""

import json
import threading
import time
import urllib.request
import urllib.error
from typing import Optional

from .basis import BasisTransport, OWLPNachricht

POLL_INTERVAL_S = 3     # Sekunden zwischen eingehenden Abfragen
HTTP_TIMEOUT_S  = 5     # Timeout pro HTTP-Request


class HTTPTransport(BasisTransport):
    """
    WiFi/LAN/Internet-Transport über signaling.php.

    lokale_url:   URL der eigenen signaling.php (z.B. http://localhost:8080/signaling.php)
    partner_urls: Liste anderer Sticks (z.B. ["https://innobytix-it.de/owlp/signaling.php"])
    stick_name:   Absendername für Nachrichten an Browser
    """

    def __init__(self, lokale_url: str, partner_urls: list[str],
                 stick_name: str = "Genesis-Stick",
                 partner_tokens: Optional[dict[str, str]] = None):
        super().__init__("HTTP/WiFi")
        self._lokale_url   = lokale_url
        self._partner_urls = partner_urls
        self._stick_name   = stick_name
        # Brücken-Token je Partner-URL. Der Brücken-Endpunkt eines fremden
        # Sticks ist seit H8 (2026-08-04) nicht mehr offen — er verlangt
        # Loopback oder das Geheimnis aus seiner `bruecke_token.txt`. Das ist
        # das Geheimnis des EMPFAENGERS, wir koennen es nicht selbst erzeugen;
        # es muss aus der Konfiguration kommen. Ohne Eintrag wird der Partner
        # abgewiesen — dann sagen wir das laut, statt es zu verschlucken.
        self._partner_tokens = partner_tokens or {}
        self._poll_thread: Optional[threading.Thread] = None
        self._erreichbar   = False
        self._letzter_check = 0.0
        # Fehlschläge je Partner nur einmal melden, nicht bei jeder Nachricht.
        self._gemeldet: set[str] = set()

    # ── BasisTransport ───────────────────────────────────────

    def starten(self) -> bool:
        self._aktiv = True
        self._erreichbar = self._pruefen()
        self._poll_thread = threading.Thread(
            target=self._poll_schleife, daemon=True, name="owlp-http-poll"
        )
        self._poll_thread.start()
        return True  # HTTP ist immer startbereit

    def stoppen(self):
        self._aktiv = False

    def senden(self, nachricht: OWLPNachricht) -> bool:
        """
        Sendet an lokale Browser UND alle bekannten Partner-Sticks.
        Gibt True zurück wenn mindestens eine Zustellung gelang.
        """
        erfolg = False

        # 1. Lokale Browser über bruecke benachrichtigen
        payload = {
            'msg': {
                'from':        nachricht.absender,
                'text':        nachricht.inhalt,
                'channel':     nachricht.kanal,
                'sender_name': self._stick_name,
                'msg_id':      nachricht.msg_id,
                'timestamp':   nachricht.zeitstempel,
            }
        }
        if self._zugestellt(self._lokale_url + '?action=bruecke', payload):
            erfolg = True

        # 2. Partner-Sticks direkt ansprechen
        for url in self._partner_urls:
            eigen = dict(payload)
            token = self._partner_tokens.get(url)
            if token:
                eigen['token'] = token
            if self._zugestellt(url + '?action=bruecke', eigen, token):
                erfolg = True

        return erfolg

    def _zugestellt(self, url: str, payload: dict,
                    token: Optional[str] = None) -> bool:
        """Sendet und prüft, ob der Server die Nachricht auch ANGENOMMEN hat.

        Der Unterschied ist nicht akademisch: `signaling.php` antwortet auf
        eine abgelehnte Nachricht mit HTTP 200 und `{"ok": false}`. Wer nur
        den Statuscode prüft, hält jede Ablehnung für eine Zustellung — und
        der Router legt sie dann nicht in den Store-and-Forward-Puffer,
        sondern hakt sie ab. Die Nachricht ist weg, und niemand weiß es.
        """
        antwort, status = self._http_post(url, payload)
        if antwort is not None and antwort.get('ok'):
            self._gemeldet.discard(url)
            return True

        # Einmal je Partner melden, nicht bei jeder Nachricht — sonst
        # ertrinkt das Log und die Meldung wird übersehen.
        if url not in self._gemeldet:
            self._gemeldet.add(url)
            if status == 403:
                hinweis = ('Token fehlt oder stimmt nicht. Der Brücken-Endpunkt '
                           'ist seit H8 abgesichert; das Geheimnis steht in der '
                           '`bruecke_token.txt` des EMPFAENGERS und muss hier '
                           'als partner_tokens[url] hinterlegt werden.'
                           if not token else
                           'Token wurde mitgeschickt, aber abgelehnt.')
                print(f"[HTTP-Transport] Partner {url} weist ab (403). {hinweis}")
            elif antwort is not None:
                print(f"[HTTP-Transport] {url} hat abgelehnt: "
                      f"{antwort.get('fehler', 'ohne Begruendung')}")
            else:
                print(f"[HTTP-Transport] {url} nicht erreichbar.")
        return False

    def verfuegbar(self) -> bool:
        # Alle 30s neu prüfen
        if time.time() - self._letzter_check > 30:
            self._erreichbar = self._pruefen()
            self._letzter_check = time.time()
        return self._erreichbar

    def bandbreite_bytes_s(self) -> int:
        return 1_250_000  # ~10 Mbit/s

    def latenz_ms(self) -> int:
        return 10

    # ── Intern ──────────────────────────────────────────────

    def _poll_schleife(self):
        """Holt Nachrichten von Browser-Clients ab (bruecke_raus).

        Warum POST mit Body und nicht GET mit Query-Parameter
        ----------------------------------------------------
        Bis 2026-08-04 stand hier:

            GET ?action=bruecke_raus&methode=abholen

        Diese Form funktionierte NUR gegen `signaling.php`, und auch dort nur,
        weil deren H8-Schranke den Query-Parameter nicht sah — der Aufruf kam
        also an der Absicherung vorbei. Auf dem Genesis-Stick läuft aber gar
        kein PHP, sondern `signaling_server.py` bzw. `.go`; die beiden lesen
        `methode` ausschließlich aus dem Body. Dort landete der Aufruf im
        Zweig "ablegen", bekam `{"ok": false}` zurück und lieferte still
        nichts — Ausgangsrichtung tot, ohne eine einzige Fehlermeldung.

        Die POST-Form mit `{"methode": "abholen"}` im Body funktioniert auf
        allen drei Servern gleich und geht durch die Schranke, statt an ihr
        vorbei (lokal ist Loopback, also erlaubt).
        """
        while self._aktiv:
            try:
                antwort, _ = self._http_post(
                    self._lokale_url + '?action=bruecke_raus',
                    {'methode': 'abholen'})
                if antwort and antwort.get('ok'):
                    daten = antwort
                    for eintrag in daten.get('nachrichten', []):
                        try:
                            msg = OWLPNachricht(
                                # Feld heißt seit 08/2026 'kategorie'. Hier stand
                                # weiter 'typ' — ein TypeError, den das
                                # `except Exception: pass` unten verschluckte:
                                # jede Browser-Nachricht verschwand lautlos.
                                kategorie  = 'chat',
                                # 'general', nicht 'allgemein' — der Kanalname
                                # steht so auf dem Draht (Spec §13.4). Mit dem
                                # deutschen Namen landet die Nachricht beim
                                # Empfänger in einem eigenen, leeren Kanal.
                                kanal      = eintrag.get('channel', 'general'),
                                absender   = eintrag.get('from', ''),
                                inhalt     = eintrag.get('text', ''),
                                msg_id     = eintrag.get('msg_id', ''),
                                zeitstempel= int(eintrag.get('ts', time.time()) * 1000),
                            )
                            self._liefere_ein(msg)
                        except Exception:
                            pass
            except Exception:
                pass
            time.sleep(POLL_INTERVAL_S)

    def _pruefen(self) -> bool:
        try:
            raw = self._http_get(self._lokale_url + '?action=stats')
            return bool(raw and json.loads(raw).get('ok'))
        except Exception:
            return False

    def _http_post(self, url: str, daten: dict) -> tuple[Optional[dict], Optional[int]]:
        """POST mit JSON-Body.

        Gibt (Antwort, HTTP-Status) zurück. Die Antwort ist None, wenn der
        Server nicht erreichbar war oder etwas anderes als JSON schickte —
        der Status kann trotzdem gesetzt sein (z.B. 403 mit JSON-Text).
        Der Aufrufer muss beides auswerten: HTTP 200 heißt nur, dass die
        Anfrage ankam, nicht dass sie angenommen wurde.
        """
        kopf = {'Content-Type': 'application/json'}
        # Token zusätzlich als Kopfzeile — signaling.php akzeptiert beides
        # (X-OWLP-Bruecke oder Feld "token"), und bei GET-artigen Aufrufen
        # ohne Body ist die Kopfzeile der einzige Weg.
        if isinstance(daten, dict) and daten.get('token'):
            kopf['X-OWLP-Bruecke'] = str(daten['token'])
        try:
            req = urllib.request.Request(
                url, data=json.dumps(daten).encode(), headers=kopf)
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
                roh = r.read().decode('utf-8', errors='replace')
                try:
                    return json.loads(roh), r.status
                except ValueError:
                    return None, r.status
        except urllib.error.HTTPError as e:
            # 403 vom Brücken-Endpunkt ist der wichtigste Fall — den will der
            # Aufrufer unterscheiden können, statt ihn als "offline" zu lesen.
            try:
                return json.loads(e.read().decode('utf-8', errors='replace')), e.code
            except Exception:
                return None, e.code
        except Exception:
            return None, None

    def _http_get(self, url: str) -> Optional[str]:
        try:
            with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as r:
                return r.read().decode()
        except Exception:
            return None
