#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
from __future__ import annotations
"""
OWLP Discovery — findet andere Genesis-Sticks im lokalen Netz automatisch.
Kein pip. Reine Python-Stdlib.

Protokoll : UDP-Multicast 239.255.77.76:8089  (lokal, TTL=1)
Ankündigung: alle 30 Sekunden
             {
               "owlp":    "1.0",
               "url":     "http://192.168.x.x:8088",
               "name":    "...",
               "score":   42,          ← Zentralitäts-Score (neu)
               "uplinks": ["starlink"] ← verfügbare Außenkanäle (neu)
               "v": 2
             }

Score      : Uptime(h, max 24) × FederationsPartner × MAX_PEERS + Uplink-Bonus
             → wer den höchsten Score hat, trägt mehr Relay-Last
             → fällt er aus, übernimmt der nächste automatisch

Uplinks    : automatisch erkannt (Starlink-Gateway, Meshtastic-Bridge,
             Packet-Radio-Dire-Wolf), alle 60s neu geprüft
             → ein Einzel-Stick mit Starlink wird sofort Outbound-Gateway,
               unabhängig von seinem Score

Registry   : Neue Sticks → registry.json (source=discovery)
             Stale (>120s) → active=false
             Score + Uplinks werden mitgespeichert
"""

import ipaddress
import json
import os
import socket
import struct
import subprocess
import threading
import time
import argparse
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

MULTICAST_GROUP   = "239.255.77.76"
MULTICAST_PORT    = 8089
ANNOUNCE_INTERVAL = 30    # Sekunden zwischen Ankündigungen
STALE_TIMEOUT     = 120   # Sekunden bis ein Stick als offline gilt
UPLINK_SCAN_S     = 60    # Sekunden zwischen Uplink-Prüfungen
TTL               = 1     # Nur lokales Subnetz

# Obergrenze für Einträge in registry.json.
#
# Ohne sie kann jeder im WLAN durch Ankündigungen mit immer neuen URLs die
# Datei unbegrenzt wachsen lassen — und sie wird bei JEDER Ankündigung
# komplett gelesen und neu geschrieben. Auf einem Pi ist das ein wirksamer
# Erschöpfungsangriff.
MAX_KNOTEN        = 256

# Bonus-Werte für Außenverbindungen
UPLINK_BONUS = {
    "starlink":     100,   # Breitband-Satellit, global
    "packet_radio":  50,   # HF Kurzwelle, bis 10.000 km, kein Internet nötig
    "lora":          20,   # LoRa/Meshtastic, regional
}


def _jetzt() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DiscoveryDienst:
    def __init__(self, eigene_url: str, eigener_name: str,
                 registry_pfad: Path, max_peers: int = 16,
                 config_pfad: Path = None):
        self.eigene_url    = eigene_url.rstrip("/")
        self.eigener_name  = eigener_name
        self.registry_pfad = registry_pfad
        self._max_peers    = max_peers
        self._config_pfad  = config_pfad
        self._cfg          = self._lade_config()

        self._gesehen: dict  = {}   # url → letzter monotonic-Zeitstempel
        self._lock    = threading.Lock()
        self._laufend = True
        self._start_t = time.monotonic()

        self._uplinks: list  = []   # aktuell verfügbare Außenkanäle
        self._score: int     = 0

    # ── Score ─────────────────────────────────────────────────────────────────

    def _berechne_score(self) -> int:
        uptime_h     = min((time.monotonic() - self._start_t) / 3600, 24)
        partner      = self._aktive_partner()
        basis        = int(uptime_h * max(partner, 1) * self._max_peers)
        bonus        = sum(UPLINK_BONUS.get(u, 0) for u in self._uplinks)
        return basis + bonus

    def _aktive_partner(self) -> int:
        """Zählt aktive Knoten in registry.json (exkl. eigener URL)."""
        try:
            reg = self._lade()
            return sum(
                1 for n in reg.get("nodes", [])
                if n.get("active") and n.get("signaling", "").rstrip("/") != self.eigene_url
            )
        except Exception:
            return 0

    # ── Uplink-Erkennung ──────────────────────────────────────────────────────

    def _uplink_scan(self) -> list:
        """Erkennt verfügbare Außenkanäle. Läuft alle 60s im Hintergrund."""
        gefunden = []

        if self._starlink_da():
            gefunden.append("starlink")

        if self._cfg.get("meshtastic_aktiv"):
            gefunden.append("lora")

        if self._cfg.get("packet_radio_aktiv"):
            # Prüfen ob Dire Wolf KISS-TCP erreichbar ist
            if self._port_offen("localhost", 8001):
                gefunden.append("packet_radio")

        return gefunden

    def _starlink_da(self) -> bool:
        """Starlink-Gateway ist 192.168.100.1 — prüft Routing-Tabelle."""
        try:
            if os.name == "nt":
                out = subprocess.check_output(
                    ["route", "print", "0.0.0.0"],
                    stderr=subprocess.DEVNULL, timeout=3,
                    creationflags=0x08000000,
                ).decode(errors="ignore")
            else:
                out = subprocess.check_output(
                    ["ip", "route", "show", "default"],
                    stderr=subprocess.DEVNULL, timeout=3,
                ).decode(errors="ignore")
            return "192.168.100.1" in out
        except Exception:
            return False

    def _port_offen(self, host: str, port: int) -> bool:
        try:
            s = socket.socket()
            s.settimeout(1)
            s.connect((host, port))
            s.close()
            return True
        except Exception:
            return False

    def _uplink_scan_schleife(self):
        while self._laufend:
            self._uplinks = self._uplink_scan()
            self._score   = self._berechne_score()
            for _ in range(UPLINK_SCAN_S):
                if not self._laufend:
                    break
                time.sleep(1)

    # ── Sender ────────────────────────────────────────────────────────────────

    def _sender(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, TTL)

        while self._laufend:
            paket = json.dumps({
                "owlp":    "1.0",
                "url":     self.eigene_url,
                "name":    self.eigener_name,
                "score":   self._score,
                "uplinks": self._uplinks,
                "v":       2,
            }).encode()
            try:
                sock.sendto(paket, (MULTICAST_GROUP, MULTICAST_PORT))
            except Exception:
                pass

            for _ in range(ANNOUNCE_INTERVAL):
                if not self._laufend:
                    break
                time.sleep(1)
        sock.close()

    # ── Empfänger ─────────────────────────────────────────────────────────────

    def _empfaenger(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except AttributeError:
            pass   # Windows kennt SO_REUSEPORT nicht
        sock.bind(("", MULTICAST_PORT))
        mreq = struct.pack("4sL", socket.inet_aton(MULTICAST_GROUP),
                           socket.INADDR_ANY)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        sock.settimeout(2.0)

        while self._laufend:
            try:
                daten, absender = sock.recvfrom(1024)
                self._verarbeite(daten, absender[0])
            except socket.timeout:
                self._pruefe_stale()
            except Exception:
                pass
        sock.close()

    def _url_passt_zum_absender(self, url: str, absender_ip: str) -> bool:
        """Zeigt die angekündigte URL auf den Absender selbst?

        DAS ist die entscheidende Prüfung dieser Datei.

        Bis 08/2026 wurde die URL aus dem Paket ungeprüft übernommen — die
        Absenderadresse hat `recvfrom` zwar geliefert, sie wurde aber
        weggeworfen. Damit genügte **ein einziges UDP-Paket** im WLAN, um
        eine beliebige fremde Adresse in registry.json zu schreiben. Was
        daraus folgte:

          registry.json
            → loadRegistry() im Browser
            → externalSignalingServers
            → der Browser meldet sich dort an, pollt und relayt
            → und legt die Adresse als Bootstrap-Server im localStorage ab,
              wo sie auch die nächste Sitzung überlebt

        Dazu kam serverseitig `bestes_uplink_gateway()`, das die URL für
        `channel_route` anfragt — also ein Server, der auf Zuruf beliebige
        Adressen abruft.

        Ein Stick kündigt sich selbst an. Seine URL muss deshalb auf ihn
        selbst zeigen. Das ist im lokalen Multicast eine Bedingung, die ein
        ehrlicher Knoten immer erfüllt und ein fremder nie fälschen kann,
        ohne die Absenderadresse zu fälschen.
        """
        try:
            teile = urllib.parse.urlsplit(url)
        except Exception:
            return False
        if teile.scheme not in ("http", "https"):
            return False
        if not teile.hostname:
            return False
        if teile.path not in ("", "/") or teile.query or teile.fragment:
            return False   # eine Basis-URL, kein Pfad, keine Parameter
        try:
            return ipaddress.ip_address(teile.hostname) == ipaddress.ip_address(absender_ip)
        except ValueError:
            return False   # Hostnamen nicht zulassen — nur IP-Literale

    def _verarbeite(self, daten: bytes, absender_ip: str):
        try:
            msg = json.loads(daten)
        except Exception:
            return
        if msg.get("owlp") != "1.0":
            return
        url  = str(msg.get("url",  "")).strip().rstrip("/")
        name = str(msg.get("name", "Unbekannt")).strip()[:40]
        if not url or url == self.eigene_url:
            return
        if not self._url_passt_zum_absender(url, absender_ip):
            print(f"[Discovery] Ankuendigung verworfen: {url!r} passt nicht "
                  f"zum Absender {absender_ip}", flush=True)
            return

        score   = int(msg.get("score", 0))
        uplinks = msg.get("uplinks", [])

        with self._lock:
            neu = url not in self._gesehen
            self._gesehen[url] = time.monotonic()

        if neu:
            uplink_info = f" [Uplinks: {', '.join(uplinks)}]" if uplinks else ""
            print(f"[Discovery] Neuer Stick: {name} @ {url}  Score={score}{uplink_info}",
                  flush=True)
        self._registry_aktualisieren(url, name, score, uplinks, neu)

    def _pruefe_stale(self):
        jetzt = time.monotonic()
        with self._lock:
            verloren = [u for u, t in self._gesehen.items()
                        if jetzt - t > STALE_TIMEOUT]
            for u in verloren:
                del self._gesehen[u]
        for u in verloren:
            print(f"[Discovery] Stick offline: {u}", flush=True)
            self._registry_deaktivieren(u)

    # ── Registry ──────────────────────────────────────────────────────────────

    def _lade_config(self) -> dict:
        if self._config_pfad and Path(self._config_pfad).exists():
            try:
                return json.loads(Path(self._config_pfad).read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def _lade(self) -> dict:
        try:
            return json.loads(self.registry_pfad.read_text(encoding="utf-8"))
        except Exception:
            return {"protocol": "owlp-1.0", "updated": _jetzt(), "nodes": []}

    def _speichere(self, reg: dict):
        reg["updated"] = _jetzt()
        tmp = self.registry_pfad.with_suffix(".tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.registry_pfad)

    def _registry_aktualisieren(self, url: str, name: str,
                                 score: int, uplinks: list, neu: bool):
        with self._lock:
            reg = self._lade()
            for node in reg.get("nodes", []):
                if node.get("signaling", "").rstrip("/") == url:
                    node["active"]    = True
                    node["name"]      = name
                    node["score"]     = score
                    node["uplinks"]   = uplinks
                    node["last_seen"] = _jetzt()
                    self._speichere(reg)
                    return
            # Neuer Knoten — aber gedeckelt. Ohne Grenze liesse sich die
            # Datei durch Ankuendigungen mit immer neuen Adressen unbegrenzt
            # aufblaehen, und sie wird bei jeder Ankuendigung komplett
            # gelesen und geschrieben.
            knoten = reg.setdefault("nodes", [])
            if len(knoten) >= MAX_KNOTEN:
                # Zuerst einen inaktiven Discovery-Eintrag weichen lassen;
                # von Hand eingetragene Partner (source != discovery) bleiben.
                opfer = next((n for n in knoten
                              if n.get("source") == "discovery"
                              and not n.get("active")), None)
                if opfer is None:
                    print(f"[Discovery] Registry voll ({MAX_KNOTEN}) — "
                          f"{url} nicht aufgenommen", flush=True)
                    return
                knoten.remove(opfer)
            knoten.append({
                "name":      name,
                "signaling": url,
                "active":    True,
                "source":    "discovery",
                "score":     score,
                "uplinks":   uplinks,
                "last_seen": _jetzt(),
            })
            self._speichere(reg)

    def _registry_deaktivieren(self, url: str):
        with self._lock:
            reg = self._lade()
            for node in reg.get("nodes", []):
                if (node.get("signaling", "").rstrip("/") == url
                        and node.get("source") == "discovery"):
                    node["active"]    = False
                    node["last_seen"] = _jetzt()
            self._speichere(reg)

    # ── Uplink-Gateway-Abfrage (für Router-Integration) ───────────────────────

    def bestes_uplink_gateway(self, uplink_typ: str = None) -> str | None:
        """
        Gibt die URL des besten Outbound-Gateways zurück.

        uplink_typ: z.B. "starlink", "lora" — None = irgendein Uplink.
        Eigener Stick zählt auch wenn er den Uplink hat.

        Wird vom Transport-Router genutzt um globale Nachrichten
        an den richtigen Knoten zu schicken.
        """
        kandidaten = []

        # Eigener Stick
        if uplink_typ is None and self._uplinks:
            kandidaten.append((self._score, self.eigene_url, self._uplinks))
        elif uplink_typ and uplink_typ in self._uplinks:
            kandidaten.append((self._score, self.eigene_url, self._uplinks))

        # Bekannte Sticks aus Registry
        try:
            reg = self._lade()
            for node in reg.get("nodes", []):
                if not node.get("active"):
                    continue
                node_uplinks = node.get("uplinks", [])
                if uplink_typ is None and node_uplinks:
                    kandidaten.append((node.get("score", 0),
                                       node["signaling"], node_uplinks))
                elif uplink_typ and uplink_typ in node_uplinks:
                    kandidaten.append((node.get("score", 0),
                                       node["signaling"], node_uplinks))
        except Exception:
            pass

        if not kandidaten:
            return None
        # Höchster Score gewinnt
        kandidaten.sort(key=lambda x: x[0], reverse=True)
        return kandidaten[0][1]

    # ── Start ─────────────────────────────────────────────────────────────────

    def starten(self):
        # Initialer Uplink-Scan vor dem ersten Announce
        self._uplinks = self._uplink_scan()
        self._score   = self._berechne_score()

        threading.Thread(target=self._uplink_scan_schleife, daemon=True,
                         name="owlp-disc-uplink").start()
        threading.Thread(target=self._sender,     daemon=True,
                         name="owlp-disc-tx").start()
        threading.Thread(target=self._empfaenger, daemon=True,
                         name="owlp-disc-rx").start()

        uplink_info = f"  Uplinks: {self._uplinks}" if self._uplinks else "  (kein Außenkanal)"
        print(f"[Discovery] Gestartet — {self.eigene_url}  Score={self._score}{uplink_info}",
              flush=True)
        try:
            while self._laufend:
                time.sleep(1)
        except KeyboardInterrupt:
            self._laufend = False


def main():
    ap = argparse.ArgumentParser(
        description="OWLP Stick-Discovery via UDP-Multicast")
    ap.add_argument("--url",       required=True,
                    help="Eigene Signaling-URL (z.B. http://192.168.44.28:8088)")
    ap.add_argument("--name",      default="Genesis-Stick")
    ap.add_argument("--registry",  required=True,
                    help="Pfad zur registry.json")
    ap.add_argument("--max-peers", type=int, default=16,
                    help="MAX_PEERS dieses Sticks (8/16/32)")
    ap.add_argument("--config",    default=None,
                    help="Pfad zur ilija.json (für Uplink-Konfiguration)")
    args = ap.parse_args()

    DiscoveryDienst(
        eigene_url    = args.url,
        eigener_name  = args.name,
        registry_pfad = Path(args.registry),
        max_peers     = args.max_peers,
        config_pfad   = Path(args.config) if args.config else None,
    ).starten()


if __name__ == "__main__":
    main()
