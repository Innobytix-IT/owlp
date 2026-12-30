#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
meshtastic_bridge.py — OWLP v2 <-> Meshtastic Bruecke

Zwei unabhaengige Wege, das Meshtastic-Netz zu erreichen:

  --transport serial   Echtes Meshtastic-Funkgeraet per USB angeschlossen.
                        Braucht KEIN Internet — das ist der Weg, der im
                        echten Kollapsfall zaehlt. Voll zweiseitig
                        (senden und empfangen), weil es deine eigene
                        Hardware ist, niemand sonst betroffen.

  --transport mqtt      Verbindet sich mit einem Meshtastic-MQTT-Server
                        (Standard: mqtt.meshtastic.org) ueber das heutige
                        Internet. Braucht KEINE eigene Funk-Hardware —
                        gut zum Testen, ohne dass man etwas kaufen muss.
                        Standardmaessig NUR EMPFANGEN (siehe --allow-send):
                        der oeffentliche Server ist geteilte Infrastruktur
                        echter Nutzer, kein Testserver.

Beide Wege speisen dieselbe Übersetzung in einen bereits laufenden
owlp2d.py-Knoten ein (echtes OWLP-v2-TCP-Framing, §2.1) — genau wie
gateway.js das schon für die v1<->v2-Brücke tut, nur diesmal in Python,
weil owlp2d.py ohnehin schon Python ist.

Selbst verlegte Netzwerkkabel brauchen KEINE Brücke — die sprechen
bereits direkt OWLP v2 über owlp2d.py, siehe §2.1/§4.2 der Spec.

Ausbaustufe fuer spaeter (nicht Teil dieser Datei): OWLP komplett
unabhaengig von Meshtastic-Firmware direkt auf LoRa-Funkchips (SX126x/
SX127x) sprechen lassen. Das waere ein eigenes, deutlich groesseres
Projekt — im Kern Meshtastics eigene jahrelange Funk-Arbeit nachbauen.
Siehe Anhang A der Spec fuer den bereits entworfenen speicherfesten
Kern, der als Grundlage dafuer dienen wuerde.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import struct
import sys
import time
from html.parser import HTMLParser
import urllib.parse
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------- Schmalband-Binärformat (OWLP-SB-v1, Nachtrag E §E.2.3)

OWLP_SB_MAGIC   = 0x4F   # 'O'
OWLP_SB_VERSION = 1      # Bits 7-4 im Flags-Byte
OWLP_SB_E_BIT  = 3       # Flags-Bit 3: E = Encrypted (PSK)

# Kanal-Byte des Schmalbandformats (Offset 17). Eigener Nummernraum —
# NICHT zu verwechseln mit den Meshtastic-Hardware-Kanaelen 0-7, die
# ueber mesh_channel_name() namensbasiert abgebildet werden.
#
# Nur anhaengen, nie umnummerieren: Ein Empfaenger mit aelterer Tabelle
# wuerde eine verschobene Nummer sonst dem falschen Kanal zuordnen — im
# Fall von 'notfall' waere das eine Notfallmeldung, die als Geplauder
# ankommt.
KANAL_INDEX = {"general": 0, "notfall": 1, "meshtastic": 2, "lagebericht": 3}
KANAL_NAME  = {0: "general", 1: "notfall", 2: "meshtastic", 3: "lagebericht", 255: "dm"}

# ---------------------------------------------------------------- PSK — HMAC-SHA256-CTR (§E.8)

_SB_TAG = b'\x4F\x57'   # 'OW' — Verifikations-Tag, die ersten 2 Byte jedes Klartexts

def _sb_keystream(psk: bytes, ts: int, msg_id: int, length: int) -> bytes:
    """HMAC-SHA256-basierter Keystream — nur stdlib, kein pip."""
    nonce = struct.pack(">I", ts & 0xFFFFFFFF) + struct.pack(">I", msg_id & 0xFFFFFF)[1:]
    out, ctr = b"", 0
    while len(out) < length:
        out += hmac.new(psk, nonce + bytes([ctr & 0xFF]), hashlib.sha256).digest()
        ctr += 1
    return out[:length]

def sb_encrypt(psk: bytes, ts: int, msg_id: int, text: str) -> bytes:
    """Text mit Kanal-PSK verschlüsseln. Overhead: 2 Byte Verifikations-Tag."""
    plain = _SB_TAG + text.encode("utf-8")[:208]
    ks    = _sb_keystream(psk, ts, msg_id, len(plain))
    return bytes(a ^ b for a, b in zip(plain, ks))

def sb_decrypt(psk: bytes, ts: int, msg_id: int, ciphertext: bytes) -> str | None:
    """Ciphertext entschlüsseln. Gibt None zurück wenn PSK falsch oder Paket korrupt."""
    if len(ciphertext) < 2:
        return None
    ks    = _sb_keystream(psk, ts, msg_id, len(ciphertext))
    plain = bytes(a ^ b for a, b in zip(ciphertext, ks))
    if plain[:2] != _SB_TAG:
        return None
    return plain[2:].decode("utf-8", errors="replace")

def schmal_pack(from_id_hex: str, ts_sec: int, msg_id_int: int,
                kanal: str, text: str, ttl: int = 7,
                psk: bytes | None = None) -> bytes:
    """OWLP-SB-v1-Paket bauen. from_id_hex sind die ersten 16 Hex-Zeichen
    der Knoten-ID (= 8 Rohbytes). psk=bytes aktiviert PSK-Verschlüsselung (E-Bit).
    Gibt bytes zurück, maximal 228 Byte."""
    from_bytes = bytes.fromhex(from_id_hex[:16].ljust(16, '0'))
    encrypted  = psk is not None
    flags      = ((OWLP_SB_VERSION & 0xF) << 4) | ((1 if encrypted else 0) << OWLP_SB_E_BIT) | (ttl & 0x7)
    # Unbekannter Kanalname landet auf 0 (general) — das Byte muss belegt
    # sein. Der Rueckfall ist aber nur vertretbar, solange er sichtbar
    # ist: Genau hier ging bis 08/2026 der Browser-Kanalname 'emergency'
    # verloren, weil die Tabelle ihn nicht kannte. Eine Notfallmeldung
    # waere als gewoehnliche Nachricht auf dem Allgemein-Kanal
    # herausgegangen — ohne eine einzige Zeile Ausgabe.
    kanal_idx = KANAL_INDEX.get(kanal)
    if kanal_idx is None:
        kanal_idx = 0
        print(f"[SB WARNUNG] Kanal '{kanal}' ist im Schmalbandformat nicht "
              f"belegt — Paket geht auf 'general' (Index 0) hinaus. "
              f"Bekannt: {sorted(KANAL_INDEX)}", flush=True)
    text_bytes = sb_encrypt(psk, ts_sec, msg_id_int, text) if encrypted else text.encode("utf-8")[:210]
    return (
        bytes([OWLP_SB_MAGIC, flags])
        + from_bytes
        + struct.pack(">I", ts_sec & 0xFFFFFFFF)
        + struct.pack(">I", msg_id_int & 0xFFFFFF)[1:]  # 3 Byte (uint24)
        + bytes([kanal_idx])
        + text_bytes
    )

def schmal_unpack(data: bytes,
                  channel_psks: dict[str, bytes] | None = None) -> dict | None:
    """OWLP-SB-v1-Paket lesen. channel_psks: {'meshtastic': b'...', ...}.
    Gibt None zurück wenn das Paket ungültig ist."""
    if len(data) < 18:
        return None
    if data[0] != OWLP_SB_MAGIC:
        return None
    version = (data[1] >> 4) & 0xF
    if version != OWLP_SB_VERSION:
        return None
    encrypted  = bool((data[1] >> OWLP_SB_E_BIT) & 1)
    ttl        = data[1] & 0x7
    from_hex   = data[2:10].hex()
    ts_sec     = struct.unpack(">I", data[10:14])[0]
    msg_id_int = struct.unpack(">I", b'\x00' + data[14:17])[0]
    kanal_idx  = data[17]
    raw        = data[18:]
    kanal_name = KANAL_NAME.get(kanal_idx, "general")

    psk_ok = psk_fehler = False
    if encrypted:
        psk = (channel_psks or {}).get(kanal_name)
        if psk:
            text = sb_decrypt(psk, ts_sec, msg_id_int, raw)
            if text is None:
                text, psk_fehler = "[?? — falscher PSK]", True
            else:
                psk_ok = True
        else:
            text, psk_fehler = "[verschlüsselt — kein Schlüssel konfiguriert]", True
    else:
        text = raw.decode("utf-8", errors="replace")

    return {
        "from":       f"node-sb-{from_hex}",
        "ts_sec":     ts_sec,
        "msg_id":     f"{msg_id_int:06x}",
        "channel":    kanal_name,
        "text":       text,
        "ttl":        ttl,
        "schmalband": True,
        "encrypted":  encrypted,
        "psk_ok":     psk_ok,
        "psk_fehler": psk_fehler,
    }


# ---------------------------------------------------------------- OWLP-Uplink
MAX_FRAME = 1024 * 1024
MESH_CHANNEL_PREFIX = "meshtastic"   # Praefix fuer alle Meshtastic-Kanaele in OWLP
def mesh_virtual_id(meshtastic_from_id: str) -> str:
    """Bildet eine echte Meshtastic-Node-ID (z.B. '!2b3c4d5e') auf eine
    stabile, deterministische virtuelle OWLP-Knoten-ID ab.
    Format: 'node-mt-2b3c4d5e' — eindeutig, menschenlesbar, kollisionsfrei
    mit echten Browser-Peer-IDs (die 16 Hex-Zeichen ohne Praefix haben).

    HINWEIS: Noch nicht mit echter Hardware getestet — die fromId-Extraktion
    ('!2b3c4d5e') wurde im Meshtastic-Bibliothekscode verifiziert, aber ein
    echter Geraete-Test steht noch aus. Sobald ein Geraet verfuegbar ist:
    pruefen ob packet['fromId'] wirklich das '!'-Praefix enthaelt.

    Diese Funktion selbst kommt mit und ohne Praefix zurecht (lstrip) —
    entscheidend ist, dass der AUFRUFER sich nicht auf das Praefix verlaesst.
    Siehe absender_zu_virtueller_id()."""
    clean = meshtastic_from_id.lstrip('!').lower()
    return f"node-mt-{clean}"


def absender_zu_virtueller_id(sender: str, eigene_id: str) -> str:
    """Meshtastic-Absender → stabile virtuelle OWLP-Knoten-ID.

    Warum das eine eigene Funktion ist
    ----------------------------------
    Vorher stand an zwei Stellen:

        virtual_id = mesh_virtual_id(s) if s.startswith('!') else self.node_id

    Traegt `packet['fromId']` das '!'-Praefix nicht — die offene Frage aus
    CLAUDE.md, die ohne Hardware niemand beantworten kann —, dann faellt
    JEDER Funkteilnehmer auf die ID der Bruecke zusammen. Kein Absturz, keine
    Meldung: Die Nachrichten kommen an, nur stammen sie plötzlich alle vom
    selben Knoten. Im Widget sind alle LoRa-Nutzer eine einzige Person, und
    eine Direktantwort ans Geraet ist nicht mehr adressierbar.

    Deshalb haengt die Zuordnung jetzt nicht mehr am Praefix, sondern daran,
    ob der Absender ueberhaupt wie eine Geraetekennung aussieht:

      '!2b3c4d5e'  → node-mt-2b3c4d5e   (mit Praefix)
      '2b3c4d5e'   → node-mt-2b3c4d5e   (ohne — gleiches Ergebnis)
      '723459934'  → node-mt-2b1e2b1e   (Dezimalform aus packet['from'],
                                          in Hex umgerechnet, damit dasselbe
                                          Geraet nicht zwei IDs bekommt)
      'unbekannt'  → eigene_id          (wirklich nichts verwertbar)
    """
    s = (sender or "").strip()
    if not s or s.lower() in ("unbekannt", "unknown", "none"):
        return eigene_id
    mit_praefix = s.startswith("!")
    roh = s.lstrip("!").lower()

    # Reihenfolge ist hier entscheidend, und sie ist nicht offensichtlich:
    # Eine reine Ziffernfolge ist ZUGLEICH gueltiges Hex. '723459934' wuerde
    # von einem allgemeinen Hex-Muster verschluckt, obwohl es die
    # Dezimaldarstellung aus packet['from'] ist. Deshalb erst die eindeutigen
    # Faelle, dann die mehrdeutigen.
    if mit_praefix or re.fullmatch(r"[0-9a-f]{8}", roh):
        # '!xxxxxxxx' bzw. genau 8 Hex-Zeichen — die kanonische
        # Meshtastic-Knoten-ID. Bei 8 reinen Ziffern gewinnt diese Lesart
        # bewusst: Die Form entspricht fromId, nicht der Dezimalzahl.
        return f"node-mt-{roh}"
    if re.fullmatch(r"\d{1,10}", roh):
        # packet['from'] ist die Knotennummer als 32-Bit-Dezimalzahl; die
        # kanonische ID ist ihre Hex-Darstellung. Ohne diese Umrechnung
        # bekaeme dasselbe Geraet zwei verschiedene virtuelle IDs, je
        # nachdem welches Feld im Paket vorhanden war.
        return f"node-mt-{int(roh):08x}"
    if re.fullmatch(r"[0-9a-f]{2,16}", roh):
        return f"node-mt-{roh}"
    return eigene_id

LORA_MAX_BYTES = 228  # Meshtastic-Hardlimit in UTF-8-Bytes

def lora_truncate(text: str) -> str:
    """Kuerzt Text hart auf das LoRa-Bytemaximum — sicheres Sicherheitsnetz
    fuer den Fall, dass das Widget-Limit umgangen wurde. Schneidet sauber
    an einer Zeichengrenze ab, nicht mitten in einem Multibyte-Zeichen.
    Das Ellipsis-Zeichen (…) kostet 3 Bytes und wird eingerechnet."""
    encoded = text.encode("utf-8")
    if len(encoded) <= LORA_MAX_BYTES:
        return text
    # 3 Bytes Reserve fuer das Ellipsis-Zeichen (…)
    truncated = encoded[:LORA_MAX_BYTES - 3].decode("utf-8", errors="ignore")
    return truncated + "…"

# Adressierung vom Funk aus: [OWLP:kennung] am Zeilenanfang.
#
# Der Funknutzer sieht in jeder eingehenden Nachricht bereits "[OWLP:6c73191e]"
# als Absenderkennzeichen. Stellt er dasselbe seiner Antwort voran, wird daraus
# eine Direktnachricht an genau diesen Knoten. Nichts zu lernen, nichts zu
# installieren — man kopiert, was ohnehin dasteht.
#
# WICHTIG: Das Praefix ist eine ADRESSE, kein Ausweis.
#
# Acht Hex-Zeichen sind 32 Bit; wer will, kann Schluessel erzeugen, bis das
# Kuerzel eines anderen herauskommt. Fuer die Zustellung ist das unerheblich,
# fuer Vertrauen nicht. Die Nachricht bleibt unsigniert — ueber Funk passt
# keine Signatur ins Paket (§3.1: Signatur plus Schluessel waeren 192 der 228
# Bytes) — und muss beim Empfaenger als solche erkennbar bleiben. Wer aus
# diesem Praefix je einen Echtheitsnachweis machen will, hat es falsch
# verstanden.
# IGNORECASE auch fuer "OWLP" selbst: Getippt wird das auf einem Handy,
# und Autokorrektur macht daraus gern "owlp". Wer die Kennung richtig
# abschreibt, soll nicht an der Grossschreibung des Schluesselworts
# scheitern — der Fehlschlag waere still, die Nachricht ginge einfach an
# alle.
OWLP_ADRESS_PRAEFIX = re.compile(
    r"^\s*\[OWLP:([0-9a-fA-F]{4,32})\]\s*(.*)$", re.DOTALL | re.IGNORECASE)


def empfaenger_aus_text(text: str):
    """Zerlegt "[OWLP:kennung] Rest" in (kennung, rest).

    Ohne Praefix: (None, text) — die Nachricht bleibt ein Rundruf.
    Die Kennung wird kleingeschrieben zurueckgegeben, weil Peer-IDs im
    ganzen Projekt kleines Hex sind; ein Funknutzer tippt aber auch mal
    Grossbuchstaben ab.
    """
    treffer = OWLP_ADRESS_PRAEFIX.match(text or "")
    if not treffer:
        return None, text
    return treffer.group(1).lower(), treffer.group(2)


def mesh_channel_name(meshtastic_channel) -> str:
    """Bildet einen echten Meshtastic-Kanalnamen auf einen OWLP-Kanalnamen ab.
    LongFast (der oeffentliche Standard-Kanal) bekommt den einfachen Namen
    'meshtastic', damit er im Widget als bekannter Reiter erscheint.
    Alle anderen Kanaele werden zu 'meshtastic:Kanalname' —
    das Widget erkennt den Praefix und erstellt automatisch einen neuen Reiter.

    Nimmt bewusst auch Zahlen entgegen: Im MQTT-JSON ist `channel` der
    Kanal-INDEX (0-7), kein Name. Bis 04.08.2026 stand hier `str` in der
    Signatur und `.lower()` im Rumpf — ein Index >= 1 fuehrte zu

        AttributeError: 'int' object has no attribute 'lower'

    und die Nachricht ging im MQTT-Thread verloren. Index 0 fiel nicht auf,
    weil 0 unwahr ist und der Aufrufer dann den Topic-Namen nahm. Live
    beobachtet am 04.08.2026.
    """
    name = str(meshtastic_channel or "").strip()
    if not name or name.lower() == 'longfast':
        return MESH_CHANNEL_PREFIX
    return f"{MESH_CHANNEL_PREFIX}:{name}"


# Sentinel, um `absender_zu_virtueller_id` zu fragen "war da etwas
# Verwertbares?", ohne deren Regeln an einer zweiten Stelle nachzubauen.
# Kommt dieser Wert zurueck, hat die Funktion auf ihren Rueckfall gegriffen.
_UNBRAUCHBAR = "\x00-nichts-verwertbares-\x00"


def mesh_channel_zurueck(owlp_channel) -> str:
    """Umkehrung von mesh_channel_name(): OWLP-Kanal → Meshtastic-Kanal.

    'meshtastic'            -> 'LongFast'
    'meshtastic:PKI'        -> 'PKI'
    alles andere            -> 'LongFast'

    Steht bewusst direkt neben ihrem Gegenstueck. Ohne sie entsteht beim
    Zurueckmelden 'meshtastic:meshtastic:PKI' — mesh_channel_name() setzt das
    Praefix noch einmal davor, weil es einen Meshtastic-Namen erwartet und
    einen OWLP-Namen bekommt. Am 05.08.2026 genau so passiert.
    """
    name = str(owlp_channel or "").strip()
    if name.startswith(MESH_CHANNEL_PREFIX + ":"):
        return name[len(MESH_CHANNEL_PREFIX) + 1:] or "LongFast"
    return "LongFast"


def new_id():
    return os.urandom(4).hex()


def _lade_einstellung(schluessel: str, vorgabe):
    """Einen Wert aus config/ilija.json lesen (dort von SETUP.py gesetzt)."""
    try:
        pfad = Path(__file__).resolve().parent.parent / "config" / "ilija.json"
        daten = json.loads(pfad.read_text(encoding="utf-8"))
        return daten.get(schluessel, vorgabe)
    except Exception:
        return vorgabe


def lade_mqtt_ratenlimit(vorgabe: int = 30) -> int:
    """Höchstzahl empfangener MQTT-Nachrichten je Minute (0 = unbegrenzt).

    Vorgabe 30/min: genug für ein lebhaftes Regionalnetz, wenig genug, dass
    die 50 Plätze je Peer nicht binnen Sekunden mit fremdem Verkehr gefüllt
    sind. Wie beim Regionsfilter ist die sichere Vorgabe die engere.
    """
    try:
        wert = int(_lade_einstellung("mqtt_rate_limit", vorgabe))
        return max(0, wert)
    except Exception:
        return vorgabe


def lade_mqtt_region(vorgabe: str = "EU_868") -> str:
    """Funkregion aus config/ilija.json lesen (dort von SETUP.py gesetzt).

    Die Brücke wird von Hand gestartet und liegt in einem Nachbarordner des
    Sticks; deshalb wird die Konfiguration hier direkt gelesen, statt sie
    über die Befehlszeile durchreichen zu müssen. Fehlt sie, gilt EU_868 —
    nicht der Weltfilter: Die sichere Vorgabe ist die engere.
    """
    try:
        pfad = Path(__file__).resolve().parent.parent / "config" / "ilija.json"
        wert = json.loads(pfad.read_text(encoding="utf-8")).get("mqtt_region", "")
        return str(wert).strip() or vorgabe
    except Exception:
        return vorgabe


# ---------------------------------------------------------------- Ilija KI-Antwort fuer LoRa
LORA_SYSTEM_PROMPT = (
    "Du bist Ilija, ein Krisenhelfer. "
    "Antworte in MAXIMAL 2 kurzen Saetzen (hoechstens 150 Zeichen gesamt). "
    "Starte sofort mit dem wichtigsten Schritt. Kein Disclaimer, keine Einleitung. "
    "Antworte auf Deutsch."
)

class _CiteParser(HTMLParser):
    """Extrahiert den Text aus <cite>-Tags (kiwix-Suchergebnis-Snippets)."""
    def __init__(self):
        super().__init__()
        self._in = False
        self.text = ""
    def handle_starttag(self, tag, attrs):
        if tag == "cite": self._in = True
    def handle_endtag(self, tag):
        if tag == "cite": self._in = False
    def handle_data(self, data):
        if self._in: self.text += data


async def _kiwix_snippet(frage: str, kiwix_url: str) -> str:
    """Kurzer Wikipedia-Ausschnitt als Faktengrundlage fuer die KI-Antwort.
    Fragt kiwix-serve lokal an (kein Internet noetig). Gibt leeren String
    zurueck wenn kiwix nicht laeuft oder nichts gefunden wird."""
    begriffe = [w for w in frage.lower().split() if len(w) > 3][:3]
    if not begriffe:
        return ""
    query = urllib.parse.quote(" ".join(begriffe))
    url = f"{kiwix_url}/search?pattern={query}&pageLength=1"
    try:
        loop = asyncio.get_event_loop()
        def fetch():
            with urllib.request.urlopen(url, timeout=2) as r:
                return r.read().decode("utf-8", errors="ignore")
        html = await loop.run_in_executor(None, fetch)
        p = _CiteParser()
        p.feed(html)
        return p.text.strip()[:400]
    except Exception:
        return ""


class IlijaAI:
    """Fragt den lokal laufenden llama-server an und gibt eine LoRa-taugliche
    Kurzantwort zurueck (max. 2 Saetze / 80 Tokens / LORA_MAX_BYTES)."""

    # Dieselbe Schwelle wie im Browser (checkPiStatus() in index.html):
    # Unter 7 Milliarden Parametern beantwortet dieser Knoten keine Fragen
    # FREMDER. Lokal bleibt das Modell voll nutzbar.
    #
    # Bis 08/2026 fehlte die Pruefung hier — die Meshtastic-Bruecke fragte
    # llama-server direkt an, ohne die Modellgroesse anzusehen. Ein Stick mit
    # einem 1B-Modell hat damit ueber Funk geantwortet.
    #
    # Warum das ausgerechnet hier am meisten wiegt: Der LoRa-Nutzer ist der
    # am weitesten Entfernte. Er sieht keine Herkunftskennzeichen, keinen
    # Archivauszug, keinen Chatverlauf — nur zwei Saetze auf einem kleinen
    # Display, ohne jede Moeglichkeit nachzupruefen. Und der Kontext ist
    # duenner als im Browser: ein 400-Zeichen-Schnipsel statt 6000 Zeichen
    # Volltext. Kleines Modell, wenig Kontext, kurze Antwort, keine
    # Pruefmoeglichkeit — genau die Verbindung, die ETHOS.md ausschliessen
    # will. In einer Krise ist keine Antwort sicherer als eine falsche.
    MIN_PARAMETER_MRD = 7

    def __init__(self, llama_url="http://127.0.0.1:8080", kiwix_url="http://127.0.0.1:8081"):
        self.basis_url  = llama_url.rstrip("/")
        self.llama_url  = self.basis_url + "/v1/chat/completions"
        self.kiwix_url  = kiwix_url
        self._gross_genug = None     # None = noch nicht geprueft
        self._modellname  = ""

    async def _modell_gross_genug(self) -> bool:
        """Fragt /v1/models und liest die Groesse aus dem Modellnamen.

        Ergebnis wird gemerkt — das Modell wechselt im Betrieb nicht.
        Ist die Groesse nicht ermittelbar, bleibt es bei Nein: Auf der
        sicheren Seite irren.
        """
        if self._gross_genug is not None:
            return self._gross_genug
        self._gross_genug = False
        try:
            loop = asyncio.get_event_loop()
            def hole():
                with urllib.request.urlopen(self.basis_url + "/v1/models", timeout=3) as r:
                    return json.loads(r.read())
            daten = await loop.run_in_executor(None, hole)
            roh = (daten.get("data") or [{}])[0].get("id", "")
            name = re.split(r"[/\\]", roh)[-1]
            name = re.sub(r"\.[^.]+$", "", name) or roh
            self._modellname = name
            # Letzten "XB"-Wert im Namen nehmen: "Llama-3.2-3B" → 3
            treffer = re.findall(r"(\d+(?:\.\d+)?)\s*[Bb]", name)
            if treffer:
                self._gross_genug = float(treffer[-1]) >= self.MIN_PARAMETER_MRD
        except Exception as e:
            print(f"[Ilija KI] Modellgroesse nicht ermittelbar: {e}")
        if not self._gross_genug:
            print(f"[Ilija KI] Modell '{self._modellname or 'unbekannt'}' ist zu klein "
                  f"(mind. {self.MIN_PARAMETER_MRD}B) — es werden KEINE Funkanfragen "
                  f"beantwortet. Lokal bleibt es nutzbar.", flush=True)
        return self._gross_genug

    async def antworten(self, frage: str) -> str:
        if not await self._modell_gross_genug():
            return ""
        kontext = await _kiwix_snippet(frage, self.kiwix_url)
        system = LORA_SYSTEM_PROMPT
        if kontext:
            system += f"\n\nFaktengrundlage (Wikipedia-Auszug):\n{kontext}"
        payload = json.dumps({
            "messages": [
                {"role": "system", "content": system},
                {"role": "user",   "content": frage},
            ],
            "max_tokens": 80,
            "temperature": 0.2,
        }).encode()
        req = urllib.request.Request(
            self.llama_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            loop = asyncio.get_event_loop()
            def call():
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())
            data = await loop.run_in_executor(None, call)
            return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"[Ilija KI] Fehler: {e}")
            return ""


class OwlpUplink:
    """Verbindet sich als normaler OWLP-v2-Knoten mit einem lokal
    laufenden owlp2d.py — dieselbe Framing-Logik wie in owlp2d.py
    selbst (§2.1: 4-Byte-Laenge, big-endian, dann UTF-8-JSON)."""

    def __init__(self, host, port, node_id):
        self.host = host
        self.port = port
        self.node_id = node_id
        self.reader = None
        self.writer = None
        self.on_chat = None   # Callback: (channel, sender_name, text) -> None

    async def connect(self):
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
        hello = {
            "v": 2, "type": "hello", "msg_id": new_id(),
            "src": self.node_id, "dst": "*", "ttl": 1,
            "body": {"node_id": self.node_id, "capabilities": [],
                     "models": [], "encodings": ["json"], "tps": 0},
        }
        await self._send(hello)
        asyncio.create_task(self._read_loop())

    async def _send(self, envelope):
        payload = json.dumps(envelope).encode("utf-8")
        self.writer.write(len(payload).to_bytes(4, "big") + payload)
        await self.writer.drain()

    async def send_chat(self, sender_name, text, meshtastic_channel="LongFast",
                        psk_ok: bool = False, transport=None):
        """Nachricht aus dem Meshtastic-Netz ins OWLP-Mesh einspeisen.
        meshtastic_channel ist der echte Kanalname vom Funkgeraet.

        `transport` wird hier nicht gebraucht, steht aber in der Signatur:
        Diese Klasse und `OwlpHttpUplink` haengen am selben Aufrufer
        (`on_mesh_receive`) und muessen deshalb dieselbe Form haben. Genau
        an dieser Stelle kostete ein Unterschied am 04.08.2026 den ganzen
        Weg Funk → Browser (siehe Rumpf von OwlpHttpUplink.send_chat).
        """
        owlp_channel = mesh_channel_name(meshtastic_channel)
        # Virtuelle Peer-ID: Meshtastic-Geraete erscheinen als eigene Knoten
        # im OWLP-Mesh, nicht alle hinter derselben Bridge-ID versteckt.
        # Das ermoeglicht spaeter Direktnachrichten an einzelne Meshtastic-Geraete.
        virtual_src = absender_zu_virtueller_id(sender_name, self.node_id)
        env = {
            "v": 2, "type": "chat_broadcast", "msg_id": new_id(),
            "src": virtual_src, "dst": "*", "ttl": 8, "hops": 0,
            # Diese Nachricht kam ueber LoRa herein — eine Strecke, in die
            # keine 64-Byte-Signatur passt (Nachtrag E). Der Vermerk reist im
            # Umschlag mit und sagt jedem spaeteren Empfaenger, WARUM keine
            # Signatur da ist. Ohne ihn ging diese Herkunft beim Eintritt ins
            # v2-Netz verloren, und dieselbe Funknachricht erschien je nach
            # Weg einmal als "[LoRa]" und einmal als "ungeprueft" (§3.1).
            "link": "narrowband",
            "body": {"channel": owlp_channel, "sender_name": sender_name, "text": text},
        }
        await self._send(env)

    async def _read_loop(self):
        buf = b""
        while True:
            header = await self.reader.readexactly(4)
            length = int.from_bytes(header, "big")
            if length == 0 or length > MAX_FRAME:
                break
            payload = await self.reader.readexactly(length)
            try:
                env = json.loads(payload.decode("utf-8"))
            except Exception:
                continue
            if env.get("type") == "chat_broadcast":
                ch = env.get("body", {}).get("channel", "")
                if ch == MESH_CHANNEL_PREFIX or ch.startswith(MESH_CHANNEL_PREFIX + ":"):
                    # Nachricht kam von einem ANDEREN Brücken-Knoten oder OWLP-
                    # Teilnehmer mit demselben Kanal — nicht die eigene zurückspiegeln
                    if env.get("src") == self.node_id:
                        continue
                    if self.on_chat:
                        body = env["body"]
                        self.on_chat(body.get("sender_name") or env["src"], body.get("text", ""))


# ---------------------------------------------------------------- OWLP-HTTP-Uplink (verbindet sich mit signaling_server.py)

class OwlpHttpUplink:
    """Schmalband-Bruecke per HTTP — spricht direkt mit signaling_server.py
    (oder signaling.php auf Ionos). Kein TCP-Framing, kein owlp2d.py noetig.

    Eingehend (LoRa → Browser): POST /bruecke
    Ausgehend (Browser → LoRa): wird ueber on_chat-Callback aufgerufen
    wenn der Brücken-Peer eine relay_message erhält (noch nicht implementiert).
    """

    def __init__(self, base_url: str, node_id: str):
        self.base_url = base_url.rstrip("/")
        self.node_id  = node_id
        self.on_chat  = None   # Callback: (sender, text, channel) -> None

    def _post(self, path: str, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        req  = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        except Exception as e:
            print(f"[HTTP-Uplink] POST {path} fehlgeschlagen: {e}")
            return {}

    def _get(self, path: str) -> dict:
        req = urllib.request.Request(self.base_url + path, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        except Exception as e:
            print(f"[HTTP-Uplink] GET {path} fehlgeschlagen: {e}")
            return {}

    async def poll_bruecke_raus(self, transport):
        """Holt Browser→LoRa-Nachrichten vom Server und leitet sie ans Funkgeraet.

        Meldet einen Fehlschlag ZURUECK ins OWLP-Netz. Warum das noetig ist,
        wurde am 05.08.2026 live vorgefuehrt:

        Das Widget schiebt eine abgeschickte Nachricht unbedingt in den
        eigenen Verlauf (`owlp-chat-widget.js`, `history[channel].push`). Sie
        steht danach im Fenster wie jede zugestellte. Verwirft die Bruecke sie
        anschliessend — weil `--allow-send` fehlt oder die 30-Sekunden-Sperre
        greift —, stand die Begruendung bisher nur auf der KONSOLE DER
        BRUECKE. Der Mensch am Browser sah:

            ich 08:56  Good Morning

        und im Bruecken-Log stand zeitgleich "Nachricht NICHT gesendet".

        In einer Krise ist das die gefaehrlichste Sorte Fehler: Wer
        "Verstanden, Hilfe ist unterwegs" Richtung Funk schreibt, verlaesst
        sich darauf, dass es ankommt. Dieselbe Klasse wie in start.py,
        router.py und den Transporten — Erfolg melden, wo keiner ist.
        """
        loop = asyncio.get_event_loop()
        data = await loop.run_in_executor(None, lambda: self._get("/bruecke_raus"))
        for msg in data.get("nachrichten", []):
            text   = str(msg.get("text", "")).strip()
            sender = str(msg.get("from", ""))
            if not text:
                continue
            label  = sender[:8] if len(sender) > 8 else sender
            out    = lora_truncate(f"[OWLP:{label}] {text}")
            print(f"[HTTP-Uplink -> Funk] {sender}: {text}")
            ergebnis = transport.send_text(out)
            # `is False` und nicht `not ergebnis`: Ein Transport, der (noch)
            # nichts zurueckgibt, liefert None — das heisst "unbekannt", nicht
            # "fehlgeschlagen". Lieber nichts melden als falsch melden.
            if ergebnis is False:
                # Aus der Warteschlange kommt der OWLP-Name
                # ('meshtastic:PKI'), send_chat() erwartet den
                # Meshtastic-Namen ('PKI') und setzt das Praefix selbst.
                kanal   = mesh_channel_zurueck(msg.get("channel"))
                grund   = getattr(transport, "letzter_fehler", "") \
                          or "Senden ueber diese Bruecke ist nicht aktiv."
                gekuerzt = text[:60] + ("…" if len(text) > 60 else "")
                await self.send_chat(
                    "Brücke", f"⚠ NICHT gefunkt: {gekuerzt} — {grund}", kanal)

    async def send_chat(self, sender_name: str, text: str,
                        meshtastic_channel: str = "LongFast",
                        psk_ok: bool = False, transport=None):
        """Meshtastic-Nachricht ins OWLP-Netz einspeisen via /bruecke.
        psk_ok=True wenn der Meshtastic-Kanal per Radio-PSK gesichert ist.

        Warum async, obwohl der Rumpf blockierend ist
        ---------------------------------------------
        `on_mesh_receive()` reicht das Ergebnis an
        `asyncio.run_coroutine_threadsafe()` weiter, und das verlangt ein
        Coroutine-Objekt. Der TCP-Zwilling `OwlpUplink.send_chat` ist `async`,
        dieser hier war es bis 04.08.2026 nicht.

        Folge: JEDE eingehende Funknachricht im HTTP-Modus endete mit

            TypeError: A coroutine object is required

        und zwar im paho-MQTT-Thread, wo die Ausnahme niemandem auffiel — der
        Prozess lief weiter, nur kam nie etwas an. Der HTTP-Modus ist genau
        der, den Genesis-Stick und Web-Deployment benutzen; der Weg
        Funk → Browser war damit tot. Aufgefallen im Livetest am 04.08.2026,
        bei der ersten echten MQTT-Nachricht.

        Die Lehre ist allgemeiner: Zwei Klassen, die am selben Aufrufer
        hängen, müssen dieselbe Form haben. Ein `async` Unterschied ist kein
        Stil, sondern ein Typfehler mit Anlauf.

        Der urllib-Aufruf bleibt blockierend und läuft deshalb im Executor —
        genau wie in `poll_bruecke_raus()` gleich darüber. Ohne das würde ein
        hängender Server die ganze Ereignisschleife der Brücke anhalten.
        """
        owlp_channel = mesh_channel_name(meshtastic_channel)
        virtual_id   = absender_zu_virtueller_id(sender_name, self.node_id)
        # "[OWLP:kennung] Text" macht aus dem Rundruf eine Direktnachricht.
        # Ohne Praefix bleibt alles wie bisher.
        empfaenger, rumpf = empfaenger_aus_text(text)
        nutzlast = {
            "msg": {
                "from":        virtual_id,
                "sender_name": sender_name,
                "text":        lora_truncate(rumpf),
                "channel":     owlp_channel,
                "msg_id":      new_id(),
                "timestamp":   int(time.time() * 1000),
                # "schmalband" ist hier nur noch ein Hinweis an ältere Server.
                # Der Empfänger glaubt es NICHT — er nimmt das Kennzeichen aus
                # dem Umschlag, den der Server baut (K1, 08/2026).
                "schmalband":  True,
                # Herkunftsvermerk nach §3.1 — dasselbe Feld wie im v2-Umschlag
                # in _send_chat(), damit beide Wege dasselbe Kennzeichen tragen.
                "link":        "narrowband",
                "psk_ok":      psk_ok,
            }
        }
        if empfaenger:
            nutzlast["msg"]["to"] = empfaenger
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None, lambda: self._post("/bruecke", nutzlast))
        verteilt = result.get("verteilt", 0)

        # Rueckmeldung an den Funknutzer, wenn seine Adressierung nicht
        # aufging. Er hat privat geschrieben und muss erfahren, dass es
        # oeffentlich gelandet ist — verschweigen waere schlimmer als das
        # Verfehlen selbst. Verworfen wird nie: In einer Krise ist eine
        # oeffentlich zugestellte Nachricht besser als eine verschwundene.
        if empfaenger and result.get("zustellung") == "kanal":
            hinweis = (f"[OWLP] {empfaenger} nicht erreichbar — deine "
                       f"Nachricht ging an alle im Kanal.")
            print(f"[HTTP-Uplink] {hinweis}")
            if transport is not None:
                try:
                    transport.send_text(lora_truncate(hinweis))
                except Exception as e:
                    print(f"[HTTP-Uplink] Rueckmeldung nicht gefunkt: {e}")

        if verteilt:
            wohin = f"an {empfaenger}" if result.get("zustellung") == "direkt" \
                    else f"an {verteilt} Peer(s)"
            print(f"[HTTP-Uplink] Nachricht {wohin} verteilt")


# ---------------------------------------------------------------- Transport: Serial (offline, echte Hardware)
class SerialTransport:
    """Echtes Meshtastic-Geraet per USB. Kein Internet noetig.
    Zweiseitig: sendet UND empfaengt."""

    def __init__(self, device_path=None):
        self.device_path = device_path
        self.iface = None
        self.letzter_fehler = ""
        # Starke Referenzen auf alle pubsub-Empfaenger. Siehe die lange
        # Begruendung bei self._handler weiter unten — ohne sie verschwindet
        # das Abonnement stillschweigend.
        self._handler = None
        self._verbindung_verloren = None
        self._verbindung_steht = None
        self._verbunden = False
        self._beenden = False
        self._wachthund = None

    # ── Verbindungsueberwachung ──────────────────────────────────────────
    #
    # Am 05.08.2026 riss die serielle Verbindung waehrend des Betriebs ab:
    #
    #     Meshtastic serial port disconnected, disconnecting...
    #
    # Diese Meldung kam aus der Bibliothek auf den Fehlerkanal. Die Bruecke
    # selbst lief unveraendert weiter, schrieb nichts in ihr Log und versuchte
    # keine Wiederverbindung. Von aussen sah sie aus wie eine arbeitende
    # Bruecke — sie war taub.
    #
    # In einer Krise ist das die gefaehrlichste Sorte Fehler: Der Betreiber
    # sieht einen laufenden Prozess und verlaesst sich darauf, waehrend
    # stundenlang nichts mehr durchkommt.

    def _verbinden(self):
        """Einen Verbindungsversuch. True bei Erfolg."""
        import meshtastic.serial_interface
        try:
            self.iface = meshtastic.serial_interface.SerialInterface(
                devPath=self.device_path)
            self._verbunden = True
            self.letzter_fehler = ""
            wo = (f" auf {self.device_path}" if self.device_path
                  else " (automatisch gefunden)")
            print(f"[Serial] Verbunden mit Meshtastic-Geraet{wo}", flush=True)
            return True
        except Exception as e:
            self._verbunden = False
            self.letzter_fehler = str(e)
            return False

    def _ueberwachen(self):
        """Verbindet neu, solange die Verbindung fehlt. Meldet jeden Schritt."""
        import time as _t
        wartezeit = 5
        while not self._beenden:
            _t.sleep(2)
            if self._verbunden or self._beenden:
                continue
            print(f"[Serial] Verbindung fehlt — neuer Versuch in {wartezeit}s "
                  f"(zuletzt: {self.letzter_fehler or 'ohne Meldung'})", flush=True)
            _t.sleep(wartezeit)
            if self._beenden:
                return
            if self._verbinden():
                print("[Serial] Wieder verbunden.", flush=True)
                wartezeit = 5
            else:
                # Langsam laenger warten, aber nie laenger als eine Minute:
                # In einer Krise soll die Bruecke zurueckkommen, sobald das
                # Geraet wieder da ist — nicht erst nach einer Viertelstunde.
                wartezeit = min(wartezeit * 2, 60)

    def start(self, on_receive):
        import meshtastic
        import meshtastic.serial_interface
        from pubsub import pub
        import threading as _th

        def handler(packet, interface):
            decoded = packet.get("decoded", {})
            text = decoded.get("text")
            if text is None:
                return  # kein Textnachrichten-Paket (z.B. Position/Telemetrie) — ignorieren
            sender = packet.get("fromId") or str(packet.get("from", "unbekannt"))
            # Echten Meshtastic-Kanalnamen extrahieren — liegt je nach Firmware-Version
            # entweder im Paket-Root oder im decoded-Block
            channel = (packet.get("channel") or decoded.get("channel") or "LongFast")
            # channel kann eine Zahl (Kanal-Index 0-7) oder ein Name sein;
            # Index 0 entspricht dem Primaerkanal, der in der Praxis fast immer
            # LongFast ist — korrekte Abbildung braucht node.channels[index].name,
            # was nur mit einer aktiven Geraeteverbindung lesbar ist.
            if isinstance(channel, int):
                try:
                    ch_name = interface.localNode.channels[channel].settings.name or "LongFast"
                except Exception:
                    ch_name = "LongFast" if channel == 0 else f"Kanal{channel}"
            else:
                ch_name = str(channel) or "LongFast"
            # Ausnahmen hier abfangen und MELDEN. pubsub verschluckt sie
            # sonst — und eine Bruecke, die wegen eines Tippfehlers im
            # Weitergabepfad stumm bleibt, sieht aus wie Funkstille.
            try:
                on_receive(sender, text, ch_name)
            except Exception as e:
                import traceback
                print(f"[Serial] Weitergabe fehlgeschlagen: {type(e).__name__}: {e}",
                      flush=True)
                traceback.print_exc()

        # DIESE ZEILE IST NICHT KOSMETISCH — ohne sie empfaengt die Bruecke nichts.
        #
        # pypubsub haelt Empfaenger nur als SCHWACHE Referenz. `handler` ist eine
        # lokale Funktion; sobald start() zurueckkehrt, haelt nichts sie mehr
        # fest, die Speicherbereinigung raeumt sie ab und das Abonnement
        # verschwindet — ohne Fehlermeldung, ohne Log, ohne Ausnahme.
        #
        # Wann das passiert, haengt vom Zeitpunkt der Bereinigung ab. Deshalb
        # kam manchmal etwas an und manchmal nicht, und deshalb war der Fehler
        # am 05.08.2026 stundenlang nicht zu fassen: Das Funkgeraet zeigte die
        # empfangene Nachricht auf seinem Display an, die Bruecke daneben
        # meldete nichts.
        #
        # Der MQTT-Zweig ist davon nicht betroffen: dort legt
        # `self.client.on_message = on_message` eine starke Referenz auf dem
        # Client ab. Deshalb hat der Fehler bis zum ersten seriellen Lauf
        # ueberlebt.
        self._handler = handler
        pub.subscribe(handler, "meshtastic.receive")

        # Die Bibliothek meldet Verbindungsabrisse ueber eigene Themen. Ohne
        # diese beiden Abonnements erfaehrt die Bruecke nie, dass sie taub
        # geworden ist — genau das ist am 05.08.2026 passiert.
        def verbindung_verloren(interface=None, **_):
            # Nur melden, wenn vorher tatsaechlich eine Verbindung stand.
            # Die Bibliothek meldet 'lost' auch waehrend des Aufbaus und beim
            # Schliessen eines vorherigen Interfaces. Eine Warnung, die
            # grundlos kommt, wird nach dem dritten Mal ignoriert — und dann
            # nuetzt sie in dem Moment nichts mehr, in dem sie zaehlt.
            war_verbunden = self._verbunden
            self._verbunden = False
            if not war_verbunden:
                return
            self.letzter_fehler = "Serielle Verbindung abgerissen"
            print("[Serial] ⚠ VERBINDUNG ZUM FUNKGERAET VERLOREN. "
                  "Es kommt ab jetzt nichts mehr an, bis sie wieder steht.",
                  flush=True)

        def verbindung_steht(interface=None, **_):
            self._verbunden = True
            self.letzter_fehler = ""

        # Auch hier starke Referenzen — dieselbe Falle wie bei handler.
        self._verbindung_verloren = verbindung_verloren
        self._verbindung_steht = verbindung_steht
        pub.subscribe(verbindung_verloren, "meshtastic.connection.lost")
        pub.subscribe(verbindung_steht, "meshtastic.connection.established")

        if not self._verbinden():
            print(f"[Serial] Erste Verbindung fehlgeschlagen: "
                  f"{self.letzter_fehler}", flush=True)
            print("[Serial] Der Waechter versucht es weiter.", flush=True)

        self._wachthund = _th.Thread(target=self._ueberwachen, daemon=True,
                                     name="serial-wachthund")
        self._wachthund.start()

    def send_text(self, text) -> bool:
        """True = wirklich ans Geraet uebergeben. Siehe poll_bruecke_raus()."""
        if not self.iface or not self._verbunden:
            self.letzter_fehler = ("Keine Verbindung zum Funkgeraet — "
                                   "der Waechter versucht sie wiederherzustellen.")
            return False
        safe = lora_truncate(text)
        if safe != text:
            print(f"[Serial] Nachricht auf {LORA_MAX_BYTES} Bytes gekuerzt.")
        try:
            self.iface.sendText(safe)
        except Exception as e:
            self.letzter_fehler = f"Funkgeraet meldet: {e}"
            print(f"[Serial] Senden fehlgeschlagen: {e}")
            return False
        self.letzter_fehler = ""
        return True

    def stop(self):
        self._beenden = True          # Waechter beenden, sonst laeuft er weiter
        self._verbunden = False
        if self.iface:
            try:
                self.iface.close()
            except Exception:
                pass


# ---------------------------------------------------------------- Transport: MQTT (Internet, kein eigenes Funkgeraet noetig)
class MqttTransport:
    """Oeffentlicher Meshtastic-MQTT-Server ueber das heutige Internet.
    Standardmaessig NUR EMPFANGEN — siehe Modulkommentar oben."""

    def __init__(self, broker="mqtt.meshtastic.org", port=1883,
                 username="meshdev", password="large4cats",
                 topic=None, region=None, allow_send=False,
                 min_send_interval=30.0, empfangsgrenze=None):
        self.broker = broker
        self.port = port
        self.username = username
        self.password = password
        # Regionsfilter. Das MQTT-Thema ist nach Funkregion gegliedert:
        #     msh/<REGION>/2/json/<Kanal>/<Knoten>
        #
        # Vorgabe war 'msh/+/2/json/#' — alle Regionen, alle Kanäle, weltweit.
        # Damit landete jede Textnachricht des öffentlichen Meshtastic-Netzes
        # im lokalen Dorfnetz: Fremder Verkehr verdrängt in den Warteschlangen
        # den örtlichen (je Peer nur 50 Plätze), und Nachrichten wildfremder
        # Menschen werden in ein Nachbarschaftsnetz gespiegelt.
        #
        # Die Region wird in SETUP.py eingestellt und steht als 'mqtt_region'
        # in config/ilija.json. Ein ausdrücklich übergebenes 'topic' hat
        # Vorrang, damit Fachleute weiterhin beliebig filtern können.
        self.region = (region or lade_mqtt_region()).strip() or "EU_868"
        self.topic  = topic or f"msh/{self.region}/2/json/#"
        self.allow_send = allow_send
        self.min_send_interval = min_send_interval
        self._last_send = 0.0
        self.client = None

        # Ratenbegrenzung Empfang: höchstens so viele Nachrichten je Minute
        # aus dem MQTT-Netz ins lokale Netz. 0 = unbegrenzt.
        # Wird in SETUP.py eingestellt und steht als 'mqtt_rate_limit' in
        # config/ilija.json.
        self.max_pro_minute = (empfangsgrenze if empfangsgrenze is not None
                               else lade_mqtt_ratenlimit())
        self._fenster_start   = 0.0
        self._fenster_zaehler = 0
        self._verworfen       = 0

    def _darf_empfangen(self) -> bool:
        """Gleitendes Ein-Minuten-Fenster. False = verwerfen.

        Wird erst aufgerufen, wenn feststeht, dass die Nachricht tatsaechlich
        weitergereicht wuerde — also nach der Typpruefung. Sonst zaehlt das
        Fenster Positions- und Telemetriedaten mit, die ohnehin verworfen
        werden, und drosselt genau den Textverkehr, den es schuetzen soll
        (im Livetest am 04.08.2026 gemessen: 7 von 142 Nachrichten waren Text).
        """
        if self.max_pro_minute <= 0:
            return True
        jetzt = time.time()
        if jetzt - self._fenster_start >= 60.0:
            if self._verworfen:
                print(f"[MQTT] Ratenlimit: {self._verworfen} Nachricht(en) in der "
                      f"letzten Minute verworfen (Grenze {self.max_pro_minute}/min).",
                      flush=True)
            self._fenster_start   = jetzt
            self._fenster_zaehler = 0
            self._verworfen       = 0
        if self._fenster_zaehler >= self.max_pro_minute:
            # Nicht je Nachricht meldne — das waere selbst eine Flut. Einmal
            # je Fenster genuegt, damit der Betreiber es merkt.
            self._verworfen += 1
            return False
        self._fenster_zaehler += 1
        return True

    def start(self, on_receive):
        import paho.mqtt.client as mqtt

        def on_connect(client, userdata, flags, reason_code, properties=None):
            print(f"[MQTT] Verbunden mit {self.broker} — abonniere {self.topic}")
            client.subscribe(self.topic)

        def on_message(client, userdata, msg):
            # Ratenbegrenzung auf dem EMPFANGSWEG.
            #
            # Auch mit Regionsfilter kommt aus einer belebten Region mehr, als
            # ein Dorfnetz gebrauchen kann. Jede angenommene Nachricht geht an
            # ALLE lokalen Peers, und dort ist je Peer nur Platz für 50
            # Einträge (relay_messages). Ohne Grenze verdrängt fremder Verkehr
            # damit genau das, wofür das Netz da ist: die örtlichen
            # Nachrichten.
            #
            # Das Ratenlimit steht bewusst NICHT hier, sondern erst kurz vor der
            # Weitergabe. Bis 04.08.2026 stand es an dieser Stelle, mit der
            # Begruendung "was verworfen wird, soll keine Rechenzeit kosten".
            #
            # Der Livetest hat gezeigt, dass diese Ersparnis teuer bezahlt war:
            # In 90 Sekunden echtem EU_868-Verkehr kamen 142 Nachrichten, davon
            # 61 Position, 16 Telemetrie, 14 Nodeinfo — und nur 7 vom Typ
            # 'text'. Das Kontingent von 30/min war also nach wenigen Sekunden
            # von Daten aufgebraucht, die zwei Zeilen weiter ohnehin verworfen
            # werden. Gemeldet wurden "85 Nachrichten verworfen" — und darunter
            # waren die Textnachrichten, um die es eigentlich geht.
            #
            # Das Limit soll die 50 Plaetze je Peer schuetzen. Belegt werden die
            # nur von dem, was tatsaechlich weitergereicht wird. Also zaehlt
            # auch nur das.
            #
            # Das Auspacken kostet dabei nichts Nennenswertes: 115 kleine
            # JSON-Objekte je Minute sind fuer einen Raspberry Pi nichts.
            try:
                data = json.loads(msg.payload.decode("utf-8", errors="ignore"))
            except Exception:
                return
            if data.get("type") != "text":
                return
            text = data.get("payload")
            if isinstance(text, dict):
                text = text.get("text")
            if not text:
                return
            # Absender bestimmen. `sender` traegt normalerweise die kanonische
            # Knoten-ID mit '!'-Praefix (am 04.08.2026 in 123 von 126 Faellen
            # live bestaetigt) — aber eben nicht immer: Manche Nachrichten
            # tragen dort das Wort "broker".
            #
            # Vorher stand hier `data.get("sender") or str(data.get("from"))`.
            # "broker" ist ein wahrer String, also kam `from` nie zum Zug, und
            # `absender_zu_virtueller_id()` fiel mangels verwertbarer ID auf
            # die ID DIESER BRUECKE zurueck — fremde Nachrichten erschienen als
            # unsere eigenen. Genau der Fall, vor dem die Funktion in ihrem
            # eigenen Docstring warnt.
            #
            # Statt die Regeln hier zu wiederholen, wird gefragt: Kommt bei
            # `absender_zu_virtueller_id` der Rueckfallwert heraus, war nichts
            # zu verwerten — dann `from` nehmen (die Dezimalform derselben ID,
            # in 132 von 142 Nachrichten vorhanden).
            roh = str(data.get("sender") or "").strip()
            if not roh or absender_zu_virtueller_id(roh, _UNBRAUCHBAR) == _UNBRAUCHBAR:
                roh = str(data.get("from", "unbekannt"))
            sender = roh

            # Kanalnamen bestimmen. Topic-Format:
            #     msh/<region>/2/json/<Kanalname>/<Knoten-ID>
            #
            # Der Topic traegt den LESBAREN Namen ('LongFast', 'TAK-GDI'),
            # das JSON-Feld `channel` dagegen nur den INDEX (0-7). Deshalb
            # gewinnt jetzt der Topic. Vorher war es umgekehrt: Index 0 fiel
            # nicht auf (0 ist unwahr), aber ab Index 1 wurde aus 'TAK-GDI'
            # der Kanal 'meshtastic:3' — und vor dem Fix in mesh_channel_name()
            # sogar ein AttributeError.
            topic_parts = msg.topic.split("/")
            ch_from_topic = topic_parts[4] if len(topic_parts) >= 5 else ""
            channel = ch_from_topic or str(data.get("channel") or "") or "LongFast"

            # Jetzt erst das Ratenlimit — an der letzten Stelle, an der noch
            # feststeht, dass diese Nachricht wirklich ins lokale Netz ginge.
            # Siehe die lange Begruendung oben im try-Block.
            if not self._darf_empfangen():
                return
            on_receive(sender, text, channel)

        self.client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
        self.client.username_pw_set(self.username, self.password)
        self.client.on_connect = on_connect
        self.client.on_message = on_message
        self.client.connect(self.broker, self.port, keepalive=60)
        self.client.loop_start()

    def send_text(self, text) -> bool:
        """True = wirklich abgeschickt. Siehe poll_bruecke_raus().

        Der Rueckgabewert ist der einzige Weg, auf dem der Mensch am Browser
        erfaehrt, dass seine Nachricht NICHT hinausging — bis 05.08.2026 stand
        das nur hier auf der Konsole.
        """
        if not self.allow_send:
            self.letzter_fehler = ("Diese Bruecke empfaengt nur "
                                   "(Schalter --allow-send fehlt).")
            print("[MQTT] Senden deaktiviert (Standard, siehe --allow-send). "
                  "Nachricht NICHT gesendet, um die geteilte oeffentliche "
                  "Infrastruktur nicht zu belasten.")
            return False
        now = time.monotonic()
        if now - self._last_send < self.min_send_interval:
            wartezeit = int(self.min_send_interval - (now - self._last_send)) + 1
            self.letzter_fehler = (f"Sendesperre aktiv, in {wartezeit}s wieder "
                                   f"moeglich (Funk ist ein geteilter Kanal).")
            print(f"[MQTT] Rate-Limit ({self.min_send_interval}s) — Nachricht verworfen.")
            return False
        self._last_send = now
        safe = lora_truncate(text)
        if safe != text:
            print(f"[MQTT] Nachricht auf {LORA_MAX_BYTES} Bytes gekuerzt.")
        payload = json.dumps({"from": 0, "payload": safe, "type": "sendtext"})
        # Region aus der Einstellung, nicht fest verdrahtet. Hier stand
        # "msh/US/..." — unabhaengig davon, welche Region eingestellt ist und
        # welche man empfaengt. In Europa wurde damit in die falsche Region
        # gesendet, wo die Nachricht niemanden erreicht.
        ziel_region = self.region if self.region != "+" else "EU_868"
        self.client.publish(f"msh/{ziel_region}/2/json/mqtt/", payload)
        print("[MQTT] Nachricht gesendet (nur wirksam, falls ein Gateway-"
              "Knoten irgendwo den Kanal 'mqtt' mit Downlink konfiguriert hat).")
        self.letzter_fehler = ""
        return True

    def stop(self):
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()


# ---------------------------------------------------------------- Zusammenschluss
async def run(args):
    node_id = f"node-meshbridge-{new_id()[:6]}"

    if args.mode == "http":
        uplink = OwlpHttpUplink(args.sig_url, node_id)
        print(f"[OWLP] HTTP-Modus — sende Bruecken-Nachrichten an {args.sig_url}/bruecke")
    else:
        uplink = OwlpUplink(args.owlp_host, args.owlp_port, node_id)
        # Klartext statt Traceback, wenn der Knoten nicht laeuft.
        #
        # Die Bruecke verbindet sich ZUERST mit owlp2d.py und erst danach mit
        # dem Funkgeraet. Fehlt der Knoten, endete das bisher in einem rohen
        # asyncio-Traceback ueber acht Ebenen — im Feld, mit einem Funkgeraet
        # in der Hand, ist das die teuerste Art, "Programm nicht gestartet"
        # zu sagen.
        try:
            await uplink.connect()
        except (ConnectionRefusedError, OSError) as e:
            print(f"\n[OWLP] Kein Knoten auf {args.owlp_host}:{args.owlp_port} erreichbar.")
            print( "       Die Bruecke braucht einen laufenden OWLP-Knoten.")
            print( "       Starte zuerst:  python owlp2d.py run --name funk --tcp-port "
                  f"{args.owlp_port} --backend echo")
            print( "       Oder ohne eigenen Knoten:  --mode http --sig-url <adresse>")
            print(f"       (Grund: {type(e).__name__}: {e})\n")
            return
        print(f"[OWLP] Verbunden mit owlp2d.py auf {args.owlp_host}:{args.owlp_port}")

    if args.transport == "serial":
        transport = SerialTransport(args.device)
    else:
        transport = MqttTransport(broker=args.broker, allow_send=args.allow_send,
                                  region=args.mqtt_region,
                                  empfangsgrenze=args.mqtt_rate_limit)

    ai = IlijaAI(args.llama_url, args.kiwix_url) if args.ai_response else None

    # PSK-gesicherte Meshtastic-Kanäle (§E.8): der Radio-Layer hat bereits entschlüsselt,
    # wir markieren eingehende Nachrichten als psk_ok damit das Widget [LoRa 🔑] zeigt.
    psk_channels = {ch.lower() for ch in args.psk_channel}

    async def ki_antworten(sender, text, meshtastic_channel):
        """KI-Antwort generieren und zurueck ans Funkgeraet + OWLP-Widget senden."""
        antwort = await ai.antworten(text)
        if not antwort:
            return
        antwort = lora_truncate(antwort)
        print(f"[Ilija -> {args.transport}] {antwort}")
        transport.send_text(antwort)
        # Antwort auch im OWLP-Chat-Widget sichtbar machen
        await uplink.send_chat("Ilija", antwort, meshtastic_channel)

    def on_mesh_receive(sender, text, meshtastic_channel="LongFast"):
        owlp_ch = mesh_channel_name(meshtastic_channel)
        # PSK-Status: ist der Kanal per Meshtastic-Radio-PSK gesichert?
        ch_lower = meshtastic_channel.lower()
        psk_ok   = ch_lower in psk_channels or owlp_ch in psk_channels
        psk_hint = " [PSK✓]" if psk_ok else ""
        print(f"[{args.transport} -> OWLP | {meshtastic_channel} -> {owlp_ch}{psk_hint}] {sender}: {text}")
        asyncio.run_coroutine_threadsafe(
            uplink.send_chat(sender, text, meshtastic_channel, psk_ok=psk_ok,
                             transport=transport), loop)
        if ai and text.strip():
            asyncio.run_coroutine_threadsafe(
                ki_antworten(sender, text, meshtastic_channel), loop)

    loop = asyncio.get_event_loop()
    transport.start(on_mesh_receive)

    uplink.on_chat = lambda sender, text: (
        print(f"[OWLP -> {args.transport}] {sender}: {text}"),
        transport.send_text(f"[{sender}] {text}")
    )

    # HTTP-Modus: Browser→LoRa-Nachrichten alle 5 Sekunden vom Server abholen
    if args.mode == "http" and isinstance(uplink, OwlpHttpUplink):
        async def poll_loop():
            while True:
                await asyncio.sleep(5)
                try:
                    # Der Transport selbst, nicht nur seine send_text-Methode:
                    # Bei einem Fehlschlag wird auch `letzter_fehler` gebraucht,
                    # um dem Absender zu sagen WARUM nichts hinausging.
                    await uplink.poll_bruecke_raus(transport)
                except Exception as e:
                    print(f"[HTTP-Uplink] poll_bruecke_raus Fehler: {e}")
        asyncio.create_task(poll_loop())

    try:
        while True:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        transport.stop()


def main():
    ap = argparse.ArgumentParser(description="OWLP v2 <-> Meshtastic Bruecke")
    ap.add_argument("--transport", choices=["serial", "mqtt"], required=True)
    ap.add_argument("--device", default=None, help="Serieller Port, z.B. /dev/ttyUSB0 (leer = automatisch suchen)")
    ap.add_argument("--broker", default="mqtt.meshtastic.org")
    ap.add_argument("--mqtt-region", default=None, metavar="REGION",
                    help="Funkregion fuer MQTT, z.B. EU_868, US, ANZ. "
                         "Ohne Angabe gilt 'mqtt_region' aus config/ilija.json "
                         "(in SETUP.py einstellbar), sonst EU_868. "
                         "'+' abonniert ALLE Regionen weltweit — nicht empfohlen.")
    ap.add_argument("--mqtt-rate-limit", type=int, default=None, metavar="N",
                    help="Hoechstens N empfangene MQTT-Nachrichten je Minute. "
                         "0 = unbegrenzt. Ohne Angabe gilt 'mqtt_rate_limit' "
                         "aus config/ilija.json (in SETUP.py einstellbar), "
                         "sonst 30.")
    ap.add_argument("--allow-send", action="store_true",
                     help="Erlaubt Senden über den oeffentlichen MQTT-Server (Standard: aus)")
    # OWLP-Uplink-Modus: tcp = owlp2d.py (default), http = signaling_server.py
    ap.add_argument("--mode", choices=["tcp", "http"], default="tcp",
                    help="tcp: verbindet mit owlp2d.py (Standard), http: verbindet mit signaling_server.py")
    ap.add_argument("--sig-url", default="http://127.0.0.1:8080",
                    help="Basis-URL des Signaling-Servers fuer --mode http (Standard: http://127.0.0.1:8080)")
    ap.add_argument("--owlp-host", default="127.0.0.1")
    ap.add_argument("--owlp-port", type=int, default=4712)
    ap.add_argument("--ai-response", action="store_true",
                    help="Ilija antwortet automatisch auf Meshtastic-Nachrichten per KI")
    ap.add_argument("--llama-url", default="http://127.0.0.1:8080",
                    help="Basis-URL des llama-servers (Standard: http://127.0.0.1:8080)")
    ap.add_argument("--kiwix-url", default="http://127.0.0.1:8081",
                    help="Basis-URL von kiwix-serve fuer Wikipedia-Kontext (Standard: http://127.0.0.1:8081)")
    ap.add_argument("--psk-channel", action="append", default=[], metavar="KANAL",
                    help="Meshtastic-Kanal der per Radio-PSK gesichert ist (Meshtastic-Firmware "
                         "entschluesselt bereits). Eingehende Nachrichten werden als [LoRa 🔑] markiert. "
                         "Mehrfach verwendbar: --psk-channel meshtastic --psk-channel notfall")
    args = ap.parse_args()

    asyncio.run(run(args))


if __name__ == "__main__":
    main()
