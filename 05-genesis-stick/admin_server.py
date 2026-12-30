#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
Ilija Admin-Server — Geschützter API-Server für die Modellsteuerung.
Läuft auf Port 8090, im gesamten WLAN erreichbar aber passwortgeschützt.
Session läuft nach 15 Minuten ab — danach erneute Anmeldung nötig.
"""

import json
import os
import time
import secrets
import hashlib
import subprocess
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

STICK_ROOT = Path(__file__).parent.parent
CONFIG_FILE = STICK_ROOT / "config" / "ilija.json"
HASH_FILE = STICK_ROOT / "config" / "admin.hash"
MODELLE_DIR = STICK_ROOT / "modelle"
WISSEN_DIR = STICK_ROOT / "wissen"

SESSION_DAUER = 15 * 60  # 15 Minuten in Sekunden
PORT = 8090

# Fehlversuche je Absender-IP: ip -> (anzahl, sperre_bis)
# Ersetzt das fruehere globale time.sleep(1): Der Server lief single-threaded,
# die "Bremse" hielt also nicht den Angreifer auf, sondern legte den gesamten
# Admin-Server fuer eine Sekunde still — ein Request pro Sekunde genuegte, um
# die Oberflaeche dauerhaft unerreichbar zu machen.
FEHLVERSUCHE_MAX   = 5
SPERRE_SEKUNDEN    = 60

# Aktive Sessions: token -> ablaufzeit
sessions = {}
fehlversuche = {}
_sperre = threading.Lock()      # der Server ist jetzt mehrlaeufig (H5)
laufende_prozesse = {}  # "modell" / "kiwix" -> subprocess

PBKDF2_RUNDEN = 200_000


def passwort_hash_erzeugen(passwort: str) -> dict:
    """Neues Passwort ablegen — IMMER als PBKDF2.

    bcrypt wurde bis 05.08.2026 bevorzugt und sperrte damit Sticks aus: Ein an
    einem Rechner mit bcrypt eingerichteter Stick liess sich an einem Rechner
    ohne bcrypt nicht mehr oeffnen — das richtige Passwort wurde abgelehnt.
    Ausfuehrliche Begruendung in SETUP.py, passwort_hashen(). Beide Stellen
    muessen dasselbe tun, sonst haengt das Ergebnis davon ab, wo das Passwort
    zuletzt gesetzt wurde.

    Vorhandene bcrypt-Hashes werden weiterhin gelesen, nur keine neuen
    geschrieben.
    """
    salt = secrets.token_hex(16)
    abgeleitet = hashlib.pbkdf2_hmac(
        "sha256", passwort.encode(), salt.encode(), PBKDF2_RUNDEN).hex()
    return {"typ": "pbkdf2", "runden": PBKDF2_RUNDEN,
            "hash": salt + ":" + abgeleitet}


def passwort_pruefen(eingabe: str) -> bool:
    if not HASH_FILE.exists():
        return False
    with open(HASH_FILE) as f:
        data = json.load(f)
    typ = data.get("typ", "")

    if typ == "bcrypt":
        # Altbestand: Sticks, die vor dem 05.08.2026 eingerichtet wurden.
        try:
            import bcrypt
            return bcrypt.checkpw(eingabe.encode(), data["hash"].encode())
        except ImportError:
            # Laut melden statt stumm ablehnen — sonst sucht der Betreiber
            # den Fehler beim Passwort. Siehe SETUP.py, passwort_pruefen().
            print("[Admin] admin.hash ist ein bcrypt-Hash, bcrypt fehlt auf "
                  "diesem Rechner. Das Passwort ist NICHT falsch — entweder "
                  "'pip install bcrypt' oder PASSWORT_ZURUECKSETZEN.sh.",
                  flush=True)
            return False

    try:
        salt, gespeichert = data["hash"].split(":", 1)
    except ValueError:
        print("[Admin] admin.hash unlesbar (kein ':' im Hash) — "
              "bitte mit PASSWORT_ZURUECKSETZEN.sh neu setzen.", flush=True)
        return False

    if typ == "pbkdf2":
        runden = int(data.get("runden", PBKDF2_RUNDEN))
        errechnet = hashlib.pbkdf2_hmac(
            "sha256", eingabe.encode(), salt.encode(), runden).hex()
    else:
        # Altbestand: einrundiges SHA-256. Bleibt lesbar, damit vorhandene
        # Sticks nach einem Update nicht aussperren — neue Passwoerter legt
        # passwort_hash_erzeugen() als PBKDF2 ab.
        errechnet = hashlib.sha256((salt + eingabe).encode()).hexdigest()

    # Zeitkonstant vergleichen: '==' auf Zeichenketten bricht beim ersten
    # abweichenden Zeichen ab und verraet ueber die Laufzeit, wie weit man
    # gekommen ist.
    return secrets.compare_digest(errechnet, gespeichert)


def anmeldung_erlaubt(ip: str) -> bool:
    """False, wenn diese IP gerade wegen zu vieler Fehlversuche gesperrt ist."""
    with _sperre:
        anzahl, bis = fehlversuche.get(ip, (0, 0.0))
        return not (anzahl >= FEHLVERSUCHE_MAX and time.time() < bis)


def anmeldung_gescheitert(ip: str):
    with _sperre:
        anzahl, _ = fehlversuche.get(ip, (0, 0.0))
        anzahl += 1
        fehlversuche[ip] = (anzahl, time.time() + SPERRE_SEKUNDEN)


def anmeldung_geglueckt(ip: str):
    with _sperre:
        fehlversuche.pop(ip, None)


def session_erstellen() -> str:
    token = secrets.token_hex(32)
    with _sperre:
        # Abgelaufene mitnehmen. Ohne das waechst die Tabelle unbegrenzt:
        # Ein abgelaufener Eintrag verschwand nur, wenn genau dieses Token
        # noch einmal vorgelegt wurde — was nach Ablauf niemand tut.
        jetzt = time.time()
        for t in [t for t, a in sessions.items() if a <= jetzt]:
            del sessions[t]
        sessions[token] = jetzt + SESSION_DAUER
    return token


def session_gueltig(token: str) -> bool:
    if not token:
        return False
    with _sperre:
        ablauf = sessions.get(token)
        if not ablauf:
            return False
        if time.time() > ablauf:
            del sessions[token]
            return False
    return True


def lade_config():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE) as f:
            return json.load(f)
    return {}


def speichere_config(cfg: dict):
    """
    Konfiguration stromausfallsicher schreiben.

    open(..., "w") kuerzt die Datei sofort. Ein Stromausfall zwischen Kuerzen
    und Schreiben hinterliess eine leere ilija.json — und ohne Konfiguration
    startet start.py nicht ("Keine Konfiguration. Bitte SETUP ausfuehren.").

    Dasselbe Projekt schreibt in owlp2_bbs.fs zweistufig mit Statusbyte und
    CRC, um genau das zu ueberleben (Spec §13.6). Dieselbe Sorgfalt gehoert
    der Datei, ohne die gar nichts startet.
    """
    tmp = CONFIG_FILE.with_suffix(CONFIG_FILE.suffix + ".tmp")
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CONFIG_FILE)   # atomar, auch auf Windows


def system_status():
    cfg = lade_config()
    modelle = []
    for datei in MODELLE_DIR.glob("*.gguf"):
        modelle.append({
            "datei": datei.name,
            "groesse_mb": round(datei.stat().st_size / 1024 / 1024),
            "aktiv": "modell" in laufende_prozesse and
                     laufende_prozesse["modell"].poll() is None
        })
    archive = []
    for datei in WISSEN_DIR.glob("*.zim"):
        archive.append({
            "datei": datei.name,
            "groesse_mb": round(datei.stat().st_size / 1024 / 1024),
            "aktiv": "kiwix" in laufende_prozesse and
                     laufende_prozesse["kiwix"].poll() is None
        })
    return {
        "wlan": cfg.get("wlan_name", "OWLP-Netz"),
        "modell_aktiv": cfg.get("modell_datei"),
        "archiv_aktiv": cfg.get("archiv_datei"),
        "modelle": modelle,
        "archive": archive,
        "llama_laeuft": "modell" in laufende_prozesse and
                        laufende_prozesse["modell"].poll() is None,
        "kiwix_laeuft": "kiwix" in laufende_prozesse and
                        laufende_prozesse["kiwix"].poll() is None,
    }


def erlaubte_origin(handler) -> str:
    """
    Gibt die Origin zurueck, die freigegeben werden darf — sonst ''.

    Die Admin-Oberflaeche (admin.html) wird vom Web-Server auf Port 80/8088
    ausgeliefert, die API laeuft auf 8090. Das sind verschiedene Origins,
    ganz ohne CORS ginge es also nicht.

    Frueher stand hier '*'. Damit konnte **jede** Website, die der Nutzer im
    selben WLAN besucht, Passwortversuche gegen den lokalen Pi schicken und
    die Antwort lesen — die IP zu raten ist bei 192.168.4.1 keine Huerde.

    Jetzt wird nur freigegeben, wer denselben Rechnernamen anspricht wie der
    Server selbst: gleiche Adresse, anderer Port ist erlaubt, fremde Adresse
    nicht.
    """
    origin = handler.headers.get("Origin", "")
    if not origin:
        return ""                      # kein Browser-Cross-Origin → nichts noetig
    host = handler.headers.get("Host", "").rsplit(":", 1)[0].strip("[]").lower()
    try:
        o_host = urlparse(origin).hostname or ""
    except Exception:
        return ""
    return origin if o_host.lower() == host and host else ""


def json_antwort(handler, daten, status=200):
    body = json.dumps(daten, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", len(body))
    origin = erlaubte_origin(handler)
    if origin:
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")
    handler.end_headers()
    handler.wfile.write(body)


class AdminHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Kein Log-Spam

    def do_OPTIONS(self):
        self.send_response(200)
        origin = erlaubte_origin(self)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Session")
        self.end_headers()

    def _body(self):
        laenge = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(laenge)) if laenge else {}

    def _session_ok(self):
        token = self.headers.get("X-Session", "")
        return session_gueltig(token)

    def do_POST(self):
        pfad = urlparse(self.path).path

        # ── Login ──────────────────────────────────────────────────────────
        if pfad == "/admin/login":
            ip = self.client_address[0] if self.client_address else "?"
            if not anmeldung_erlaubt(ip):
                json_antwort(self, {"ok": False,
                                     "fehler": "Zu viele Fehlversuche — "
                                               "bitte eine Minute warten"}, 429)
                return
            body = self._body()
            pw = body.get("passwort", "")
            if passwort_pruefen(pw):
                anmeldung_geglueckt(ip)
                token = session_erstellen()
                json_antwort(self, {"ok": True, "token": token,
                                     "ablauf_minuten": 15})
            else:
                # Absenderbezogen sperren statt global schlafen: Die alte
                # Bremse (time.sleep(1)) bremste im single-threaded Server
                # nicht den Angreifer, sondern alle anderen mit.
                anmeldung_gescheitert(ip)
                json_antwort(self, {"ok": False,
                                     "fehler": "Falsches Passwort"}, 401)
            return

        # ── Ab hier: Session prüfen ────────────────────────────────────────
        if not self._session_ok():
            json_antwort(self, {"ok": False, "fehler": "Nicht angemeldet"}, 401)
            return

        cfg = lade_config()
        plattform = __import__("platform").system()
        tools = STICK_ROOT / "tools"

        if pfad == "/admin/modell/starten":
            body = self._body()
            datei = str(body.get("datei", cfg.get("modell_datei", "")))
            # Der Name kommt aus dem Request. Ohne Pruefung genuegte ein
            # absoluter Pfad: pathlib laesst den rechten Teil den linken
            # ueberschreiben, MODELLE_DIR / "/etc/shadow" ergibt "/etc/shadow"
            # — und der Wert landet als --model in einem Popen und in der
            # Konfigurationsdatei.
            if (not datei or "/" in datei or "\\" in datei
                    or datei.startswith(".") or not datei.endswith(".gguf")):
                json_antwort(self, {"ok": False,
                                     "fehler": "Ungueltiger Modellname"}, 400)
                return
            pfad_modell = MODELLE_DIR / datei
            try:
                if not pfad_modell.resolve().is_relative_to(MODELLE_DIR.resolve()):
                    raise ValueError
            except (ValueError, OSError):
                json_antwort(self, {"ok": False,
                                     "fehler": "Ungueltiger Modellname"}, 400)
                return
            if not pfad_modell.exists():
                json_antwort(self, {"ok": False, "fehler": "Modell nicht gefunden"})
                return
            if "modell" in laufende_prozesse:
                laufende_prozesse["modell"].terminate()
            _mach = __import__("platform").machine().lower()
            if plattform == "Windows":
                bin_name = "llama-win/llama-server.exe"
            elif plattform == "Darwin":
                bin_name = "llama-macos-arm64/llama-server" if _mach in ("aarch64", "arm64") \
                    else "llama-macos-x64/llama-server"
            else:
                bin_name = "llama-linux-arm64/llama-server" if _mach in ("aarch64", "arm64") \
                    else "llama-linux-x64/llama-server"
            llama_bin = tools / bin_name
            if not llama_bin.exists():
                json_antwort(self, {"ok": False,
                                     "fehler": "llama.cpp nicht gefunden"})
                return
            if plattform != "Windows":
                llama_bin.chmod(0o755)
            # --host 0.0.0.0 und --ctx-size 4096 wie in start.py.
            #
            # Hier stand 127.0.0.1 und 2048. Der Browser spricht llama-server
            # aber DIREKT an, unter der LAN-Adresse des Pi:
            #     PI_LLM_URL = http://${window.location.hostname}:8080/v1/...
            # Ein ueber diese Oberflaeche gestartetes Modell war damit fuer
            # jeden Browser unerreichbar — die Pi-Statusanzeige blieb rot,
            # obwohl der Admin gerade erfolgreich ein Modell gestartet hatte.
            # Zwei Dateien starteten denselben Dienst verschieden.
            #
            # Folge, die man kennen muss: Das Modell ist damit fuer jeden im
            # WLAN erreichbar — im offenen 'OWLP-Netz' also fuer jeden in
            # Reichweite. Das ist der Architektur geschuldet (der Browser
            # rechnet nicht selbst) und keine Nachlaessigkeit; wer es enger
            # will, muesste den Web-Server /v1 weiterreichen lassen.
            p = subprocess.Popen([
                str(llama_bin), "--model", str(pfad_modell),
                "--port", "8080", "--host", "0.0.0.0",
                "--ctx-size", "4096", "--threads", "4", "--log-disable",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            laufende_prozesse["modell"] = p
            cfg["modell_datei"] = datei
            speichere_config(cfg)
            json_antwort(self, {"ok": True, "nachricht": f"{datei} wird geladen..."})

        elif pfad == "/admin/modell/stoppen":
            if "modell" in laufende_prozesse:
                laufende_prozesse["modell"].terminate()
                del laufende_prozesse["modell"]
            json_antwort(self, {"ok": True})

        elif pfad == "/admin/neustart":
            json_antwort(self, {"ok": True, "nachricht": "System startet neu..."})
            time.sleep(1)
            if plattform == "Windows":
                subprocess.Popen(["shutdown", "/r", "/t", "5"])
            else:
                subprocess.Popen(["sudo", "reboot"])

        else:
            json_antwort(self, {"ok": False, "fehler": "Unbekannte Aktion"}, 404)

    def do_GET(self):
        pfad = urlparse(self.path).path
        if pfad == "/admin/status":
            if not self._session_ok():
                json_antwort(self, {"ok": False,
                                     "fehler": "Nicht angemeldet"}, 401)
                return
            json_antwort(self, {"ok": True, **system_status()})
        elif pfad == "/admin/ping":
            json_antwort(self, {"ok": True, "ilija": "bereit"})
        else:
            json_antwort(self, {"ok": False, "fehler": "Nicht gefunden"}, 404)


if __name__ == "__main__":
    print(f"[Admin-Server] Startet auf Port {PORT}...")
    print(f"[Admin-Server] Erreichbar im WLAN unter http://[IP]:{PORT}/admin/")
    print(f"[Admin-Server] Session-Dauer: 15 Minuten")
    # Mehrlaeufig: Ein einzelner langsamer Request darf nicht den ganzen
    # Admin-Server blockieren (siehe Sperre bei Fehlanmeldungen oben).
    server = ThreadingHTTPServer(("0.0.0.0", PORT), AdminHandler)
    server.serve_forever()
