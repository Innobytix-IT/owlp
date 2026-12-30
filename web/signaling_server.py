#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
signaling_server.py — Lokaler WebRTC-Signaling-Server fuer den Genesis-Stick.

Kombiniert statischen Datei-Server mit der Signaling-Logik aus signaling.php —
kein PHP, kein pip, nur Python-Stdlib. Laeuft vollstaendig offline.

Starten:
    python signaling_server.py [port] [verzeichnis]
"""

import base64
import hashlib
import http.server
import io
import json
import os
import pathlib
import re
import secrets
import socket
import threading
import time
import urllib.parse
import urllib.request
import zipfile

PEER_TIMEOUT   = 60    # Sekunden bis Peer als inaktiv gilt
CLEANUP_EVERY  = 15    # Aufraeum-Cooldown

# Captive Portal — alle Betriebssysteme prüfen nach dem WLAN-Beitritt ob
# "echtes" Internet vorhanden ist. Wir antworten mit einem Redirect statt
# dem erwarteten 204/200, was den automatischen Browser-Popup auslöst.
_CAPTIVE_PATHS = frozenset({
    "/generate_204",              # Android / Chrome
    "/hotspot-detect.html",       # iOS / macOS
    "/library/test/success.html", # iOS alt
    "/success.txt",               # Firefox
    "/connecttest.txt",           # Windows
    "/ncsi.txt",                  # Windows NCSI
    "/redirect",                  # Windows alt
    "/canonical.html",            # Ubuntu / GNOME
})
_CAPTIVE_HOSTS = frozenset({
    "connectivitycheck.gstatic.com",
    "clients1.google.com",
    "clients3.google.com",
    "captive.apple.com",
    "www.apple.com",
    "www.msftconnecttest.com",
    "www.msftncsi.com",
    "detectportal.firefox.com",
    "network-test.debian.org",
    "ping.archlinux.org",
    "nmcheck.gnome.org",
})

# ── Postfach ───────────────────────────────────────────────────────────────
# Nachrichten an gerade nicht erreichbare Empfaenger werden hier verwahrt,
# statt sie zu verwerfen. Bis hierher galt: Wer laenger als eine Minute weg
# war — Akku leer, kurz ausser Reichweite, Geraet neu gestartet — verlor
# alles, was in der Zeit ankam, ohne dass der Absender es erfuhr.
#
# Das ist nur deshalb unbedenklich, weil Nachrichten signiert sind: Der
# Verwahrer kann sie nicht lesen (bei verschluesseltem Relay), nicht
# veraendern und keine erfinden. Er koennte sie zurueckhalten — und genau
# das faellt durch die Kettennummern auf.
POSTFACH_TTL       = 24 * 3600   # Sekunden, die eine Nachricht wartet
POSTFACH_JE_PEER   = 100         # hoechstens so viele je Empfaenger
POSTFACH_GESAMT    = 5000        # harte Obergrenze fuer das ganze Postfach

# Peer-IDs sind der Fingerabdruck eines Ed25519-Schluessels: die vorderen
# 16 Byte des SHA-512 ueber den oeffentlichen Schluessel, hexadezimal.
# Frueher waren es 8 zufaellige Byte, die sich der Client aussuchen durfte —
# damit konnte jeder eine fremde ID beanspruchen, sobald deren Inhaber
# offline war. 16 Byte, weil bei 8 Byte ein Angreifer so lange Schluessel
# erzeugen koennte, bis einer denselben Fingerabdruck ergibt.
# ── Federation und ueberregionales Routing ─────────────────────────────────
# Nachgezogen am 01.09.2026 (CLAUDE.md Nr. 26): `channel_route` gab es nur in
# signaling.php. Auf Stick und Pi blieben `national`/`global` lautlos auf der
# eigenen Insel, weil der Aufruf mit .catch(() => {}) ins Leere lief.
#
# Werte 1:1 aus signaling.php uebernommen -- Abweichungen waeren genau die
# Drift, die hier behoben werden soll.
_HIER              = os.path.dirname(os.path.abspath(__file__))
FEDERATION_FILE    = os.path.join(_HIER, "federation_data.json")
REGISTRY_FILE      = os.path.join(_HIER, "registry.json")
FEDERATION_TIMEOUT = 300   # Partner gilt nach 5 min als ausgefallen
FED_HTTP_TIMEOUT   = 3     # Sekunden je Anfrage an einen Partner
GATEWAY_ANZAHL     = 3     # wie viele Uplink-Gateways eine Nachricht bekommt
_fed_lock          = threading.Lock()

ID_BYTES = 16
PEER_ID_RX = re.compile(r"[0-9a-f]{%d}" % (ID_BYTES * 2))

# Zweites, weiteres Muster: Ist diese ID *unschaedlich*? Das ist eine andere
# Frage als "ist sie echt" — die beantwortet die Signatur.
#
# Erlaubt sind alle real vorkommenden Formen: der 32-stellige Fingerabdruck
# der Browser-Knoten, `node-<hex>` von owlp2d.py und die virtuellen IDs der
# Bruecken (`node-mt-…`, `node-sb-…`, `node-ab-…`, `node-gw-…`). PEER_ID_RX
# waere hier zu eng und wuerde die Bruecken aussperren.
#
# Bis 08/2026 nahm 'heartbeat' jede Zeichenkette als Peer-ID an und legte sie
# als Schluessel ab. Ueber ?action=peers ging sie an alle Clients und landete
# dort unmaskiert in einem HTML-Datenattribut — ein einzelner
# unauthentifizierter POST genuegte fuer Skriptausfuehrung im Browser jedes
# Besuchers.
PEER_ID_ZULAESSIG_RX = re.compile(r"[A-Za-z0-9_-]{1,64}")


def ist_gueltige_peer_id(peer_id) -> bool:
    return isinstance(peer_id, str) and bool(PEER_ID_ZULAESSIG_RX.fullmatch(peer_id))


def sitzung_ok(peer_id: str, body: dict) -> bool:
    """
    Darf dieser Aufrufer im Namen von peer_id handeln?

    'poll' holt die Warteschlange eines Knotens ab **und leert sie**. Ohne
    Nachweis konnte damit jeder, der eine Peer-ID kennt — und die gibt
    ?action=peers an jeden heraus —, fremde Post abgreifen und die Zustellung
    zuverlaessig verhindern, ohne dass es auffaellt. Dasselbe galt fuer
    'heartbeat', das Anzeigename und Faehigkeiten eines lebenden Knotens
    ueberschreibt.

    Der Nachweis ist ein Sitzungsgeheimnis, das 'register' ausgibt.

    Uebergang: Knoten ohne hinterlegtes Geheimnis (aeltere Clients, oder per
    heartbeat neu angelegt) verhalten sich wie bisher.
    """
    p = _peers.get(peer_id)
    if p is None:
        return True                       # neu → wird angelegt
    hinterlegt = str(p.get("session", ""))
    if not hinterlegt:
        return True                       # Altbestand
    return secrets.compare_digest(hinterlegt, str(body.get("session", "")))


def _id_aus_pubkey(pubkey_hex: str) -> str:
    """
    Peer-ID aus dem oeffentlichen Schluessel ableiten (leer bei Unsinn).

    Schluessel und Signaturen sind hexadezimal, nicht Base64 — OWLP soll
    sich von einem Papierausdruck neu bauen lassen (Spec §13.5), und Hex
    kennt nur 0-9 und a-f.
    """
    try:
        roh = bytes.fromhex(pubkey_hex)
        if len(roh) != 32:
            return ""
        return hashlib.sha512(roh).digest()[:ID_BYTES].hex()
    except Exception:
        return ""


def _feld(wert) -> bytes:
    """Ein Feld der Signaturbasis: Byte-Laenge, Doppelpunkt, Inhalt."""
    b = str(wert).encode("utf-8")
    return str(len(b)).encode("ascii") + b":" + b


# ── Ed25519-Signaturpruefung, reine Standardbibliothek ─────────────────────
#
# Ed25519 gehoert nicht zur Python-Standardbibliothek. Frueher stand hier:
# 'cryptography' probieren, sonst den Nachweis durchwinken (`return True`).
#
# Die Begruendung war, die eigentliche Sicherheit liege bei den Empfaengern.
# Das greift zu kurz: Wer eine fremde ID besetzt, **empfaengt deren Post** —
# jede relay_cipher und relay_message an diese ID landet bei ihm — und sperrt
# den rechtmaessigen Inhaber aus. Ein Fehlschlag nach "gueltig" ist die
# schlechteste Richtung, in die eine Pruefung fallen kann.
#
# Fail-closed ging aber auch nicht: Jeder aktuelle Browser meldet sich mit
# Schluessel an; ohne 'cryptography' waere kein einziger mehr hereingekommen.
# Deshalb hier die Verifikation nach RFC 8032 — rund 50 Zeilen, nur hashlib
# und Ganzzahlarithmetik, kein pip. Das passt zur Regel des Projekts
# ("Kein pip. Reine Python-Stdlib.") und zur Designregel #1: Wer die Spec
# ausdruckt, kann auch das hier nachbauen.
#
# Nur PRUEFEN, nicht signieren — der Server besitzt keine Schluessel.

_ED_P = 2**255 - 19
_ED_L = 2**252 + 27742317777372353535851937790883648493
_ED_D = (-121665 * pow(121666, _ED_P - 2, _ED_P)) % _ED_P
_ED_I = pow(2, (_ED_P - 1) // 4, _ED_P)


def _ed_recover_x(y: int, sign: int):
    if y >= _ED_P:
        return None
    xx = (y * y - 1) * pow(_ED_D * y * y + 1, _ED_P - 2, _ED_P)
    x = pow(xx, (_ED_P + 3) // 8, _ED_P)
    if (x * x - xx) % _ED_P != 0:
        x = (x * _ED_I) % _ED_P
    if (x * x - xx) % _ED_P != 0:
        return None
    if (x & 1) != sign:
        x = _ED_P - x
    return x


# Erweiterte Koordinaten (X, Y, Z, T)
_ED_G_Y = 4 * pow(5, _ED_P - 2, _ED_P) % _ED_P
_ED_G_X = _ed_recover_x(_ED_G_Y, 0)
_ED_G = (_ED_G_X, _ED_G_Y, 1, _ED_G_X * _ED_G_Y % _ED_P)


def _ed_add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _ED_P
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _ED_P
    C = 2 * P[3] * Q[3] * _ED_D % _ED_P
    D = 2 * P[2] * Q[2] % _ED_P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _ED_P, G * H % _ED_P, F * G % _ED_P, E * H % _ED_P)


def _ed_mul(s: int, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _ed_add(Q, P)
        P = _ed_add(P, P)
        s >>= 1
    return Q


def _ed_gleich(P, Q) -> bool:
    if (P[0] * Q[2] - Q[0] * P[2]) % _ED_P != 0:
        return False
    return (P[1] * Q[2] - Q[1] * P[2]) % _ED_P == 0


def _ed_punkt_aus_bytes(b: bytes):
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _ed_recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _ED_P)


def ed25519_pruefe(signatur: bytes, nachricht: bytes, pubkey: bytes) -> bool:
    """Ed25519-Signatur pruefen (RFC 8032). True = gueltig."""
    if len(signatur) != 64 or len(pubkey) != 32:
        return False
    A = _ed_punkt_aus_bytes(pubkey)
    if A is None:
        return False
    Rs = signatur[:32]
    R = _ed_punkt_aus_bytes(Rs)
    if R is None:
        return False
    S = int.from_bytes(signatur[32:], "little")
    if S >= _ED_L:
        return False
    k = int.from_bytes(
        hashlib.sha512(Rs + pubkey + nachricht).digest(), "little") % _ED_L
    return _ed_gleich(_ed_mul(S, _ED_G), _ed_add(R, _ed_mul(k, A)))


def _pruefe_anmeldung(pubkey_hex: str, ts, sig_hex: str) -> bool:
    """Prueft den Besitznachweis zum Schluessel."""
    try:
        if abs(time.time() * 1000 - float(ts)) > 120_000:
            return False  # aelter als zwei Minuten: mitgeschnitten
        basis = b"owlp-reg-v1" + _feld(pubkey_hex) + _feld(int(ts))
        return ed25519_pruefe(bytes.fromhex(sig_hex), basis,
                              bytes.fromhex(pubkey_hex))
    except Exception:
        return False

_lock        = threading.Lock()
_peers: dict = {}
_last_clean  = 0.0
# empfaenger_id -> Liste wartender Nachrichten. Bleibt bestehen, auch wenn
# der Empfaenger laengst aus _peers verschwunden ist — genau dafuer ist es da.
_postfach: dict = {}
# Schmalband-Rueckrichtung (Nachtrag E): Nachrichten von Browser-Nutzern auf
# dem Meshtastic-Kanal, die ins LoRa-Netz weitergeschickt werden sollen.
# Die Bruecke pollt GET /bruecke_raus und leert diese Liste.
_bruecke_raus: list = []


def _postfach_ablegen(empfaenger: str, eintrag: dict) -> bool:
    """Legt eine Nachricht ins Postfach. False, wenn kein Platz mehr ist."""
    fach = _postfach.setdefault(empfaenger, [])

    # Schon vorhanden? Dieselbe Nachricht kommt ueber mehrere Wege an.
    mid = eintrag.get("msg_id")
    if mid and any(e.get("msg_id") == mid for e in fach):
        return True

    gesamt = sum(len(v) for v in _postfach.values())
    if gesamt >= POSTFACH_GESAMT:
        # Voll: die aelteste Nachricht im groessten Fach weicht. So trifft
        # es den Vielschreiber und nicht den, der eine einzelne wichtige
        # Nachricht erwartet.
        groesstes = max(_postfach, key=lambda k: len(_postfach[k]), default=None)
        if groesstes and _postfach[groesstes]:
            _postfach[groesstes].pop(0)
        else:
            return False

    fach.append(eintrag)
    if len(fach) > POSTFACH_JE_PEER:
        del fach[:len(fach) - POSTFACH_JE_PEER]
    return True


def _postfach_abholen(empfaenger: str) -> list:
    """Gibt wartende Nachrichten heraus und leert das Fach."""
    fach = _postfach.pop(empfaenger, [])
    grenze = time.time() - POSTFACH_TTL
    return [e for e in fach if e.get("ts", 0) >= grenze]


def _postfach_aufraeumen() -> None:
    grenze = time.time() - POSTFACH_TTL
    for eid in list(_postfach):
        rest = [e for e in _postfach[eid] if e.get("ts", 0) >= grenze]
        if rest:
            _postfach[eid] = rest
        else:
            del _postfach[eid]

# ---------------------------------------------------------------- Lokale Stick-Entdeckung
# Jeder Stick sendet UDP-Broadcasts ins lokale Netz und sammelt Nachbar-Sticks.
# Kein mDNS, kein pip — nur Python-Stdlib und UDP-Broadcast auf Port 42424.

DISCOVERY_PORT     = 42424
DISCOVERY_INTERVAL = 15   # Sekunden zwischen Broadcasts
DISCOVERY_TIMEOUT  = 60   # Sekunden bis ein Stick als offline gilt

_nearby_lock   = threading.Lock()
_nearby_sticks: dict = {}  # url -> last_seen timestamp


def _local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _discovery_broadcaster(server_port: int):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    while True:
        try:
            ip  = _local_ip()
            msg = json.dumps({
                "type": "owlp_announce",
                "url":  f"http://{ip}:{server_port}/signaling.php",
            }).encode()
            sock.sendto(msg, ("255.255.255.255", DISCOVERY_PORT))
        except Exception:
            pass
        time.sleep(DISCOVERY_INTERVAL)


def _discovery_listener(own_port: int):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("", DISCOVERY_PORT))
    except Exception as e:
        print(f"[Discovery] Listener konnte Port {DISCOVERY_PORT} nicht binden: {e}")
        return
    sock.settimeout(2.0)
    own_url_prefix = f":{own_port}/signaling.php"
    while True:
        try:
            data, _ = sock.recvfrom(1024)
            msg = json.loads(data.decode())
            if msg.get("type") == "owlp_announce":
                url = msg.get("url", "").strip()
                # Eigene URL nicht als Nachbar eintragen
                if url and not url.endswith(own_url_prefix):
                    with _nearby_lock:
                        _nearby_sticks[url] = time.time()
        except socket.timeout:
            pass
        except Exception:
            pass


# ---------------------------------------------------------------- Peer-State

def _new_peer(peer_id: str) -> dict:
    now = time.time()
    return {
        "id": peer_id, "capabilities": [], "nickname": "", "pubkey": "",
        "session": "",
        "joined": now, "heartbeat": now,
        "offers": [], "answers": [], "ice": [],
        "relay_pubkeys": [], "relay_ciphers": [],
        "relay_messages": [],  # Plaintext-Relay fuer Browser ohne crypto.subtle
    }


def _cleanup():
    global _last_clean
    now = time.time()
    if now - _last_clean < CLEANUP_EVERY:
        return
    _last_clean = now
    cutoff = now - PEER_TIMEOUT
    stale = [pid for pid, p in _peers.items() if p["heartbeat"] < cutoff]
    for pid in stale:
        del _peers[pid]
    # Das Postfach ueberlebt das Verschwinden seines Empfaengers — es hat
    # seine eigene, viel laengere Frist.
    _postfach_aufraeumen()


# ---------------------------------------------------------------- Signaling-Logik

def _fed_partner_laden() -> dict:
    """Aktive Federation-Partner. Abgelaufene faellt weg wie in PHP."""
    try:
        with open(FEDERATION_FILE, encoding="utf-8") as f:
            daten = json.load(f)
    except Exception:
        return {}
    if not isinstance(daten, dict):
        return {}
    grenze = time.time() - FEDERATION_TIMEOUT
    return {u: p for u, p in daten.items()
            if isinstance(p, dict) and float(p.get("last_seen", 0)) >= grenze}


def _fed_partner_speichern(url: str, name: str) -> None:
    """Partner eintragen und dabei Abgelaufene bereinigen.

    Aufrufbar NUR ueber die geschuetzte Aktion `fed_register` -- siehe die
    Schranke in do_GET/do_POST. Ohne sie konnte sich bis zum 01.09.2026 jeder
    eintragen und bekam den ueberregionalen Verkehr im Klartext zugestellt
    (CLAUDE.md Nr. 27).
    """
    with _fed_lock:
        try:
            with open(FEDERATION_FILE, encoding="utf-8") as f:
                daten = json.load(f)
            if not isinstance(daten, dict):
                daten = {}
        except Exception:
            daten = {}
        daten[url] = {"url": url, "name": name, "last_seen": time.time()}
        grenze = time.time() - FEDERATION_TIMEOUT * 2
        daten = {u: p for u, p in daten.items()
                 if isinstance(p, dict) and float(p.get("last_seen", 0)) >= grenze}
        try:
            with open(FEDERATION_FILE, "w", encoding="utf-8") as f:
                json.dump(daten, f)
        except Exception:
            pass


def _channel_gateways_suchen(channel: str) -> list:
    """Die besten Uplink-Gateways fuer einen ueberregionalen Kanal.

    Die Kanalgrenze sitzt hier -- nur `national` und `global` werden
    weitergereicht. Ein anderer Kanal bekommt eine leere Liste und damit
    keinen Sprung nach draussen.
    """
    if channel not in ("national", "global"):
        return []
    try:
        with open(REGISTRY_FILE, encoding="utf-8") as f:
            daten = json.load(f)
    except Exception:
        return []
    if not isinstance(daten, dict):
        return []
    kandidaten = []
    for node in daten.get("nodes", []) or []:
        if not isinstance(node, dict):
            continue
        if not node.get("active"):
            continue
        if not node.get("uplinks"):        # nur Knoten mit Aussenkanal
            continue
        url = str(node.get("signaling", "")).rstrip("/")
        if not url:
            continue
        try:
            punkte = int(node.get("score", 0))
        except Exception:
            punkte = 0
        kandidaten.append((punkte, url + "/signaling.php"))
    kandidaten.sort(key=lambda k: k[0], reverse=True)
    return [u for _, u in kandidaten[:GATEWAY_ANZAHL]]


def _route_hop_senden(ziel_url: str, nutzlast: bytes) -> bool:
    """Einen Weiterleitungssprung absetzen. True nur bei echter Antwort."""
    try:
        req = urllib.request.Request(
            ziel_url + "?action=channel_route", data=nutzlast,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=FED_HTTP_TIMEOUT) as r:
            return bool(r.read())
    except Exception:
        # Bewusst still nach aussen, aber das ERGEBNIS wird zurueckgegeben und
        # fliesst in "weitergeleitet" ein. Der Aufrufer erfaehrt also, ob der
        # Sprung getragen hat -- anders als frueher, wo niemand es erfuhr.
        return False


def _channel_route(body: dict) -> dict:
    """Ueberregionale Kanaele (national/global) -- nachgezogen aus
    signaling.php am 01.09.2026, CLAUDE.md Nr. 26.

    ABSICHTLICH AUSSERHALB der globalen Sperre. Die Weiterleitung macht
    blockierendes HTTP: bis FED_HTTP_TIMEOUT je Ziel, mal bis zu
    GATEWAY_ANZAHL Gateways plus Federation-Partner. Unter `_lock` wuerde das
    JEDE andere Anfrage anhalten -- auf einem Stick mit mehreren pollenden
    Browsern ein spuerbarer Stillstand. signaling.php hat das Problem nicht,
    dort ist jede Anfrage ein eigener Prozess.

    Also: verteilen unter der Sperre (kurz), weiterleiten ohne sie.
    """
    msg = body.get("msg") or {}
    if not isinstance(msg, dict):
        return {"ok": False, "fehler": "from und text erforderlich"}
    channel = str(msg.get("channel") or body.get("channel") or "general")
    text    = str(msg.get("text") or "").strip()
    sender  = str(msg.get("from") or "").strip()
    msg_id  = str(msg.get("msg_id") or secrets.token_hex(4))
    ist_hop = bool(body.get("_route_hop"))
    if not text or not sender:
        return {"ok": False, "fehler": "from und text erforderlich"}

    # Der Typ wird GESETZT, nicht aus der Eingabe gelesen. Damit kann diese
    # Aktion ausschliesslich chat_broadcast erzeugen und niemals als
    # Verstaerker fuer Direktnachrichten dienen -- dieselbe harte Grenze wie
    # bei kanal_fanout, nur noch strenger gezogen: Ein mitgeschicktes "to"
    # faellt dabei ersatzlos weg.
    nutzlast_str = json.dumps({
        "type":        "chat_broadcast",
        "from":        sender,
        "channel":     channel,
        "text":        text,
        "sender_name": str(msg.get("sender_name") or sender),
        "timestamp":   int(float(msg.get("timestamp") or time.time() * 1000)),
        "msg_id":      msg_id,
        "routed":      True,
    })
    eintrag = {"from": sender, "payload": nutzlast_str,
               "ts": time.time(), "msg_id": msg_id}

    # --- Schritt 1: lokal verteilen, kurz unter der Sperre ---------------
    jetzt    = time.time()
    verteilt = 0
    with _lock:
        _cleanup()
        for pid in list(_peers.keys()):
            p = _peers.get(pid)
            if not p or jetzt - p.get("heartbeat", 0) >= PEER_TIMEOUT:
                continue
            p["relay_messages"] = (p["relay_messages"] + [eintrag])[-50:]
            verteilt += 1

    # --- Schritt 2: genau EIN Sprung nach draussen, ohne Sperre ----------
    weitergeleitet = False
    if not ist_hop:
        hop = json.dumps({"msg": msg, "channel": channel,
                          "_route_hop": True}).encode("utf-8")
        # a) Uplink-Gateways aus registry.json. Die Kanalgrenze (nur
        #    national/global) sitzt in _channel_gateways_suchen.
        for gw in _channel_gateways_suchen(channel):
            if _route_hop_senden(gw, hop):
                weitergeleitet = True
        # b) Federation-Partner. ABWEICHUNG von signaling.php, mit Absicht:
        #    Dort stand `$weitergeleitet = true;` OHNE Blick auf das Ergebnis,
        #    also auch wenn kein Partner erreichbar war -- "Erfolg ohne
        #    Erfolg" (Bug 19a). Hier zaehlt nur, was getragen hat.
        #    signaling.php ist am selben Tag nachgezogen worden.
        for partner in _fed_partner_laden().values():
            url = str(partner.get("url", "")).rstrip("/")
            if url and _route_hop_senden(url, hop):
                weitergeleitet = True
    return {"ok": True, "verteilt": verteilt, "weitergeleitet": weitergeleitet}


def handle_signaling(action: str, params: dict, body: dict) -> dict:
    # Vor der globalen Sperre abgefangen: siehe _channel_route().
    if action == "channel_route":
        return _channel_route(body)

    with _lock:
        _cleanup()

        if action == "register":
            pubkey = str(body.get("pubkey", ""))
            peer_id = _id_aus_pubkey(pubkey)

            if peer_id:
                # Die ID wird aus dem Schluessel berechnet, nicht vom Client
                # uebernommen. Damit ist ausgeschlossen, dass jemand eine
                # fremde ID beansprucht — er muesste den Schluessel besitzen,
                # der genau diesen Fingerabdruck ergibt.
                if not _pruefe_anmeldung(pubkey, body.get("reg_ts", 0),
                                         str(body.get("reg_sig", ""))):
                    return {"ok": False, "error": "Anmeldenachweis ungueltig"}
            else:
                # Aelterer Knoten ohne Schluessel: Er bekommt eine zufaellige
                # ID und kann mitreden, seine Nachrichten gelten bei den
                # anderen aber als ungeprueft.
                preferred = str(body.get("preferred_id", ""))
                peer_id = (preferred if PEER_ID_RX.fullmatch(preferred)
                                        and preferred not in _peers
                           else secrets.token_hex(ID_BYTES))

            p = _new_peer(peer_id)
            p["capabilities"] = body.get("capabilities", [])
            p["nickname"] = str(body.get("nickname", ""))[:20]
            p["pubkey"] = pubkey
            p["session"] = secrets.token_hex(16)
            _peers[peer_id] = p
            return {"ok": True, "peer_id": peer_id, "session": p["session"]}

        if action == "heartbeat":
            peer_id = body.get("peer_id", "")
            if not ist_gueltige_peer_id(peer_id):
                return {"ok": False, "error": "Ungueltige peer_id"}
            if not sitzung_ok(peer_id, body):
                return {"ok": False, "error": "Sitzung ungueltig"}
            if peer_id in _peers:
                _peers[peer_id]["heartbeat"] = time.time()
                if body.get("capabilities"):
                    _peers[peer_id]["capabilities"] = body["capabilities"]
                # Nickname: "nickname" in body pruefen, nicht Wahrheitswert --
                # sonst liesse sich ein Name nie wieder loeschen.
                if "nickname" in body:
                    _peers[peer_id]["nickname"] = str(body["nickname"] or "")[:20]
            else:
                # Peer durch Timeout geloescht — automatisch neu registrieren.
                # Das mitgeschickte Sitzungsgeheimnis wird uebernommen, damit
                # der rechtmaessige Knoten geschuetzt bleibt, ohne sich neu
                # anmelden zu muessen.
                p = _new_peer(peer_id)
                p["capabilities"] = body.get("capabilities", [])
                p["nickname"] = str(body.get("nickname", ""))[:20]
                p["session"] = str(body.get("session", ""))
                _peers[peer_id] = p
            return {"ok": True}

        if action == "peers":
            my_id = params.get("peer_id", "")
            result = [
                {"id": p["id"], "capabilities": p["capabilities"],
                 "nickname": p.get("nickname", ""),
                 # Der Schluessel wird mitgeliefert, damit Empfaenger
                 # Signaturen pruefen koennen. Faelschen bringt nichts:
                 # Jeder rechnet selbst nach, ob er zur ID passt.
                 "pubkey": p.get("pubkey", ""),
                 "joined": p["joined"]}
                for pid, p in _peers.items() if pid != my_id
            ]
            return {"ok": True, "peers": result, "total": len(result)}

        if action == "offer":
            f, t, sdp = body.get("from",""), body.get("to",""), body.get("sdp","")
            if not sdp or not ist_gueltige_peer_id(f) or not ist_gueltige_peer_id(t):
                return {"ok": False}
            if t in _peers:
                _peers[t]["offers"] = (_peers[t]["offers"] + [{"from":f,"sdp":sdp,"ts":time.time()}])[-10:]
            return {"ok": True}

        if action == "answer":
            f, t, sdp = body.get("from",""), body.get("to",""), body.get("sdp","")
            if not sdp or not ist_gueltige_peer_id(f) or not ist_gueltige_peer_id(t):
                return {"ok": False}
            if t in _peers:
                _peers[t]["answers"] = (_peers[t]["answers"] + [{"from":f,"sdp":sdp,"ts":time.time()}])[-10:]
            return {"ok": True}

        if action == "ice":
            f, t, c = body.get("from",""), body.get("to",""), body.get("candidate","")
            if not c or not ist_gueltige_peer_id(f) or not ist_gueltige_peer_id(t): return {"ok": False}
            if t in _peers:
                _peers[t]["ice"] = (_peers[t]["ice"] + [{"from":f,"candidate":c,"ts":time.time()}])[-50:]
            return {"ok": True}

        if action == "relay_pubkey":
            f, t, k = body.get("from",""), body.get("to",""), body.get("pubkey","")
            if not k or not ist_gueltige_peer_id(f) or not ist_gueltige_peer_id(t): return {"ok": False}
            if t in _peers:
                _peers[t]["relay_pubkeys"] = (_peers[t]["relay_pubkeys"] + [{"from":f,"pubkey":k,"ts":time.time()}])[-20:]
            return {"ok": True}

        if action == "relay_cipher":
            f, t = body.get("from",""), body.get("to","")
            iv, ct = body.get("iv",""), body.get("ciphertext","")
            if not iv or not ct or not ist_gueltige_peer_id(f) or not ist_gueltige_peer_id(t): return {"ok": False}
            eintrag = {"from": f, "iv": iv, "ciphertext": ct, "ts": time.time(),
                       "msg_id": body.get("msg_id", ""), "cipher": True}
            if t in _peers:
                _peers[t]["relay_ciphers"] = (_peers[t]["relay_ciphers"] + [eintrag])[-50:]
                return {"ok": True, "zustellung": "direkt"}
            # Auch verschluesselte Nachrichten wandern ins Postfach. Der
            # Server sieht dabei weiterhin nur Geheimtext.
            abgelegt = _postfach_ablegen(t, eintrag)
            return {"ok": True, "zustellung": "postfach" if abgelegt else "verworfen"}

        if action == "kanal_fanout":
            # Kanalverteilung: EIN Aufruf, der Server legt die Rundnachricht in
            # die Postfaecher aller angemeldeten Knoten.
            #
            # Warum: Eine Rundnachricht ging bis 31.08.2026 ueber den
            # Rueckfallweg an hoechstens sechs Empfaenger, und weitergereicht
            # wurde nur ueber offene WebRTC-Kanaele. Haengen alle ueber
            # Mobilfunk, traegt nichts den Rest. Gemessen: elf Rueckfall-Knoten,
            # sechs bedient, einer angekommen, kein Fehler gemeldet.
            #
            # Warum der Server das darf: Er sieht den Inhalt oeffentlicher
            # Kanaele ohnehin - 'relay_plain' legt die Nutzlast im Klartext ab.
            # Direktnachrichten laufen ueber 'relay_cipher' und bleiben fuer
            # ihn unlesbar.
            #
            # Die harte Grenze: NUR chat_broadcast. Sonst waere die Aktion ein
            # Verstaerker fuer Direktnachrichten. Der Typ wird aus der Nutzlast
            # gelesen und geprueft, nicht geglaubt.
            f = body.get("from", "")
            payload = body.get("payload", "")
            if not payload or not ist_gueltige_peer_id(f):
                return {"ok": False}
            try:
                nutzlast = json.loads(payload)
            except Exception:
                return {"ok": False, "error": "Nutzlast unlesbar"}
            if not isinstance(nutzlast, dict) or nutzlast.get("type") != "chat_broadcast":
                return {"ok": False, "error": "Nur chat_broadcast"}
            eintrag = {"from": f, "payload": payload, "ts": time.time(),
                       "msg_id": body.get("msg_id", "")}
            n = 0
            for pid in list(_peers.keys()):
                if pid == f:
                    continue
                _peers[pid]["relay_messages"] = (_peers[pid]["relay_messages"] + [eintrag])[-50:]
                n += 1
            return {"ok": True, "zustellung": "kanal", "empfaenger": n}

        if action == "fed_register":
            # GESCHUETZT: siehe die Schranke in do_GET/do_POST. Ohne sie konnte
            # sich jeder eintragen und bekam den ueberregionalen Verkehr im
            # Klartext zugestellt (CLAUDE.md Nr. 27).
            url  = str(body.get("url", "")).strip()
            name = str(body.get("name", "Unbekannt"))[:60]
            if not url or not (url.startswith("http://") or url.startswith("https://")):
                return {"ok": False, "error": "Ungueltige URL"}
            _fed_partner_speichern(url, name)
            return {"ok": True}

        if action == "fed_peers":
            # Ebenfalls geschuetzt: Die Partnerliste ist eine Auskunft ueber
            # die Netztopologie.
            return {"ok": True, "partners": list(_fed_partner_laden().values())}

        if action == "relay_plain":
            # Plaintext-Relay fuer Browser ohne crypto.subtle (HTTP auf LAN-IP).
            f, t = body.get("from",""), body.get("to","")
            payload = body.get("payload","")
            if not payload or not ist_gueltige_peer_id(f) or not ist_gueltige_peer_id(t): return {"ok": False}
            eintrag = {"from": f, "payload": payload, "ts": time.time(),
                       "msg_id": body.get("msg_id", "")}
            if t in _peers:
                _peers[t]["relay_messages"] = (_peers[t]["relay_messages"] + [eintrag])[-50:]
                return {"ok": True, "zustellung": "direkt"}
            # Empfaenger gerade nicht da: aufheben statt wegwerfen. Der
            # Absender erfaehrt das ueber "zustellung" und kann es anzeigen.
            abgelegt = _postfach_ablegen(t, eintrag)
            return {"ok": True, "zustellung": "postfach" if abgelegt else "verworfen"}

        if action == "poll":
            peer_id = body.get("peer_id", "")
            empty = {"ok": False, "offers":[], "answers":[], "ice":[],
                     "relay_pubkeys":[], "relay_ciphers":[], "relay_messages":[], "messages":[]}
            if not peer_id or peer_id not in _peers:
                return empty
            if not sitzung_ok(peer_id, body):
                return dict(empty, error="Sitzung ungueltig")
            p = _peers[peer_id]

            # Was im Postfach lag, wird jetzt zugestellt — nach Art getrennt,
            # damit der Client es wie frisch eingetroffene Nachrichten
            # behandeln kann.
            wartend = _postfach_abholen(peer_id)
            aus_postfach_klar   = [e for e in wartend if not e.get("cipher")]
            aus_postfach_cipher = [e for e in wartend if e.get("cipher")]

            msgs = (
                [{"action":"offer",  "from":o["from"], "sdp":o["sdp"]}       for o in p["offers"]]  +
                [{"action":"answer", "from":a["from"], "sdp":a["sdp"]}       for a in p["answers"]] +
                [{"action":"ice",    "from":i["from"], "candidate":i["candidate"]} for i in p["ice"]]
            )
            data = {
                "ok": True,
                "offers":          p["offers"],
                "answers":         p["answers"],
                "ice":             p["ice"],
                "relay_pubkeys":   p["relay_pubkeys"],
                "relay_ciphers":   p["relay_ciphers"] + aus_postfach_cipher,
                "relay_messages":  p["relay_messages"] + aus_postfach_klar,
                "messages":        msgs,
                # Damit der Empfaenger weiss, dass etwas nachgereicht wurde.
                "nachgereicht":    len(wartend),
            }
            p["offers"] = p["answers"] = p["ice"] = []
            p["relay_pubkeys"] = p["relay_ciphers"] = p["relay_messages"] = []
            p["heartbeat"] = time.time()
            return data

        if action == "leave":
            _peers.pop(body.get("peer_id",""), None)
            return {"ok": True}

        # Schmalband-Rueckrichtung: Browser legt Meshtastic-Kanal-Nachrichten hier ab,
        # Bruecke pollt und sendet sie weiter ans Funkgeraet.
        if action == "bruecke_raus":
            methode = body.get("methode", "ablegen")
            if methode == "abholen":
                msgs = list(_bruecke_raus)
                _bruecke_raus.clear()
                return {"ok": True, "nachrichten": msgs}
            # ablegen
            text = str(body.get("text", "")).strip()
            sender = str(body.get("from", "")).strip()
            if not text or not sender:
                return {"ok": False}
            _bruecke_raus.append({
                "from": sender, "text": text,
                "msg_id": body.get("msg_id", ""),
                "channel": body.get("channel", "meshtastic"),
                "ts": time.time(),
            })
            if len(_bruecke_raus) > 100:
                _bruecke_raus.pop(0)
            return {"ok": True}

        # Schmalband-Bruecke: Nachricht aus LoRa/Funk ins Breitband-Netz einspeisen.
        # Die Brücke (meshtastic_bridge.py) sendet hierher; der Server verteilt
        # die Nachricht sofort an alle aktiven Peers via relay_messages.
        # Feld schmalband=true signalisiert dem Empfaenger: keine Signatur vorhanden.
        if action == "bruecke":
            msg = body.get("msg", {})
            text = str(msg.get("text", "")).strip()
            sender = str(msg.get("from", "")).strip()
            if not text or not sender:
                return {"ok": False, "fehler": "from und text erforderlich"}

            # Adressierung vom Funk aus: "[OWLP:kennung] Text".
            #
            # Die Bruecke hat das Praefix abgetrennt und schickt die Kennung
            # als 'to'. Hier wird sie auf eine vollstaendige Peer-ID
            # aufgeloest.
            #
            # Das Praefix ist eine ADRESSE, kein Ausweis. Es entscheidet,
            # WOHIN zugestellt wird — niemals, ob geprueft wird. Der Umschlag
            # traegt weiter 'schmalband': True, und der Empfaenger zeigt die
            # Nachricht als [LoRa] an.
            #
            # Bei Mehrdeutigkeit wird NICHT geraten: Acht Hex-Zeichen sind
            # 32 Bit, zwei Knoten koennen denselben Anfang haben. Lieber
            # oeffentlich zustellen als an den Falschen — im Kanal sieht es
            # der Gemeinte auch. Verworfen wird nie.
            to_praefix = str(msg.get("to", "")).strip().lower()
            if to_praefix and not re.fullmatch(r"[0-9a-f]{4,32}", to_praefix):
                to_praefix = ""

            jetzt  = time.time()
            lebend = [pid for pid, p in list(_peers.items())
                      if jetzt - p["heartbeat"] < PEER_TIMEOUT]
            zustellung, ziel = "kanal", ""
            if to_praefix:
                treffer = [pid for pid in lebend if pid.startswith(to_praefix)]
                if len(treffer) == 1:
                    zustellung, ziel = "direkt", treffer[0]

            eintrag = {
                "from": sender,
                "payload": json.dumps({
                    "type":        "chat_direct" if zustellung == "direkt"
                                   else "chat_broadcast",
                    **({"to": ziel} if zustellung == "direkt" else {}),
                    "from":        sender,
                    "channel":     msg.get("channel", "general"),
                    "text":        text,
                    "sender_name": msg.get("sender_name", sender),
                    "timestamp":   msg.get("timestamp", int(time.time() * 1000)),
                    "msg_id":      msg.get("msg_id", os.urandom(4).hex()),
                    "schmalband":  True,
                    # Herkunftsvermerk nach §3.1. Er gehoert zusaetzlich in die
                    # Nutzlast, weil nicht jeder Empfaenger den Umschlag
                    # auswertet: Der v1<->v2-Gateway liest aus
                    # 'relay_messages' nur 'payload' und uebersetzt es in einen
                    # v2-Umschlag. Stuende der Vermerk nur aussen, verloere
                    # eine Funknachricht beim Eintritt ins native Netz ihre
                    # Herkunft und erschiene dort als gewoehnliche unsignierte
                    # Nachricht.
                    #
                    # Das ist KEIN zweiter Weg, die Signaturpruefung
                    # abzuschalten: Der Client wertet 'link' erst aus, nachdem
                    # er geprueft hat, und nur um zu erklaeren, warum keine
                    # Signatur da war.
                    "link":        "narrowband",
                    "psk_ok":      bool(msg.get("psk_ok",     False)),
                    "psk_fehler":  bool(msg.get("psk_fehler", False)),
                }),
                "ts": time.time(),
                "msg_id": msg.get("msg_id", ""),
                # 'schmalband' gehoert auf den Umschlag, nicht nur in die
                # Nutzlast. Der Client setzt daraufhin die Signaturpruefung
                # aus — diese Entscheidung darf deshalb nicht aus einem Feld
                # stammen, das ein beliebiger Peer ueber 'relay_plain' selbst
                # mitschicken koennte. Nur dieser Bruecken-Endpunkt markiert
                # den Umschlag so; 'relay_plain' baut seinen Eintrag ohne.
                # In der Nutzlast bleibt es zusaetzlich stehen, damit aeltere
                # Clients weiterhin das [LoRa]-Kennzeichen anzeigen.
                "schmalband": True,
            }
            verteilt = 0
            for pid in ([ziel] if zustellung == "direkt" else lebend):
                p = _peers.get(pid)
                if not p:
                    continue
                p["relay_messages"] = (p["relay_messages"] + [eintrag])[-50:]
                verteilt += 1
            return {"ok": True, "verteilt": verteilt,
                    "zustellung": zustellung, "ziel": ziel}

        if action == "nearby":
            cutoff = time.time() - DISCOVERY_TIMEOUT
            with _nearby_lock:
                active = [url for url, ts in _nearby_sticks.items() if ts > cutoff]
            return {"ok": True, "urls": active}

        if action == "stats":
            compute = sum(1 for p in _peers.values() if "compute" in p.get("capabilities",[]))
            return {"ok": True, "total_peers": len(_peers),
                    "compute_nodes": compute, "timestamp": int(time.time())}

        if action == "debug":
            now = time.time()
            result = []
            for pid, p in _peers.items():
                result.append({
                    "id": pid,
                    "caps": p["capabilities"],
                    "heartbeat_ago_s": round(now - p["heartbeat"], 1),
                    "relay_queue": len(p["relay_messages"]),
                    "offers_queue": len(p["offers"]),
                    "answers_queue": len(p["answers"]),
                })
            return {"ok": True, "peers": result, "total": len(result), "server_time": int(now)}

        return {"ok": False, "error": f"Unbekannte Aktion: {action}"}


# ---------------------------------------------------------------- HTTP-Handler

class SignalingHandler(http.server.SimpleHTTPRequestHandler):

    def log_message(self, *_):
        pass  # kein Terminal-Spam

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin",  "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _captive_redirect(self):
        """Leitet Captive-Portal-Prüfungen auf welcome.html um → Browser-Popup."""
        body = b"<html><meta http-equiv='refresh' content='0;url=/welcome.html'></html>"
        self.send_response(302)
        self.send_header("Location", "/welcome.html")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def _parse(self):
        parsed = urllib.parse.urlparse(self.path)
        params = dict(urllib.parse.parse_qsl(parsed.query))
        return params.get("action", ""), params

    def _read_body(self):
        n = int(self.headers.get("Content-Length", 0))
        try:
            return json.loads(self.rfile.read(n)) if n else {}
        except Exception:
            return {}

    # ── Zugang zur Schmalband-Bruecke ──────────────────────────────────────
    #
    # Zwei Aktionen gehoeren allein der Bruecke (meshtastic_bridge.py), nicht
    # den Browsern:
    #
    #   bruecke               speist Nachrichten ins Netz ein — mit gesetztem
    #                         Schmalband-Kennzeichen, der Empfaenger setzt
    #                         daraufhin die Signaturpruefung aus
    #   bruecke_raus abholen  leert die Browser→LoRa-Warteschlange
    #
    # Ausgenommen ist 'bruecke_raus ablegen': Das rufen die Browser selbst
    # auf, wenn sie Richtung Funk senden.
    #
    # Regel: Loopback ist immer erlaubt — so laeuft der Genesis-Stick, dort
    # sitzt die Bruecke auf demselben Geraet. Fuer eine entfernte Bruecke
    # legt man `bruecke_token.txt` neben den Server; dann ist genau dieses
    # Geheimnis noetig, als Kopfzeile X-OWLP-Bruecke oder Feld "token".
    #
    # Ohne diese Schranke konnte jeder die Signaturpruefung aller Empfaenger
    # aushebeln, indem er einfach an /bruecke postete.
    def _bruecke_erlaubt(self, body=None):
        adresse = (self.client_address[0] if self.client_address else "")
        if adresse in ("127.0.0.1", "::1", "localhost"):
            return True
        try:
            pfad = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "bruecke_token.txt")
            with open(pfad, encoding="utf-8") as f:
                token = f.read().strip()
        except Exception:
            token = ""
        if not token:
            return False          # kein Geheimnis hinterlegt → nur lokal
        if secrets.compare_digest(self.headers.get("X-OWLP-Bruecke", ""), token):
            return True
        mitgeschickt = str((body or {}).get("token", ""))
        return secrets.compare_digest(mitgeschickt, token)

    def _bruecke_abgelehnt(self):
        self._json({"ok": False,
                    "fehler": "Bruecken-Endpunkt: nur lokal oder mit Token"},
                   status=403)

    # Federation-Endpunkte: dieselbe Schranke, eigene Meldung.
    # `fed_register` schrieb bis zum 01.09.2026 in signaling.php OHNE jede
    # Pruefung in die Partnerliste -- wer sich eintrug, bekam ueber
    # `channel_route` jede Nachricht aus national/global im Klartext.
    # Beim Nachziehen nach Python wurde die Schranke gleich mitgebaut,
    # statt die offene Tuer zu uebernehmen (CLAUDE.md Nr. 27).
    def _federation_abgelehnt(self):
        self._json({"ok": False,
                    "fehler": "Federation-Endpunkt: nur lokal oder mit Token"},
                   status=403)

    # ── Grossdateien: Archive und Modell ──────────────────────────────────
    #
    # Bis 10.08.2026 lieferte der Server nur web/ aus (os.chdir). Archive
    # und Modell liegen daneben und waren damit fuer einen Nachbarn im
    # gleichen Netz UNERREICHBAR: Wer sich das Paket herunterlud, bekam
    # Ebene 1 vollstaendig und von Ebene 2 gar nichts — kein Wissen, keine
    # Notfallartikel, keine KI. Genau das faellt aber aus, wenn das Internet
    # weg ist und man nichts mehr nachladen kann.
    #
    # POSITIVLISTE, kein freier Dateizugriff: nur *.zim aus wissen/ und
    # *.gguf aus modelle/, nur der Dateiname ohne jeden Pfadanteil. Dieser
    # Server laeuft in einer Krise auf fremden Geraeten — er darf kein
    # Fenster ins Dateisystem oeffnen.
    def _paket_datei(self, name):
        """Loest einen angefragten Namen auf einen erlaubten Pfad auf."""
        name = urllib.parse.unquote(name)
        # Kein Pfadanteil, keine Tricks. "/" und "\" und ".." fliegen raus,
        # bevor irgendetwas zusammengesetzt wird.
        if not name or "/" in name or "\\" in name or ".." in name:
            return None
        stamm = pathlib.Path(__file__).resolve().parent.parent
        for ordner, endung in (("wissen", ".zim"), ("modelle", ".gguf")):
            if not name.lower().endswith(endung):
                continue
            p = (stamm / ordner / name)
            try:
                p = p.resolve()
                # Nach dem Aufloesen noch einmal pruefen, dass wir im
                # erlaubten Ordner gelandet sind — Symlinks umgehen sonst
                # die Namenspruefung oben.
                if p.parent != (stamm / ordner).resolve():
                    return None
            except OSError:
                return None
            if p.is_file():
                return p
        return None

    def _paket_liste(self):
        """Was dieser Knoten an Grossdateien weitergeben kann."""
        stamm = pathlib.Path(__file__).resolve().parent.parent
        raus = []
        for ordner, endung, art in (("wissen", ".zim", "archiv"),
                                    ("modelle", ".gguf", "modell")):
            d = stamm / ordner
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*" + endung)):
                raus.append({"name": p.name, "art": art,
                             "bytes": p.stat().st_size,
                             "url": "/paket/" + urllib.parse.quote(p.name)})
        return raus

    def _paket_senden(self, p):
        """Sendet eine Grossdatei — MIT Wiederaufnahme (HTTP Range).

        SimpleHTTPRequestHandler kann kein Range. Ohne das faengt ein
        14-GB-Download nach jedem Abbruch von vorn an; ueber WLAN in einer
        Krise ist das der Unterschied zwischen "kommt an" und "kommt nie an".
        """
        groesse = p.stat().st_size
        von, bis = 0, groesse - 1
        teil = False
        bereich = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d*)-(\d*)", bereich.strip()) if bereich else None
        if m:
            a, b = m.group(1), m.group(2)
            if a:
                von = int(a)
                if b:
                    bis = min(int(b), groesse - 1)
            elif b:                       # "bytes=-500" — die letzten 500
                von = max(0, groesse - int(b))
            if von > bis or von >= groesse:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{groesse}")
                self.end_headers()
                return
            teil = True

        self.send_response(206 if teil else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(bis - von + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", f'attachment; filename="{p.name}"')
        if teil:
            self.send_header("Content-Range", f"bytes {von}-{bis}/{groesse}")
        self.end_headers()
        rest = bis - von + 1
        try:
            with open(p, "rb") as f:
                f.seek(von)
                while rest > 0:
                    brocken = f.read(min(1024 * 256, rest))
                    if not brocken:
                        break
                    self.wfile.write(brocken)
                    rest -= len(brocken)
        except (BrokenPipeError, ConnectionResetError):
            pass          # Abbruch durch den Empfaenger — kein Fehler

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        host = self.headers.get("Host", "").split(":")[0].lower()

        # Grossdateien weitergeben — siehe _paket_datei().
        if path == "/paket" or path == "/paket/":
            self._json({"ok": True, "dateien": self._paket_liste()})
            return
        if path.startswith("/paket/"):
            p = self._paket_datei(path[len("/paket/"):])
            if p is None:
                self._json({"ok": False, "error": "Nicht vorhanden"}, 404)
                return
            self._paket_senden(p)
            return

        # Captive Portal: OS-Erkennungs-URLs → Redirect zu welcome.html
        # Dieser Zweig greift nur wenn dnsmasq alle DNS-Anfragen auf uns umleitet
        # (Pi-Hotspot-Modus). Im normalen Betrieb kommen diese Anfragen nie hier an.
        if path in _CAPTIVE_PATHS or host in _CAPTIVE_HOSTS:
            self._captive_redirect()
            return

        if self.path.startswith("/signaling.php"):
            action, params = self._parse()
            # Bruecken-Aktionen auch hier schuetzen — sonst laesst sich die
            # Schranke unten mit ?action=bruecke schlicht umgehen.
            if action in ("bruecke", "bruecke_raus_abholen") and not self._bruecke_erlaubt():
                self._bruecke_abgelehnt()
                return
            if action in ("fed_register", "fed_peers") and not self._bruecke_erlaubt():
                self._federation_abgelehnt()
                return
            self._json(handle_signaling(action, params, {}))
        elif urllib.parse.urlparse(self.path).path == "/bruecke_raus":
            # Bruecke liest hier Nachrichten ab, die Browser ins Funkgeraet schicken wollen
            if not self._bruecke_erlaubt():
                self._bruecke_abgelehnt()
                return
            self._json(handle_signaling("bruecke_raus", {}, {"methode": "abholen"}))
        elif urllib.parse.urlparse(self.path).path == "/Eulennetzwerk.zip":
            self._serve_zip()
        else:
            # HTML/JS/CSS nie aus dem Browser-Cache laden — verhindert dass
            # Geraete nach einem Update weiter mit alten Dateien laufen.
            # .html muss mit rein: steckt die Einstiegsseite im Cache, laedt
            # sie auch die alten Skripte nach, und der Nutzer sieht trotz
            # aktualisiertem Server weiter den alten Stand.
            #
            # .json gehoert seit 04.08.2026 dazu, und zwar aus einem
            # gewichtigeren Grund als Bequemlichkeit: Dahinter steckt
            # `registry.json` — die Liste der Server, ueber die ein Knoten
            # ueberhaupt ins Netz findet. Genau diese Liste ist das Mittel,
            # um Knoten umzulenken, wenn ein Server ausfaellt oder nicht mehr
            # vertrauenswuerdig ist. Steckt sie im Cache, laeuft der Browser
            # weiter die alten Adressen an und die Umlenkung verpufft.
            # Aufgefallen im Livetest: Eine geleerte registry.json wurde vom
            # Browser weiter mit dem alten Inhalt beantwortet.
            path = urllib.parse.urlparse(self.path).path
            if path.endswith(('.js', '.css', '.html', '.json')) or path.endswith('/'):
                self._no_cache = True
            super().do_GET()

    def _serve_zip(self):
        """Baut ein ZIP mit allen Dateien die zum Betrieb eines eigenen
        OWLP-Knotens nötig sind und sendet es als Download."""
        WEB_FILES = [
            "index.html", "welcome.html", "hilfe.html", "network.js",
            # Ohne diese beiden gibt es keine Identitaet und keine
            # Signaturpruefung — der Knoten waere nicht lauffaehig.
            "identity.js", "nacl-fast.js",
            # transport.js ebenso: network.js importiert es in Zeile 16
            # bedingungslos. Fehlt es, scheitert der ES-Modul-Import, und
            # damit laedt network.js ueberhaupt nicht — window.IlijaNetwork
            # bleibt undefiniert, kein Netz, kein Chat. Bis 08/2026 fehlte
            # die Datei in allen drei ZIP-Bauern; das heruntergeladene
            # Paket ergab einen toten Knoten.
            "transport.js",
            "owlp-chat-widget.js", "signaling_server.py",
            "registry.json", "ilija_kernel.py", "owlp2d.py",
            "signaling_server.go", "build_go.bat", "build_exe.bat",
            "hotspot.bat", "hotspot.ps1",
        ]
        # Vorkompilierte Binaries werden mitgepackt, wenn vorhanden
        OPTIONAL_BINS = [
            "OWLP_Server.exe", "owlp_server", "owlp_server_arm",
        ]
        README = (
            "Eulennetzwerk — Eigenen Knoten starten\n"
            "======================================\n\n"
            "Option A — kein Python nötig (empfohlen):\n"
            "  Windows:      OWLP_Server.exe doppelklicken\n"
            "  Linux x86:    chmod +x owlp_server && ./owlp_server 8080 .\n"
            "  Raspberry Pi: chmod +x owlp_server_arm && ./owlp_server_arm 8080 .\n\n"
            "Option B — Python 3 (falls vorhanden):\n"
            "  Windows:  starten.bat doppelklicken\n"
            "  Linux/Mac: chmod +x starten.sh && ./starten.sh\n\n"
            "Option C — selbst kompilieren:\n"
            "  Go:        build_go.bat (erzeugt .exe + Linux + ARM)\n"
            "  PyInstaller: build_exe.bat (erzeugt Windows-EXE)\n\n"
            "Danach im Browser aufrufen:\n"
            "  http://localhost:8080\n\n"
            "Andere Geräte im selben WLAN:\n"
            "  http://<deine-IP>:8080\n"
            "  (IP steht beim Start im Terminal)\n\n"
            "Das Netz verbindet sich automatisch mit anderen\n"
            "Eulennetzwerk-Knoten im selben Netzwerk.\n"
        )
        BAT = (
            "@echo off\n"
            "setlocal\n"
            "echo Eulennetzwerk startet...\n\n"
            "where python >nul 2>nul\n"
            "if %errorlevel%==0 (\n"
            "    echo Python gefunden.\n"
            "    python signaling_server.py 8080 .\n"
            "    goto end\n"
            ")\n\n"
            "if exist \"python\\python.exe\" (\n"
            "    echo Eingebettetes Python wird verwendet.\n"
            "    python\\python.exe signaling_server.py 8080 .\n"
            "    goto end\n"
            ")\n\n"
            "if exist \"OWLP_Server.exe\" (\n"
            "    echo Python nicht gefunden — starte OWLP_Server.exe\n"
            "    OWLP_Server.exe 8080 .\n"
            "    goto end\n"
            ")\n\n"
            "echo FEHLER: Kein Python und keine OWLP_Server.exe gefunden.\n"
            "echo Bitte python.org/downloads besuchen oder build_go.bat ausfuehren.\n"
            "pause\n"
            ":end\n"
        )
        SH = (
            "#!/bin/bash\n"
            "echo 'Eulennetzwerk startet...'\n"
            "IP=$(python3 -c \"import socket; s=socket.socket(); "
            "s.connect(('10.255.255.255',1)); print(s.getsockname()[0]); s.close()\" 2>/dev/null || echo 'localhost')\n"
            "echo \"Erreichbar unter: http://$IP:8080\"\n"
            "if command -v python3 &>/dev/null; then\n"
            "    python3 signaling_server.py 8080 .\n"
            "elif [ -f ./owlp_server ]; then\n"
            "    chmod +x ./owlp_server && ./owlp_server 8080 .\n"
            "elif [ -f ./owlp_server_arm ]; then\n"
            "    chmod +x ./owlp_server_arm && ./owlp_server_arm 8080 .\n"
            "else\n"
            "    echo 'FEHLER: Python 3 nicht gefunden und kein owlp_server binary vorhanden.'\n"
            "    exit 1\n"
            "fi\n"
        )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname in WEB_FILES + OPTIONAL_BINS:
                if os.path.isfile(fname):
                    zf.write(fname, fname)
            zf.writestr("LIES_MICH.txt", README)
            zf.writestr("starten.bat",   BAT)
            zf.writestr("starten.sh",    SH)
        data = buf.getvalue()

        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition",
                         'attachment; filename="Eulennetzwerk.zip"')
        self.send_header("Content-Length", str(len(data)))
        self._cors()
        self.end_headers()
        self.wfile.write(data)

    def send_response(self, code, message=None):
        super().send_response(code, message)
        if getattr(self, '_no_cache', False):
            self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self._no_cache = False

    def do_POST(self):
        if self.path.startswith("/signaling.php"):
            action, params = self._parse()
            body = self._read_body()
            # Bruecken-Aktionen auch hier schuetzen — sonst laesst sich die
            # Schranke unten mit ?action=bruecke schlicht umgehen.
            ist_bruecke = (action in ("bruecke", "bruecke_raus_abholen")
                           or (action == "bruecke_raus"
                               and body.get("methode") == "abholen"))
            if ist_bruecke and not self._bruecke_erlaubt(body):
                self._bruecke_abgelehnt()
                return
            if action in ("fed_register", "fed_peers") and not self._bruecke_erlaubt(body):
                self._federation_abgelehnt()
                return
            self._json(handle_signaling(action, params, body))
        elif self.path == "/bruecke":
            # Direkter Endpunkt fuer die Schmalband-Bruecke (meshtastic_bridge.py)
            body = self._read_body()
            if not self._bruecke_erlaubt(body):
                self._bruecke_abgelehnt()
                return
            self._json(handle_signaling("bruecke", {}, body))
        elif self.path == "/bruecke_raus":
            # Browser legt hier Nachrichten fuer das Funkgeraet ab — das ist
            # eine normale Client-Aktion und bleibt offen. Nur 'abholen'
            # (Leeren der Warteschlange) gehoert der Bruecke.
            body = self._read_body()
            if body.get("methode") == "abholen" and not self._bruecke_erlaubt(body):
                self._bruecke_abgelehnt()
                return
            self._json(handle_signaling("bruecke_raus", {}, body))
        else:
            self.send_error(405)


# ---------------------------------------------------------------- Einstiegspunkt

def run(port: int, directory: str):
    os.chdir(directory)

    # Lokale Stick-Entdeckung via UDP-Broadcast starten
    for target, kwargs in [
        (_discovery_broadcaster, {"server_port": port}),
        (_discovery_listener,    {"own_port":    port}),
    ]:
        t = threading.Thread(target=target, kwargs=kwargs, daemon=True)
        t.start()
    print(f"[Discovery] UDP-Broadcast auf Port {DISCOVERY_PORT} aktiv")

    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), SignalingHandler)
    print(f"[Signaling] Port {port} — {directory}")
    server.serve_forever()


if __name__ == "__main__":
    import sys
    port      = int(sys.argv[1])      if len(sys.argv) > 1 else 80
    directory = sys.argv[2]           if len(sys.argv) > 2 else "."
    run(port, directory)
