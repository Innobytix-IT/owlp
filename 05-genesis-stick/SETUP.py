#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
# https://github.com/InnoBytix-IT/OWLP
"""
Ilija SETUP — Ersteinrichtung des Genesis-Datenträgers.

Verhält sich je nach Situation unterschiedlich:

FALL 1 — Alles bereits auf dem Stick (normaler Fall bei vorbereiteten Sticks):
  → Zeigt nur das Passwort-Formular
  → Kein Internet nötig
  → In 30 Sekunden fertig

FALL 2 — Daten fehlen, Internet vorhanden:
  → Zeigt Auswahl für Modell + Wikipedia
  → Lädt herunter und speichert auf dem Stick

FALL 3 — Daten fehlen, kein Internet:
  → Zeigt klare Fehlermeldung was fehlt
  → Erklärt was zu tun ist
"""

import os
import re
import sys
import json
import hashlib
import platform
import shutil
import tarfile
import tempfile
import threading
import subprocess
import zipfile
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

# ── Pfade ──────────────────────────────────────────────────────────────────
STICK_ROOT = Path(__file__).parent.parent
CONFIG_DIR  = STICK_ROOT / "config"
MODELLE_DIR = STICK_ROOT / "modelle"
WISSEN_DIR  = STICK_ROOT / "wissen"
TOOLS_DIR   = STICK_ROOT / "tools"
CONFIG_FILE = CONFIG_DIR / "ilija.json"
HASH_FILE   = CONFIG_DIR / "admin.hash"

# ── Hardware-Erkennung ─────────────────────────────────────────────────────

def _ram_gb():
    """Verfuegbarer Arbeitsspeicher in GB (grob).

    Nur mit Standardbibliothek, auf allen drei Plattformen
    ------------------------------------------------------
    Bis 05.08.2026 gab es genau zwei Wege: psutil (nicht in der
    Standardbibliothek) und /proc/meminfo (nur Linux). Auf einem frischen
    Windows- oder macOS-Rechner blieb also der Rueckfallwert 4.0 — und der
    entscheidet mit, welche Modelle ueberhaupt angeboten werden.

    Wirkung: Ein Rechner mit 32 GB und starker GPU wurde als "standard"
    eingestuft und bekam nur die kleinen Modelle zur Auswahl. Der Stick soll
    aber ausdruecklich ohne pip laufen — dann ist psutil eben NICHT da, und
    genau der Normalfall war der kaputte.
    """
    try:
        import psutil
        return psutil.virtual_memory().total / (1024 ** 3)
    except ImportError:
        pass

    system = platform.system()

    if system == "Windows":
        # GlobalMemoryStatusEx aus kernel32 — ctypes ist Standardbibliothek.
        try:
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength",                ctypes.c_ulong),
                    ("dwMemoryLoad",            ctypes.c_ulong),
                    ("ullTotalPhys",            ctypes.c_ulonglong),
                    ("ullAvailPhys",            ctypes.c_ulonglong),
                    ("ullTotalPageFile",        ctypes.c_ulonglong),
                    ("ullAvailPageFile",        ctypes.c_ulonglong),
                    ("ullTotalVirtual",         ctypes.c_ulonglong),
                    ("ullAvailVirtual",         ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullTotalPhys / (1024 ** 3)
        except Exception:
            pass

    elif system == "Darwin":
        # sysctl hw.memsize liefert Bytes.
        try:
            r = subprocess.run(["sysctl", "-n", "hw.memsize"],
                               capture_output=True, timeout=3)
            if r.returncode == 0:
                return int(r.stdout.strip()) / (1024 ** 3)
        except Exception:
            pass

    else:
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) / (1024 ** 2)
        except Exception:
            pass

    # Wirklich nichts ermittelbar: bewusst niedrig raten. Ein zu grosses
    # Modell auf zu kleiner Maschine ist schlimmer als umgekehrt — es laedt
    # minutenlang und scheitert dann am Speicher.
    return 4.0


def _hat_nvidia_gpu():
    """True wenn nvidia-smi antwortet (CUDA-faehige GPU vorhanden)."""
    try:
        import subprocess
        r = subprocess.run(["nvidia-smi", "--query-gpu=name",
                            "--format=csv,noheader"],
                           capture_output=True, timeout=3)
        return r.returncode == 0 and bool(r.stdout.strip())
    except Exception:
        return False


def _leistungsklasse():
    """Gibt 'micro' / 'standard' / 'leistung' / 'desktop' / 'maximal' zurueck."""
    ram = _ram_gb()
    gpu = _hat_nvidia_gpu()
    is_apple_silicon = (platform.system() == "Darwin"
                        and platform.machine().lower() in ("arm64", "aarch64"))
    if ram >= 32 and (gpu or is_apple_silicon):
        return "maximal"
    if ram >= 16 and (gpu or is_apple_silicon):
        return "desktop"
    if ram >= 8:
        return "leistung"
    if ram >= 4:
        return "standard"
    return "micro"


# ── Bekannte Modelle nach Leistungsklasse ──────────────────────────────────

# Alle Modelle die SETUP.py kennt -- sichtbar je nach erkannter Hardware.
MODELLE_ALLE = {
    "Llama 3.2 3B  (schnell, ~2 GB)": {
        "datei": "llama-3.2-3b-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "groesse": 2.0,
        "klassen": {"micro", "standard", "leistung", "desktop", "maximal"},
    },
    "Phi-4 Mini  (besser, ~2.3 GB)": {
        "datei": "phi-4-mini-Q4_K_M.gguf",
        # bartowski/phi-4-mini-instruct-GGUF liefert seit mind. 07/2026 auf
        # jeden Zugriff (auch anonym) HTTP 401 "Invalid username or
        # password" -- Repo wurde offenbar gated/entfernt. unsloth's Mirror
        # ist aktiv (54k+ Downloads, nicht gated) und liefert dieselbe
        # Quantisierung; per curl gegengeprueft (200 OK, 2.32 GB).
        "url": "https://huggingface.co/unsloth/Phi-4-mini-instruct-GGUF/resolve/main/Phi-4-mini-instruct-Q4_K_M.gguf",
        "groesse": 2.3,
        "klassen": {"micro", "standard", "leistung", "desktop", "maximal"},
    },
    "Llama 3.1 8B  (gut, ~5 GB)": {
        "datei": "llama-3.1-8b-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Meta-Llama-3.1-8B-Instruct-GGUF/resolve/main/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "groesse": 4.9,
        "klassen": {"leistung", "desktop", "maximal"},
    },
    "Mistral 7B  (stark, ~5 GB)": {
        "datei": "mistral-7b-Q4_K_M.gguf",
        "url": "https://huggingface.co/TheBloke/Mistral-7B-Instruct-v0.2-GGUF/resolve/main/mistral-7b-instruct-v0.2.Q4_K_M.gguf",
        "groesse": 4.4,
        "klassen": {"leistung", "desktop", "maximal"},
    },
    "Llama 3.3 70B  (sehr stark, ~40 GB)": {
        "datei": "llama-3.3-70b-Q4_K_M.gguf",
        "url": "https://huggingface.co/bartowski/Llama-3.3-70B-Instruct-GGUF/resolve/main/Llama-3.3-70B-Instruct-Q4_K_M.gguf",
        "groesse": 39.6,
        "klassen": {"maximal"},
    },
}


def _modelle_fuer_klasse(klasse):
    """Gibt nur die Modelle zurueck die fuer diese Leistungsklasse geeignet sind."""
    return {name: {k: v for k, v in info.items() if k != "klassen"}
            for name, info in MODELLE_ALLE.items()
            if klasse in info["klassen"]}


# Abwaertskompatibel: MODELLE zeigt immer die fuer dieses Geraet passenden Modelle.
MODELLE = _modelle_fuer_klasse(_leistungsklasse())

_EMPFEHLUNG = {
    "micro":    "Llama 3.2 3B  (schnell, ~2 GB)",
    "standard": "Phi-4 Mini  (besser, ~2.3 GB)",
    "leistung": "Llama 3.1 8B  (gut, ~5 GB)",
    "desktop":  "Mistral 7B  (stark, ~5 GB)",
    "maximal":  "Llama 3.3 70B  (sehr stark, ~40 GB)",
}

_KLASSEN_TEXT = {
    "micro":    "Micro  (≤4 GB RAM — Raspberry Pi)",
    "standard": "Standard  (4–8 GB RAM)",
    "leistung": "Leistung  (8–16 GB RAM)",
    "desktop":  "Desktop  (16–32 GB RAM + GPU)",
    "maximal":  "Maximal  (32+ GB RAM + starke GPU)",
}


def _empfohlenes_modell():
    klasse = _leistungsklasse()
    empfehlung = _EMPFEHLUNG.get(klasse, "")
    return empfehlung if empfehlung in MODELLE else next(iter(MODELLE))

# Reihenfolge ist Absicht: Das vollstaendige Archiv steht oben, weil es die
# einzige notfalltaugliche Wahl ist.
#
# Das Mini-Archiv enthaelt von jedem Artikel NUR die Einleitung. Gemessen am
# 10.08.2026:
#     Artikel "Erste Hilfe"    mini:   598 Zeichen   nopic: 25827 Zeichen
#     Artikel "Blutstillung"   mini:   559 Zeichen   nopic:  4812 Zeichen
#
# Der zweite Wert ist der gefaehrliche: "Blutstillung" EXISTIERT im Mini —
# als Begriffserklaerung ohne das Verfahren. Die Notfall-Zuordnung wuerde
# erfolgreich zugreifen und einen Stummel mit dem Kennzeichen
# "lokal + Wikipedia" ausliefern. Belegtheit ohne Beleg ist schlechter als
# ein ehrliches "kein Treffer". Siehe CLAUDE.md Nr. 17.
ARCHIVE = {
    "Wikipedia Vollständig DE  (~14 GB, alle Artikel, ohne Bilder)": {
        "datei": "wikipedia_de_all_nopic_2026-01.zim",
        "url": "https://download.kiwix.org/zim/wikipedia/wikipedia_de_all_nopic_2026-01.zim",
        "groesse": 14.0,
    },
    "Wikipedia Vollständig DE MIT BILDERN  (~52 GB — nicht für 64-GB-Sticks)": {
        "datei": "wikipedia_de_all_maxi_2026-01.zim",
        "url": "https://download.kiwix.org/zim/wikipedia/wikipedia_de_all_maxi_2026-01.zim",
        "groesse": 52.4,
    },
}

# ACHTUNG: Das Mini-Archiv (wikipedia_de_all_mini, ~3.9 GB) stand hier
# einmal und wurde am 10.08.2026 bewusst ENTFERNT. Bitte nicht wieder
# aufnehmen.
#
# Es enthaelt von jedem Artikel nur die Einleitung. Gemessen:
#     Artikel "Erste Hilfe"    mini:  598 Zeichen   nopic: 25827 Zeichen
#     Artikel "Blutstillung"   mini:  559 Zeichen   nopic:  4812 Zeichen
#
# Der zweite Wert ist der gefaehrliche: "Blutstillung" EXISTIERT im Mini —
# als Begriffserklaerung ohne das Verfahren. Die Notfall-Zuordnung haette
# erfolgreich zugegriffen und einen Stummel mit dem Kennzeichen
# "lokal + Wikipedia" ausgeliefert. Belegtheit ohne Beleg ist schlechter
# als ein ehrliches "kein Treffer", weil der Nutzer der Antwort dann mehr
# glaubt, nicht weniger.
#
# Wer wenig Platz hat, nimmt NUR das Medizin-Archiv (152 MB, ebenfalls
# nopic, also vollstaendige Artikel). Fuer den Krisenfall ist das mehr
# wert als eine allgemeine Wikipedia aus Einleitungen.
# Begruendung: CLAUDE.md Nr. 17.

# Auswahlwert fuer "kein allgemeines Archiv". Kein Dateiname, damit er
# nicht versehentlich als solcher durchgereicht wird.
KEIN_ARCHIV = "__kein_allgemeines_archiv__"

def archiv_datum(name):
    """Liest den Datumsstempel aus einem ZIM-Dateinamen: '2026-01' o. None.

    Nur fuer den Hinweis "es gibt eine neuere Fassung" gedacht — NICHT fuer
    Sicherheitsentscheidungen. Der Unterschied ist wichtig: Ob ein Archiv
    notfalltauglich ist, wird an Groesse und Artikeltiefe GEMESSEN, nie am
    Namen (CLAUDE.md Nr. 11). Ein falsch benanntes Datum fuehrt hoechstens
    zu einem ueberfluessigen Angebot, ein falsch benannter Umfang zu einer
    Antwort, die nicht traegt.
    """
    m = re.search(r"_(\d{4}-\d{2})\.zim$", str(name))
    return m.group(1) if m else None


def archiv_familie(name):
    """'nopic', 'maxi', 'mini' oder None — welche Fassung ist das?"""
    for f in ("nopic", "maxi", "mini"):
        if f"_all_{f}_" in str(name):
            return f
    return None


def aktuelle_archiv_url(vorgabe_url, vorgabe_datei, timeout=15):
    """Sucht die NEUESTE Fassung eines Archivs auf dem Spiegel.

    Gibt (url, dateiname) zurueck — bei jedem Zweifel die Vorgabe.

    Warum das noetig ist: Die URLs stehen mit Datum im Katalog
    (…_2026-01.zim). Kiwix raeumt alte Fassungen ab, sobald neue
    erscheinen. Ein fest eingetragenes Datum funktioniert also ein paar
    Monate und liefert danach still einen 404 — ausgerechnet beim
    Einrichten, wo jemand sonst Code und kein Wissen bekommt.

    Seit 12.08.2026 wird deshalb zur Laufzeit nachgesehen, welche Fassung
    tatsaechlich dort liegt. Faellt der Spiegel aus oder ist kein Internet
    da, bleibt es bei der Vorgabe: Der Download scheitert dann mit einer
    Meldung statt an einer erratenen Adresse.
    """
    import urllib.request

    basis = vorgabe_url.rsplit("/", 1)[0] + "/"
    # Stamm ohne Datum: "wikipedia_de_all_nopic_2026-01.zim" -> "…nopic"
    m = re.match(r"^(.*)_(\d{4}-\d{2})\.zim$", vorgabe_datei)
    if not m:
        return vorgabe_url, vorgabe_datei
    stamm, alt = m.group(1), m.group(2)

    try:
        html = urllib.request.urlopen(basis, timeout=timeout).read().decode(
            "utf-8", "replace")
    except Exception:
        return vorgabe_url, vorgabe_datei     # offline — Vorgabe behalten

    daten = re.findall(re.escape(stamm) + r"_(\d{4}-\d{2})\.zim", html)
    if not daten:
        return vorgabe_url, vorgabe_datei     # Familie nicht gefunden
    neu = max(daten)
    if neu == alt:
        return vorgabe_url, vorgabe_datei
    datei = f"{stamm}_{neu}.zim"
    return basis + datei, datei


# Ab dieser Groesse gilt ein allgemeines Archiv als vollstaendig.
# nopic liegt bei ~13.6 GiB, maxi bei ~48.8 GiB, die gekuerzte mini-Fassung
# bei ~3.6 GiB — dazwischen ist viel Luft, die Schwelle muss nicht genau
# sitzen. Sie ist die BILLIGE Vorpruefung: kiwix laeuft beim SETUP noch
# nicht. Die genaue Messung (Artikeltiefe) macht start.py nach dem Start.
ARCHIV_MIN_GB = 8.0

# Separates Medizin-Archiv -- laeuft auf eigenem Port (8082) neben der
# allgemeinen Wikipedia (8081). Ilija erkennt Medizinfragen per Keyword-
# Klassifikator und fragt dann bevorzugt dieses Archiv ab.
ARCHIVE_MEDIZIN = {
    "datei": "wikipedia_de_medicine_nopic_2026-07.zim",
    "url": "https://lb.download.kiwix.org/zim/wikipedia/wikipedia_de_medicine_nopic_2026-07.zim",
    "groesse": 0.152,
}

# ── Benoetigte Programme (llama.cpp fuer KI, kiwix-tools fuer Wikipedia) ────
# Fuer jede Zielplattform ein passendes offizielles Release-Archiv.
# Ordner-/Dateinamen muessen exakt zu LLAMA_BIN/KIWIX_BIN in start.py und
# admin_server.py passen.
_LLAMA_BUILD    = "b10103"
_KIWIX_VERSION  = "3.8.2"   # Linux + macOS
_KIWIX_WIN_VER  = "3.8.1"   # Windows: 3.8.2 noch nicht veroeffentlicht

TOOLS = {
    "win": {
        "llama": {
            "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{_LLAMA_BUILD}/llama-{_LLAMA_BUILD}-bin-win-cpu-x64.zip",
            "ordner": "llama-win", "datei": "llama-server.exe",
            "groesse": 0.020, "format": "zip",
        },
        "kiwix": {
            "url": f"https://download.kiwix.org/release/kiwix-tools/kiwix-tools_win-x86_64-{_KIWIX_WIN_VER}.zip",
            "ordner": "kiwix-win", "datei": "kiwix-serve.exe",
            "groesse": 0.018, "format": "zip",
        },
    },
    "macos_arm": {
        "llama": {
            "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{_LLAMA_BUILD}/llama-{_LLAMA_BUILD}-bin-macos-arm64.tar.gz",
            "ordner": "llama-macos-arm64", "datei": "llama-server",
            "groesse": 0.018, "format": "tar.gz",
        },
        "kiwix": {
            "url": f"https://download.kiwix.org/release/kiwix-tools/kiwix-tools_macos-arm64-{_KIWIX_VERSION}.tar.gz",
            "ordner": "kiwix-macos-arm64", "datei": "kiwix-serve",
            "groesse": 0.015, "format": "tar.gz",
        },
    },
    "macos_x64": {
        "llama": {
            "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{_LLAMA_BUILD}/llama-{_LLAMA_BUILD}-bin-macos-x64.tar.gz",
            "ordner": "llama-macos-x64", "datei": "llama-server",
            "groesse": 0.018, "format": "tar.gz",
        },
        "kiwix": {
            "url": f"https://download.kiwix.org/release/kiwix-tools/kiwix-tools_macos-x86_64-{_KIWIX_VERSION}.tar.gz",
            "ordner": "kiwix-macos-x64", "datei": "kiwix-serve",
            "groesse": 0.015, "format": "tar.gz",
        },
    },
    "linux_x64": {
        "llama": {
            "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{_LLAMA_BUILD}/llama-{_LLAMA_BUILD}-bin-ubuntu-x64.tar.gz",
            "ordner": "llama-linux-x64", "datei": "llama-server",
            "groesse": 0.016, "format": "tar.gz",
        },
        "kiwix": {
            "url": f"https://download.kiwix.org/release/kiwix-tools/kiwix-tools_linux-x86_64-{_KIWIX_VERSION}.tar.gz",
            # Eigener Ordner pro Architektur (nicht "kiwix-linux" fuer beide!)
            # -- sonst wuerde der x64-Build den ARM64-Build ueberschreiben
            # oder umgekehrt, je nachdem welcher zuletzt entpackt wird, und
            # auf der jeweils anderen Architektur mit "exec format error"
            # scheitern. Muss zu KIWIX_BIN in start.py passen.
            "ordner": "kiwix-linux-x64", "datei": "kiwix-serve",
            "groesse": 0.021, "format": "tar.gz",
        },
    },
    "linux_arm": {
        "llama": {
            "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{_LLAMA_BUILD}/llama-{_LLAMA_BUILD}-bin-ubuntu-arm64.tar.gz",
            "ordner": "llama-linux-arm64", "datei": "llama-server",
            "groesse": 0.013, "format": "tar.gz",
        },
        "kiwix": {
            "url": f"https://download.kiwix.org/release/kiwix-tools/kiwix-tools_linux-aarch64-{_KIWIX_VERSION}.tar.gz",
            "ordner": "kiwix-linux-arm64", "datei": "kiwix-serve",
            "groesse": 0.020, "format": "tar.gz",
        },
    },
}

TOOL_NAMEN = {"llama": "llama.cpp (KI-Engine)", "kiwix": "kiwix-tools (Wikipedia-Server)"}


def _tool_plattform():
    system  = platform.system()
    machine = platform.machine().lower()
    if system == "Windows":
        return "win"
    if system == "Darwin":
        return "macos_arm" if machine in ("arm64", "aarch64") else "macos_x64"
    if machine in ("aarch64", "arm64"):
        return "linux_arm"
    return "linux_x64"


def fehlende_tools():
    """Welche der benoetigten Programme fehlen noch fuer diese Plattform?"""
    plat = TOOLS[_tool_plattform()]
    return {key: info for key, info in plat.items()
            if not (TOOLS_DIR / info["ordner"] / info["datei"]).exists()}


WLAN_STANDARD = "OWLP-Netz"
HOTSPOT_IP    = "192.168.44.1"   # feste Gateway-IP im Hotspot-Modus (Linux/nmcli)

# Windows waehlt die Adresse NICHT selbst aus: Der "Mobile Hotspot" laeuft
# ueber die Internetverbindungsfreigabe, und die vergibt fest 192.168.137.1
# an den Rechner. Das laesst sich nicht umstellen.
#
# Bis 05.08.2026 schrieb SETUP.py stur HOTSPOT_IP in die Konfiguration, und
# start.py nahm sie fuer Statuszeile und QR-Code. Auf einem Windows-Laptop
# stand dort damit 192.168.44.1 — eine Adresse, die es im Hotspot-Netz nicht
# gibt. Wer sich mit dem Handy verbunden hatte, bekam einen QR-Code, der ins
# Leere fuehrt.
#
# Live nachgewiesen: Laptop-Hotspot "Eulennetzwerk", das verbundene Handy
# bekam 192.168.137.247, der Rechner selbst lag auf 192.168.137.1.
ICS_PRAEFIX = "192.168.137."


def hotspot_adresse():
    """Adresse, unter der dieser Rechner im eigenen Hotspot erreichbar ist.

    Windows: die tatsaechliche Adresse der Freigabe-Schnittstelle.
    Sonst:   die feste Gateway-IP, die nmcli vergibt.
    """
    if platform.system() != "Windows":
        return HOTSPOT_IP
    import socket
    try:
        for eintrag in socket.getaddrinfo(socket.gethostname(), None,
                                          socket.AF_INET):
            ip = eintrag[4][0]
            if ip.startswith(ICS_PRAEFIX):
                return ip
    except Exception:
        pass
    # Hotspot laeuft (noch) nicht — dann ist 192.168.137.1 die Adresse, die
    # Windows vergeben WIRD. Besser als eine Linux-Adresse einzutragen.
    return ICS_PRAEFIX + "1"


# ── Hilfsfunktionen ────────────────────────────────────────────────────────

def internet_verfuegbar():
    try:
        import urllib.request
        urllib.request.urlopen("https://example.com", timeout=3)
        return True
    except Exception:
        return False


def _get_local_ip():
    """Lokale LAN-IP (nicht 127.0.0.1). Funktioniert auch offline.

    Warum hier dieselbe Sorgfalt noetig ist wie in start.py
    ------------------------------------------------------
    Der Rueckgabewert landet als `server_ip` in config/ilija.json — und
    start.py liest genau diesen Wert als Rueckfall, wenn es selbst keine
    Adresse ermitteln kann. Die schwaechere Ermittlung speist also die
    staerkere.

    Bis 05.08.2026 stand hier nur der Routing-Trick mit einem `return
    "127.0.0.1"` als Rueckfall. Ohne Standardroute — also im Hotspot-Betrieb
    ohne Internet, dem Normalfall dieses Projekts — wurde damit `127.0.0.1`
    in die Konfiguration geschrieben. Statuszeile und QR-Code nennen dann eine
    Adresse, unter der kein anderes Geraet den Stick erreicht.
    """
    import socket

    # 1. Routing-Tabelle fragen. Es wird kein Paket gesendet; der Kernel
    #    waehlt nur die Quelladresse fuer dieses Ziel.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass

    # 2. Alle Adressen des eigenen Hostnamens durchsehen. Findet die
    #    Hotspot-Adresse auch ohne Standardroute.
    try:
        for eintrag in socket.getaddrinfo(socket.gethostname(), None,
                                          socket.AF_INET):
            ip = eintrag[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass

    # 3. Nichts zu ermitteln. Bewusst None statt einer geratenen Adresse:
    #    Der Aufrufer schreibt dann gar kein `server_ip` in die Konfiguration,
    #    und start.py ermittelt sie beim Start selbst (lokale_ip(), drei
    #    Stufen). Das ist ohnehin der bessere Zeitpunkt — beim Einrichten
    #    haengt der Rechner oft in einem anderen Netz als beim Betrieb.
    #
    #    Eine falsche Adresse in der Konfiguration waere schlimmer als keine:
    #    Sie wird von start.py als Rueckfall geglaubt und landet in
    #    Statuszeile und QR-Code.
    return None


def gefundene_modelle():
    """Gibt Liste aller .gguf-Dateien auf dem Stick zurück."""
    if not MODELLE_DIR.exists():
        return []
    return list(MODELLE_DIR.glob("*.gguf"))


def gefundene_archive():
    """Gibt Liste aller .zim-Dateien auf dem Stick zurück."""
    if not WISSEN_DIR.exists():
        return []
    return list(WISSEN_DIR.glob("*.zim"))


# Ohne bcrypt wurde frueher ein *einrundiges* SHA-256 abgelegt. Gegen einen
# geleakten admin.hash ist das mit heutiger Hardware nahezu wirkungslos —
# Milliarden Versuche pro Sekunde. PBKDF2 mit 200.000 Runden macht daraus
# eine Handvoll pro Sekunde. Muss mit admin_server.py uebereinstimmen.
PBKDF2_RUNDEN = 200_000


def _nur_fuer_mich(pfad):
    """Dateirechte auf 0600 setzen (nur der Besitzer darf lesen).

    Betrifft zwei Dateien mit Geheimnissen:

      config/admin.hash  — der Passwort-Hash
      config/ilija.json  — enthaelt `wlan_passwort` IM KLARTEXT

    Beide wurden bis 05.08.2026 mit den Standardrechten angelegt, auf Linux
    also 0644: jeder Benutzer des Rechners konnte sie lesen. Beim WLAN-
    Passwort ist das unmittelbar ausnutzbar, beim Hash erspart es einem
    Angreifer das Erraten des Salts.

    Auf Windows ist os.chmod weitgehend wirkungslos (es setzt nur das
    Schreibschutz-Bit, ACLs bleiben unberuehrt). Das ist hier hinnehmbar:
    Der Schutz gilt dort, wo mehrere Benutzer ueblich sind — auf dem Pi und
    auf Linux-Rechnern. Ein Fehlschlag darf die Einrichtung nicht abbrechen.
    """
    try:
        os.chmod(pfad, 0o600)
    except Exception:
        pass


def passwort_hashen(passwort):
    """Neues Passwort ablegen — IMMER als PBKDF2.

    Warum nicht bcrypt, auch wenn es installiert ist
    ------------------------------------------------
    Bis 05.08.2026 bevorzugte diese Funktion bcrypt. Das klang nach der
    besseren Wahl, sperrte aber Sticks aus:

      1. Stick wird an einem Rechner MIT bcrypt eingerichtet
         → admin.hash bekommt typ "bcrypt"
      2. Derselbe Stick wird an einem Rechner OHNE bcrypt gestartet
         → passwort_pruefen() findet kein bcrypt und gibt False zurueck
         → das RICHTIGE Passwort wird abgelehnt, ununterscheidbar von einem
           falschen

    Genau das Wandern von Geraet zu Geraet ist der Zweck dieses Sticks, und
    bcrypt ist nicht in der Standardbibliothek. Ein Verfahren, das nur auf dem
    Einrichtungsrechner funktioniert, ist fuer diesen Zweck untauglich —
    unabhaengig davon, wie gut es kryptografisch ist.

    PBKDF2-HMAC-SHA256 mit 200.000 Runden ist Standardbibliothek, laeuft
    ueberall, und ist fuer ein Admin-Passwort hinter einem Loopback-Server
    ausreichend. Vorhandene bcrypt-Hashes werden weiterhin GELESEN
    (passwort_pruefen), nur keine neuen mehr geschrieben.
    """
    import secrets
    salt = secrets.token_hex(16)
    abgeleitet = hashlib.pbkdf2_hmac(
        "sha256", passwort.encode(), salt.encode(), PBKDF2_RUNDEN).hex()
    return {"typ": "pbkdf2", "runden": PBKDF2_RUNDEN,
            "hash": salt + ":" + abgeleitet}


def passwort_pruefen(eingabe):
    import secrets as _secrets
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
            # NICHT stumm scheitern. Sonst sieht ein abgelehntes richtiges
            # Passwort genauso aus wie ein falsches, und der Mensch davor
            # sucht den Fehler bei sich.
            print("\n[SETUP] Dieser Stick wurde mit bcrypt eingerichtet, aber "
                  "auf diesem Rechner ist bcrypt nicht installiert.\n"
                  "        Das Passwort kann deshalb nicht geprueft werden — "
                  "es ist NICHT falsch.\n"
                  "        Zwei Wege: 'pip install bcrypt', oder das Passwort "
                  "mit\n"
                  "        PASSWORT_ZURUECKSETZEN.sh neu setzen (legt es dann "
                  "portabel als PBKDF2 ab).\n", file=sys.stderr)
            return False

    try:
        salt, gespeichert = data["hash"].split(":", 1)
    except ValueError:
        # Beschaedigte oder fremde admin.hash — als "passt nicht" behandeln,
        # aber nicht mit einer Ausnahme aus der GUI fliegen.
        print("[SETUP] admin.hash ist unlesbar (kein ':' im Hash). "
              "Bitte mit PASSWORT_ZURUECKSETZEN.sh neu setzen.", file=sys.stderr)
        return False
    if typ == "pbkdf2":
        runden = int(data.get("runden", PBKDF2_RUNDEN))
        errechnet = hashlib.pbkdf2_hmac(
            "sha256", eingabe.encode(), salt.encode(), runden).hex()
    else:
        # Altbestand: einrundiges SHA-256. Bleibt lesbar, damit vorhandene
        # Sticks nach einem Update nicht aussperren.
        errechnet = hashlib.sha256((salt + eingabe).encode()).hexdigest()

    # Zeitkonstant vergleichen (siehe admin_server.py).
    return _secrets.compare_digest(errechnet, gespeichert)


# ── GUI ────────────────────────────────────────────────────────────────────

class SetupGUI:
    def __init__(self, reset_password_only=False):
        self.reset_only = reset_password_only
        self.download_laeuft = False
        # Grund des letzten Hotspot-Fehlschlags — wird in der Statuszeile
        # genannt, statt einen Haken zu melden. Hier initialisiert, damit
        # kein Pfad auf ein nicht gesetztes Attribut trifft.
        self._letzter_hotspot_fehler = ""

        # Situation analysieren
        self.modelle_gefunden = gefundene_modelle()
        self.archive_gefunden = gefundene_archive()
        self.tools_fehlend = fehlende_tools()
        self.alles_da = bool(self.modelle_gefunden and self.archive_gefunden
                             and not self.tools_fehlend)
        self.internet = None  # wird nur geprüft wenn nötig

        self.root = tk.Tk()
        self.root.title("Ilija — Einrichtung")
        self.root.geometry("580x620")
        self.root.resizable(False, False)
        self.root.configure(bg="#17150f")

        self._style()
        self._baue_gui()
        self.root.mainloop()

    def _style(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background="#17150f", foreground="#ece4d3",
                    fieldbackground="#201d16", font=("Segoe UI", 10))
        s.configure("Accent.TButton", background="#c68a42",
                    foreground="#17150f", font=("Segoe UI", 11, "bold"))
        s.map("Accent.TButton", background=[("active", "#c68a42")])
        s.configure("TProgressbar", background="#c68a42")

    def _baue_gui(self):
        # Scrollbarer Aussenrahmen: das Fenster ist bewusst klein und fest
        # (resizable(False, False), fuer alte/kleine Bildschirme), aber der
        # Inhalt kann je nach Fall (z.B. Modell- UND Archiv-Auswahl UND
        # Passwortfelder gleichzeitig) hoeher werden als das Fenster.
        # Ohne diesen Scrollbereich fielen Passwortfeld und Absende-Button
        # unerreichbar aus dem sichtbaren Bereich heraus (genau das war
        # der Bug: alles hing bisher direkt an self.root).
        outer = tk.Canvas(self.root, bg="#17150f", bd=0,
                          highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.root, orient="vertical",
                                 command=outer.yview)
        outer.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        outer.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(outer, bg="#17150f")
        inner_id = outer.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                  lambda e: outer.configure(scrollregion=outer.bbox("all")))
        outer.bind("<Configure>",
                  lambda e: outer.itemconfig(inner_id, width=e.width))
        outer.bind_all("<MouseWheel>",
                       lambda e: outer.yview_scroll(int(-1 * (e.delta / 120)), "units"))

        # Alle folgenden Widgets (auch status_label/progress/Button in den
        # einzelnen Fall-Methoden) haengen an footer_parent, NICHT an
        # self.root direkt — sonst wuerden sie mit main_frame (expand=True)
        # um Platz konkurrieren und aus dem Fenster fallen.
        self.footer_parent = inner

        # Titel
        tk.Label(inner, text="🔵 Ilija",
                 font=("Segoe UI", 22, "bold"),
                 bg="#17150f", fg="#c68a42").pack(pady=(20, 2))
        tk.Label(inner,
                 text="Genesis-Datenträger Einrichtung",
                 font=("Segoe UI", 11),
                 bg="#17150f", fg="#ece4d3").pack()

        self.main_frame = tk.Frame(inner, bg="#201d16", bd=0)
        self.main_frame.pack(fill="both", expand=True,
                             padx=20, pady=12)

        if self.reset_only:
            self._zeige_nur_passwort("Passwort zurücksetzen")
        elif self.alles_da:
            self._zeige_bereit()
        else:
            self._zeige_fehlende_daten()

    def _zeige_bereit(self):
        """Fall 1: Alles auf dem Stick — nur Passwort nötig."""
        f = self.main_frame

        tk.Label(f, text="✅ Stick ist vollständig vorbereitet",
                 font=("Segoe UI", 12, "bold"),
                 bg="#201d16", fg="#5ba05b").pack(pady=(16, 4))

        # Was gefunden wurde anzeigen
        info = tk.Frame(f, bg="#17150f", bd=0)
        info.pack(fill="x", padx=16, pady=8)

        for m in self.modelle_gefunden:
            groesse = round(m.stat().st_size / 1024 / 1024 / 1024, 1)
            tk.Label(info, text=f"✅ Modell: {m.name}  ({groesse} GB)",
                     bg="#17150f", fg="#5ba05b",
                     font=("Segoe UI", 9)).pack(anchor="w", pady=1)

        # Gefundene Archive nicht nur ZAEHLEN, sondern beurteilen.
        #
        # Ein gekuerztes Archiv laeuft fehlerfrei, liefert Treffer und sieht
        # im Betrieb aus wie ein vollstaendiges — es liefert nur bei
        # "Blutstillung" 559 Zeichen Begriffserklaerung statt des Verfahrens.
        # Ein gruener Haken daneben waere gelogen.
        #
        # Hier wird die DATEIGROESSE geprueft, weil kiwix an dieser Stelle
        # noch nicht laeuft. Die genaue Messung (Artikeltiefe) macht start.py
        # spaeter. Zwei Ebenen: hier billig und frueh, dort exakt.
        for a in self.archive_gefunden:
            if "medicine" in a.name:
                continue          # wird unten eigens behandelt
            gb = a.stat().st_size / 1024 / 1024 / 1024
            vollstaendig = gb >= ARCHIV_MIN_GB
            tk.Label(info,
                     text=(f"{'✅' if vollstaendig else '⚠️'} Wissen: {a.name}  "
                           f"({round(gb, 1)} GB)"),
                     bg="#17150f", fg="#5ba05b" if vollstaendig else "#c68a42",
                     font=("Segoe UI", 9)).pack(anchor="w", pady=1)
            if not vollstaendig:
                tk.Label(info,
                         text=("      Zu klein für ein vollständiges Archiv — vermutlich eine\n"
                               "      gekürzte Fassung (nur Artikel-Einleitungen). Beantwortet\n"
                               "      „was ist das?\", aber nicht „was tue ich jetzt?\"."),
                         bg="#17150f", fg="#c68a42", justify="left",
                         font=("Segoe UI", 8)).pack(anchor="w", pady=1)

        # Medizin-Archiv-Status und optionaler Download
        med_vorhanden = (WISSEN_DIR / ARCHIVE_MEDIZIN["datei"]).exists()
        if med_vorhanden:
            tk.Label(info,
                     text=f"✅ Medizin-Wiki: {ARCHIVE_MEDIZIN['datei']}  "
                          f"({round((WISSEN_DIR / ARCHIVE_MEDIZIN['datei']).stat().st_size / 1024 / 1024, 0):.0f} MB)",
                     bg="#17150f", fg="#5ba05b",
                     font=("Segoe UI", 9)).pack(anchor="w", pady=1)
            tk.Label(f, text="Kein Internet nötig — alle Daten sind bereits vorhanden.",
                     bg="#201d16", fg="#9c9184",
                     font=("Segoe UI", 9)).pack(pady=(0, 8))
        else:
            # NICHT "alle Kerndaten vorhanden" melden, wenn ausgerechnet das
            # Medizin-Archiv fehlt — das ist die Quelle der Notfall-
            # Anleitungen. Erfolg melden, wo keiner ist, ist der haeufigste
            # Fehler in diesem Projekt.
            tk.Label(f, text="⚠️  Medizin-Wikipedia fehlt — sie liefert die Notfall-Anleitungen.",
                     bg="#201d16", fg="#c68a42",
                     font=("Segoe UI", 9)).pack(pady=(0, 4))

        tk.Frame(f, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)

        if not med_vorhanden:
            # Vorausgewaehlt, nicht optional gemeint: Dieses Archiv liefert
            # die Erste-Hilfe-Anleitungen, auf die Ilija im Notfall
            # zugreift. Abwaehlbar bleibt es nur, weil dieser Weg auch ohne
            # Internet begehbar sein muss — dann aber mit klarer Ansage,
            # was dadurch fehlt.
            self._sektion(f, "Medizin-Wikipedia (erforderlich, ~152 MB)")
            self.medizin_var = tk.BooleanVar(value=True)
            tk.Checkbutton(
                f,
                text="Wikipedia Medizin DE herunterladen\n"
                     "(80 000 Artikel — Quelle der Notfall-Anleitungen)",
                variable=self.medizin_var,
                bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
                activebackground="#201d16", justify="left",
            ).pack(anchor="w", padx=20, pady=4)
            tk.Label(f, text="⚠️  Ohne dieses Archiv kann Ilija Notfallfragen nur raten.\n"
                             "     Erfordert einmalig kurz Internet.",
                     bg="#201d16", fg="#c68a42", justify="left",
                     font=("Segoe UI", 9)).pack(anchor="w", padx=40)
            tk.Frame(f, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
        else:
            self.medizin_var = tk.BooleanVar(value=False)  # schon da, nichts tun

        # Netzwerk-Modus
        self._zeige_netzwerk_modus(f)

        # Audio-Brücke
        self._zeige_audio_bruecke(f)

        # Netzwerk-Bereich
        self._zeige_subnetz(f)

        # Installationsziel
        self._zeige_installationsziel(f)

        # Passwort
        self._zeige_passwort_felder(f)

        # Fortschritt (hier nur für den kurzen Speichervorgang)
        self.status_label = tk.Label(self.footer_parent, text="",
                                     bg="#17150f", fg="#ece4d3",
                                     font=("Segoe UI", 9))
        self.status_label.pack()
        self.progress = ttk.Progressbar(self.footer_parent, length=540,
                                        mode="determinate")
        self.progress.pack(pady=4)

        ttk.Button(self.footer_parent, text="Fertig — System einrichten",
                   style="Accent.TButton",
                   command=self._speichern_und_fertig
                   ).pack(pady=12, ipadx=20, ipady=8)

    def _zeige_fehlende_daten(self):
        """Fall 2/3: Daten fehlen."""
        f = self.main_frame

        # Was fehlt
        if not self.modelle_gefunden:
            tk.Label(f, text="❌ Kein KI-Modell auf dem Stick gefunden",
                     font=("Segoe UI", 11, "bold"),
                     bg="#201d16", fg="#c1442a").pack(pady=(16, 4))
        if not self.archive_gefunden:
            tk.Label(f, text="❌ Kein Wikipedia-Archiv auf dem Stick gefunden",
                     font=("Segoe UI", 11, "bold"),
                     bg="#201d16", fg="#c1442a").pack(pady=(0, 4))
        if self.tools_fehlend:
            namen = ", ".join(TOOL_NAMEN[k] for k in self.tools_fehlend)
            tk.Label(f, text=f"❌ Benötigte Programme fehlen: {namen}",
                     font=("Segoe UI", 11, "bold"),
                     bg="#201d16", fg="#c1442a").pack(pady=(0, 4))

        # Internet prüfen
        self.status_label_check = tk.Label(
            f, text="⏳ Prüfe Internetverbindung...",
            bg="#201d16", fg="#9c9184", font=("Segoe UI", 9))
        self.status_label_check.pack(pady=8)

        threading.Thread(target=self._internet_check, daemon=True).start()

    def _internet_check(self):
        """Prüft Internet und zeigt dann den passenden Dialog."""
        self.internet = internet_verfuegbar()
        self.root.after(0, self._nach_internet_check)

    def _nach_internet_check(self):
        f = self.main_frame

        if self.internet:
            # Fall 2: Kein Stick-Inhalt aber Internet da
            self.status_label_check.configure(
                text="✅ Internet verfügbar — Dateien können heruntergeladen werden.",
                fg="#5ba05b")

            if not self.modelle_gefunden:
                klasse    = _leistungsklasse()
                ram_gb    = _ram_gb()
                empfohlen = _empfohlenes_modell()
                self._sektion(f, "Modell wählen")
                tk.Label(f,
                         text=f"Erkannte Hardware: {ram_gb:.0f} GB RAM — "
                              f"Klasse: {_KLASSEN_TEXT.get(klasse, klasse)}",
                         bg="#201d16", fg="#9c9184",
                         font=("Segoe UI", 9)).pack(anchor="w", padx=20, pady=(0, 4))
                self.modell_var = tk.StringVar(value=empfohlen)
                for name in MODELLE:
                    label = name + ("  ✅ empfohlen" if name == empfohlen else "")
                    tk.Radiobutton(
                        f, text=label, variable=self.modell_var, value=name,
                        bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
                        activebackground="#201d16").pack(anchor="w", padx=20, pady=2)

            # MEDIZIN ZUERST — es ist die Grundlage, nicht der Zusatz.
            #
            # Es wird IMMER installiert und ist nicht abwaehlbar. 152 MB fuer
            # das Archiv mit dem hoechsten Krisenwert von allen: die
            # nopic-Fassung, also mit vollstaendigen Artikeln —
            # "Blutstillung" 4812 Zeichen, "Erste Hilfe" 26321 Zeichen.
            # Wer nur EIN Archiv haben kann, muss dieses haben.
            med_vorhanden = (WISSEN_DIR / ARCHIVE_MEDIZIN["datei"]).exists()
            self._sektion(f, "Medizin-Wikipedia (wird immer installiert)")
            self.medizin_var = tk.BooleanVar(value=True)
            tk.Label(
                f,
                text=(f"✔ Wikipedia Medizin DE  (~{ARCHIVE_MEDIZIN['groesse']*1000:.0f} MB)"
                      + ("  — bereits vorhanden" if med_vorhanden else "")),
                bg="#201d16", fg="#5ba05b", justify="left").pack(anchor="w", padx=20, pady=2)
            tk.Label(
                f,
                text=("80 000 Medizinartikel, eigenes Archiv auf Port 8082.\n"
                      "Enthält die Erste-Hilfe-Anleitungen, auf die Ilija im\n"
                      "Notfall zugreift — deshalb ohne Wahlmöglichkeit."),
                bg="#201d16", fg="#9c9184", justify="left",
                font=("TkDefaultFont", 8)).pack(anchor="w", padx=24, pady=(2, 6))

            # Allgemeine Wikipedia: optionaler ZUSATZ.
            #
            # Die Auswahl steht IMMER da, auch wenn schon ein Archiv auf dem
            # Stick liegt. Sonst kaeme niemand je an eine neuere Fassung —
            # ein Stick von 2026-01 bliebe fuer immer auf 2026-01.
            #
            # Nur vollstaendige Fassungen stehen zur Wahl; gekuerzte sind
            # bewusst nicht im Katalog (siehe ARCHIVE).
            self._sektion(f, "Allgemeine Wikipedia (optional, zusätzlich)")

            # Was liegt schon da, und gibt es etwas Neueres?
            vorhanden = {}          # familie -> (datum, pfad)
            for a in self.archive_gefunden:
                if "medicine" in a.name:
                    continue
                fam = archiv_familie(a.name)
                if fam:
                    vorhanden[fam] = (archiv_datum(a.name), a)

            # Voreinstellung "keine": Weder 14 noch 52 GB soll jemand
            # versehentlich ziehen — erst recht nicht, wenn schon eines da ist.
            self.archiv_var = tk.StringVar(value=KEIN_ARCHIV)
            tk.Radiobutton(
                f, text=("Nichts herunterladen  (vorhandenes Archiv behalten)"
                         if vorhanden else "Keine allgemeine Wikipedia  (nur Medizin)"),
                variable=self.archiv_var, value=KEIN_ARCHIV,
                bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
                activebackground="#201d16").pack(anchor="w", padx=20, pady=2)
            for name, info in ARCHIVE.items():
                fam = archiv_familie(info["datei"])
                neu = archiv_datum(info["datei"])
                da = vorhanden.get(fam)
                zusatz, farbe = "", "#ece4d3"
                if da:
                    alt = da[0]
                    if alt and neu and neu > alt:
                        zusatz = f"   ← neuer als {alt} auf dem Stick"
                        farbe = "#5ba05b"
                    elif alt and neu and neu == alt:
                        zusatz = "   (bereits vorhanden, gleiche Fassung)"
                        farbe = "#9c9184"
                tk.Radiobutton(
                    f, text=name + zusatz, variable=self.archiv_var, value=name,
                    bg="#201d16", fg=farbe, selectcolor="#17150f",
                    activebackground="#201d16").pack(anchor="w", padx=20, pady=2)
                tk.Label(
                    f,
                    text=("Zusätzliches Allgemeinwissen: Wasser, Technik, Landwirtschaft.\n"
                          "Beide Fassungen enthalten dieselben vollständigen Artikeltexte —\n"
                          "der Unterschied sind nur die Bilder. Für Ilijas Antworten macht\n"
                          "das keinen Unterschied; beim Selberlesen im Archiv schon.\n"
                          "\n"
                          "Die Bildfassung passt NICHT auf einen 64-GB-Stick: 52 GB Archiv\n"
                          "plus Modell und Werkzeuge liegen über dem nutzbaren Platz.\n"
                          "Für sie unten einen anderen Speicherort wählen.\n"
                          "\n"
                          "Gekürzte Fassungen („mini\") werden nicht angeboten — sie enthalten\n"
                          "nur Artikel-Einleitungen und beantworten „was ist das?\", aber nicht\n"
                          "„was tue ich jetzt?\". „Blutstillung\" hat darin 559 statt 4812 Zeichen."),
                    bg="#201d16", fg="#9c9184", justify="left",
                    font=("TkDefaultFont", 8)).pack(anchor="w", padx=24, pady=(2, 6))

            # Speicherort fuer die Archive — frei waehlbar.
            #
            # Ein 52-GB-Archiv passt weder auf einen 64-GB-Stick noch auf
            # jede Systemplatte. Ohne diese Wahl bliebe nur "geht nicht".
            #
            # Es ist EINE Einstellung fuer beide Archive, kein Pfad je Datei:
            # In der Konfiguration bleiben "archiv_datei" und
            # "archiv_medizin_datei" damit reine Dateinamen, und aeltere
            # Konfigurationen ohne "wissen_pfad" funktionieren unveraendert
            # weiter (start.py faellt dann auf WISSEN_DIR zurueck).
            self._sektion(f, "Speicherort der Archive")
            self.wissen_ziel_var = tk.StringVar(value=str(WISSEN_DIR))
            zeile = tk.Frame(f, bg="#201d16")
            zeile.pack(anchor="w", fill="x", padx=20, pady=2)
            self.wissen_pfad_label = tk.Label(
                zeile, textvariable=self.wissen_ziel_var,
                bg="#201d16", fg="#ece4d3", anchor="w", justify="left",
                wraplength=430, font=("TkDefaultFont", 8))
            self.wissen_pfad_label.pack(side="left", fill="x", expand=True)
            tk.Button(zeile, text="Ändern…", command=self._wissen_ordner_waehlen,
                      bg="#7a5a32", fg="#ece4d3", relief="flat",
                      padx=10).pack(side="right", padx=(8, 0))
            self.wissen_platz_label = tk.Label(
                f, text="", bg="#201d16", fg="#9c9184", justify="left",
                font=("TkDefaultFont", 8))
            self.wissen_platz_label.pack(anchor="w", padx=24, pady=(2, 6))
            self._wissen_platz_anzeigen()

            if self.tools_fehlend:
                namen = ", ".join(TOOL_NAMEN[k] for k in self.tools_fehlend)
                self._sektion(f, "Benötigte Programme")
                tk.Label(f, text=f"Werden automatisch mit heruntergeladen: {namen}",
                         bg="#201d16", fg="#9c9184",
                         font=("Segoe UI", 9), justify="left").pack(anchor="w", padx=20)

            tk.Frame(f, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
            self._zeige_netzwerk_modus(f)

            self._zeige_audio_bruecke(f)

            self._zeige_subnetz(f)

            self._zeige_installationsziel(f)

            self._zeige_passwort_felder(f)

            self.status_label = tk.Label(self.footer_parent, text="",
                                         bg="#17150f", fg="#ece4d3",
                                         font=("Segoe UI", 9))
            self.status_label.pack()
            self.progress = ttk.Progressbar(self.footer_parent, length=540,
                                            mode="determinate")
            self.progress.pack(pady=4)

            ttk.Button(self.footer_parent,
                       text="Herunterladen und einrichten",
                       style="Accent.TButton",
                       command=self._herunterladen_und_einrichten
                       ).pack(pady=12, ipadx=20, ipady=8)

        else:
            # Fall 3: Kein Inhalt, kein Internet — klare Anleitung
            self.status_label_check.configure(
                text="❌ Kein Internet verfügbar", fg="#c1442a")

            tk.Label(f, text="Was du jetzt tun kannst:",
                     font=("Segoe UI", 11, "bold"),
                     bg="#201d16", fg="#c68a42").pack(pady=(12, 6))

            anleitung = (
                "1.  Finde jemanden der diesen Stick bereits vorbereitet hat.\n"
                "    → Er kann dir eine Kopie mit allen Daten geben.\n\n"
                "2.  Oder: Sobald wieder Internet verfügbar ist,\n"
                "    SETUP erneut starten — es lädt alles herunter.\n\n"
                "3.  Für die Kommunikation ohne KI:\n"
                "    → Gehe zu START — der Chat funktioniert auch\n"
                "      ohne Modell und Wikipedia."
            )
            tk.Label(f, text=anleitung, justify="left",
                     bg="#201d16", fg="#ece4d3",
                     font=("Segoe UI", 10)).pack(padx=20, anchor="w")

            tk.Frame(f, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=12)

            ttk.Button(self.footer_parent,
                       text="Trotzdem starten (nur Chat, keine KI)",
                       style="Accent.TButton",
                       command=self.root.destroy
                       ).pack(pady=12, ipadx=20, ipady=8)

    def _zeige_nur_passwort(self, titel):
        """Nur Passwort-Reset — kein Download."""
        f = self.main_frame
        tk.Label(f, text=titel, font=("Segoe UI", 12, "bold"),
                 bg="#201d16", fg="#c68a42").pack(pady=16)
        self._zeige_passwort_felder(f)
        self.status_label = tk.Label(self.footer_parent, text="",
                                     bg="#17150f", fg="#ece4d3")
        self.status_label.pack()
        self.progress = ttk.Progressbar(self.footer_parent, length=540, mode="determinate")
        self.progress.pack(pady=4)
        ttk.Button(self.footer_parent, text="Passwort speichern",
                   style="Accent.TButton",
                   command=self._speichern_und_fertig
                   ).pack(pady=12, ipadx=20, ipady=8)

    def _zeige_netzwerk_modus(self, parent):
        """Router/Fritzbox nutzen oder eigenen Hotspot aufspannen."""
        tk.Frame(parent, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
        self._sektion(parent, "Netz aufspannen")

        self.netz_modus_var = tk.StringVar(value="router")

        # ── Router-Option ──────────────────────────────────────────────────
        router_rb = tk.Radiobutton(
            parent,
            text="Vorhandenen Router / Fritzbox nutzen  ✅ empfohlen",
            variable=self.netz_modus_var, value="router",
            command=self._netz_modus_geaendert,
            bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
            activebackground="#201d16",
        )
        router_rb.pack(anchor="w", padx=20, pady=(2, 0))

        self._router_rb = router_rb
        self.router_info_frame = tk.Frame(parent, bg="#201d16")
        self.router_info_frame.pack(fill="x", padx=40, pady=(2, 4))
        ip = _get_local_ip()
        tk.Label(self.router_info_frame,
                 text=f"Deine IP im Netz: {ip}",
                 bg="#201d16", fg="#5ba05b",
                 font=("Segoe UI", 9)).pack(anchor="w")
        tk.Label(self.router_info_frame,
                 text=f"Andere öffnen: http://{ip}:8080",
                 bg="#201d16", fg="#5ba05b",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(self.router_info_frame,
                 text="Alle Geräte müssen im selben WLAN sein.",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 8)).pack(anchor="w")
        tk.Label(self.router_info_frame,
                 text="⚠️  Empfehlung: Nutze für OWLP ein dediziertes Gerät (alter Laptop,\n"
                      "   Raspberry Pi) ohne private Daten — wer im selben WLAN ist,\n"
                      "   ist im selben Netz wie dein Gerät.",
                 bg="#201d16", fg="#c68a42",
                 font=("Segoe UI", 8), justify="left").pack(anchor="w", pady=(4, 0))

        # ── Optionales WLAN-Passwort für QR-Code ───────────────────────────
        tk.Frame(self.router_info_frame, bg="#3a3529", height=1).pack(
            fill="x", pady=(10, 6))
        tk.Label(self.router_info_frame,
                 text="WLAN-Passwort (optional)",
                 bg="#201d16", fg="#ece4d3",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(self.router_info_frame,
                 text="Da der Router / die Fritzbox das WLAN bereitstellt, kennt\n"
                      "Eulennetzwerk das Passwort nicht automatisch.\n"
                      "Trägst du es hier ein, erscheint beim Start ein QR-Code\n"
                      "mit dem Gäste sich direkt ins WLAN einwählen können —\n"
                      "ohne es tippen zu müssen. Das Feld kann leer bleiben.",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 8), justify="left").pack(anchor="w", pady=(2, 4))
        self.wlan_passwort_var = tk.StringVar()
        tk.Entry(self.router_info_frame, textvariable=self.wlan_passwort_var,
                 show="●", width=30,
                 bg="#17150f", fg="#ece4d3",
                 insertbackground="#ece4d3").pack(anchor="w")
        tk.Label(self.router_info_frame,
                 text="Das Passwort wird nur lokal gespeichert und nicht übertragen.",
                 bg="#201d16", fg="#6e675c",
                 font=("Segoe UI", 7)).pack(anchor="w", pady=(2, 0))

        # ── Hotspot-Option ─────────────────────────────────────────────────
        hotspot_rb = tk.Radiobutton(
            parent,
            text="Laptop / PC als Hotspot aufspannen",
            variable=self.netz_modus_var, value="hotspot",
            command=self._netz_modus_geaendert,
            bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
            activebackground="#201d16",
        )
        hotspot_rb.pack(anchor="w", padx=20, pady=(4, 0))

        self._hotspot_rb = hotspot_rb
        self.hotspot_frame = tk.Frame(parent, bg="#201d16")
        # (wird erst bei Auswahl eingeblendet)
        tk.Label(self.hotspot_frame, text="WLAN-Name:",
                 bg="#201d16", fg="#ece4d3",
                 font=("Segoe UI", 9)).pack(anchor="w")
        self.wlan_var = tk.StringVar(value=self._lade_wlan())
        tk.Entry(self.hotspot_frame, textvariable=self.wlan_var, width=28,
                 bg="#17150f", fg="#ece4d3",
                 insertbackground="#ece4d3").pack(anchor="w", pady=2)
        tk.Label(self.hotspot_frame,
                 text="Kein Internet nötig — der Ethernet-Adapter genügt als Quelle.\n"
                      "Windows fragt einmalig nach Administrator-Rechten.",
                 bg="#201d16", fg="#5ba05b",
                 font=("Segoe UI", 8), justify="left").pack(anchor="w")

    def _zeige_subnetz(self, parent):
        """Netzwerk-Bereich — wie viele Geräte soll das Subnetz fassen?"""
        tk.Frame(parent, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
        self._sektion(parent, "Netzwerk-Bereich")
        tk.Label(parent,
                 text="Wie viele Geräte sollen gleichzeitig im Netz sein können?",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 9)).pack(anchor="w", padx=20, pady=(0, 4))

        gespeichert = 24
        if CONFIG_FILE.exists():
            try:
                gespeichert = json.loads(CONFIG_FILE.read_text()).get(
                    "subnetz_praefix", 24)
            except Exception:
                pass

        self.subnetz_var = tk.IntVar(value=gespeichert)

        optionen = [
            (24, "Heim / Dorf",        "bis 254 Geräte  (Standard)", None),
            (22, "Stadtviertel",        "bis 1.022 Geräte",           None),
            (16, "Stadtweiter Einsatz", "bis 65.534 Geräte",
             "⚠️  Nur für erfahrene Nutzer — bei >5.000 Geräten im selben\n"
             "   Subnetz entstehen Broadcast-Stürme die das Netz verlangsamen."),
        ]
        for praefix, bezeichnung, hinweis, warnung in optionen:
            zeile = tk.Frame(parent, bg="#201d16")
            zeile.pack(fill="x", padx=20, pady=1)
            tk.Radiobutton(
                zeile,
                text=f"/{praefix}  —  {bezeichnung}",
                variable=self.subnetz_var, value=praefix,
                bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
                activebackground="#201d16",
                command=self._subnetz_geaendert,
            ).pack(side="left")
            tk.Label(zeile, text=hinweis,
                     bg="#201d16", fg="#6e675c",
                     font=("Segoe UI", 8)).pack(side="left", padx=(8, 0))
            if warnung:
                self._subnetz_warnung_label = tk.Label(
                    parent, text=warnung,
                    bg="#201d16", fg="#c68a42",
                    font=("Segoe UI", 8), justify="left")

        tk.Frame(parent, bg="#3a3529", height=1).pack(fill="x", padx=20, pady=(8, 4))
        tk.Label(parent,
                 text="Empfehlung für Großstädte (ab 500.000 Einwohner):",
                 bg="#201d16", fg="#ece4d3",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=20)
        tk.Label(parent,
                 text="→  Jeden Stick auf /24 belassen.\n"
                      "→  Viele Sticks aufstellen (1 pro 200–500m) und per registry.json\n"
                      "   oder automatischer Discovery vernetzen.\n"
                      "→  Die Million erreicht man durch viele kleine Netze — nicht durch ein riesiges.",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 8), justify="left").pack(anchor="w", padx=20, pady=(2, 0))

        self._subnetz_geaendert()

    def _zeige_audio_bruecke(self, parent):
        """Audio-FSK-Brücke — optionaler Abschnitt."""
        tk.Frame(parent, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
        self._sektion(parent, "Audio-FSK-Brücke (optional)")

        self.audio_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            parent,
            text="Aktivieren — verbindet OWLP-Netze über Walkie-Talkie oder Soundkarte\n"
                 "(FSK Bell-202, 1200 Baud — kein pip nötig)",
            variable=self.audio_var,
            command=self._audio_geaendert,
            bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
            activebackground="#201d16", justify="left",
        ).pack(anchor="w", padx=20, pady=4)

        self._audio_detail = tk.Frame(parent, bg="#201d16")
        tk.Label(self._audio_detail,
                 text="Soundkarte / Gerät (leer = Standard):",
                 bg="#201d16", fg="#ece4d3",
                 font=("Segoe UI", 9)).pack(anchor="w")
        self.audio_geraet_var = tk.StringVar()
        tk.Entry(self._audio_detail, textvariable=self.audio_geraet_var,
                 width=24, bg="#17150f", fg="#ece4d3",
                 insertbackground="#ece4d3").pack(anchor="w")
        tk.Label(self._audio_detail,
                 text="Linux: z.B. 'hw:1,0'   macOS/Windows: leer lassen",
                 bg="#201d16", fg="#6e675c",
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))

        tk.Label(parent,
                 text="Benötigt: arecord (Linux), sox (macOS) oder ffmpeg (Windows) für Empfang.",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 8)).pack(anchor="w", padx=20)

        self._zeige_mqtt_region(parent)

    # Meshtastic-Funkregionen. Der MQTT-Server gliedert die Themen nach
    # Region: msh/<REGION>/2/json/<Kanal>/<Knoten>
    MQTT_REGIONEN = [
        ("EU_868", "Europa 868 MHz — Deutschland, Österreich, Schweiz"),
        ("EU_433", "Europa 433 MHz"),
        ("US",     "USA / Kanada"),
        ("ANZ",    "Australien / Neuseeland"),
        ("IN",     "Indien"),
        ("JP",     "Japan"),
        ("KR",     "Korea"),
        ("TW",     "Taiwan"),
        ("CN",     "China"),
        ("RU",     "Russland"),
        ("UA_868", "Ukraine 868 MHz"),
        ("TH",     "Thailand"),
        ("SG_923", "Singapur"),
        ("+",      "ALLE Regionen weltweit — nicht empfohlen"),
    ]

    def _zeige_mqtt_region(self, parent):
        """Regionsfilter für die Meshtastic-MQTT-Brücke.

        Warum das eine Einstellung braucht statt eines festen Werts:

        Die Brücke abonnierte bisher `msh/+/2/json/#` — alle Regionen, alle
        Kanäle, weltweit. Jede Textnachricht des öffentlichen
        Meshtastic-Netzes landete damit im lokalen Dorfnetz. Das ist zweierlei
        Problem: Fremder Verkehr verdrängt in den Warteschlangen den lokalen
        (je Peer ist nur Platz für 50 Einträge), und es werden Nachrichten
        wildfremder Menschen in ein Nachbarschaftsnetz gespiegelt.

        Eine Region ist die passende Granularität: Wer in Offenburg einen
        Stick aufstellt, will EU_868 — nicht Taiwan.
        """
        tk.Frame(parent, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
        self._sektion(parent, "Meshtastic über MQTT (optional)")

        tk.Label(parent,
                 text="Nur nötig, wenn kein eigenes Funkgerät vorhanden ist.\n"
                      "Mit USB-Funkgerät läuft die Brücke ohne Internet — dann ist das hier egal.",
                 bg="#201d16", fg="#9c9184", justify="left",
                 font=("Segoe UI", 8)).pack(anchor="w", padx=20, pady=(0, 4))

        zeile = tk.Frame(parent, bg="#201d16")
        zeile.pack(anchor="w", padx=20, pady=2)
        tk.Label(zeile, text="Funkregion:", bg="#201d16", fg="#ece4d3",
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))

        self._mqtt_beschriftungen = {f"{k} — {t}": k for k, t in self.MQTT_REGIONEN}
        vorgabe = next(b for b, k in self._mqtt_beschriftungen.items() if k == "EU_868")
        self.mqtt_region_anzeige = tk.StringVar(value=vorgabe)
        menue = tk.OptionMenu(zeile, self.mqtt_region_anzeige,
                              *self._mqtt_beschriftungen.keys(),
                              command=lambda _=None: self._mqtt_region_geaendert())
        menue.configure(bg="#17150f", fg="#ece4d3", activebackground="#201d16",
                        highlightthickness=0, relief="flat", anchor="w", width=44)
        menue["menu"].configure(bg="#17150f", fg="#ece4d3")
        menue.pack(side="left")

        self._mqtt_warnung = tk.Label(
            parent,
            text="⚠  Alle Regionen: Der gesamte weltweite Meshtastic-Verkehr wird ins\n"
                 "    lokale Netz gespiegelt. Er verdrängt dort örtliche Nachrichten.",
            bg="#201d16", fg="#c68a42", justify="left",
            font=("Segoe UI", 8))

        # ── Ratenbegrenzung Empfang ──────────────────────────────────────
        # Auch mit Regionsfilter kommt aus einer belebten Region mehr, als ein
        # Dorfnetz gebrauchen kann. Jede angenommene Nachricht geht an alle
        # lokalen Peers, wo je Peer nur 50 Plätze sind — ohne Grenze verdrängt
        # fremder Verkehr genau das, wofür das Netz da ist.
        zeile2 = tk.Frame(parent, bg="#201d16")
        zeile2.pack(anchor="w", padx=20, pady=(6, 2))
        tk.Label(zeile2, text="Empfang höchstens:", bg="#201d16", fg="#ece4d3",
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))

        self._mqtt_raten = {
            "10 Nachrichten/Minute — sehr eng":            10,
            "30 Nachrichten/Minute — Vorgabe":             30,
            "60 Nachrichten/Minute":                       60,
            "120 Nachrichten/Minute":                     120,
            "unbegrenzt — nicht empfohlen":                 0,
        }
        self.mqtt_rate_anzeige = tk.StringVar(value="30 Nachrichten/Minute — Vorgabe")
        menue2 = tk.OptionMenu(zeile2, self.mqtt_rate_anzeige,
                               *self._mqtt_raten.keys(),
                               command=lambda _=None: self._mqtt_rate_geaendert())
        menue2.configure(bg="#17150f", fg="#ece4d3", activebackground="#201d16",
                         highlightthickness=0, relief="flat", anchor="w", width=36)
        menue2["menu"].configure(bg="#17150f", fg="#ece4d3")
        menue2.pack(side="left")

        self._mqtt_rate_warnung = tk.Label(
            parent,
            text="⚠  Unbegrenzt: Bei viel Funkverkehr füllen fremde Nachrichten die\n"
                 "    Warteschlangen (50 Plätze je Teilnehmer) und verdrängen örtliche.",
            bg="#201d16", fg="#c68a42", justify="left",
            font=("Segoe UI", 8))

    def _mqtt_rate_geaendert(self):
        if self._mqtt_raten.get(self.mqtt_rate_anzeige.get(), 30) == 0:
            self._mqtt_rate_warnung.pack(anchor="w", padx=20, pady=(2, 4))
        else:
            self._mqtt_rate_warnung.pack_forget()

    def _mqtt_rate_wert(self) -> int:
        """Gewählte Empfangsgrenze in Nachrichten je Minute (0 = unbegrenzt)."""
        anzeige = getattr(self, "mqtt_rate_anzeige", None)
        if anzeige is None:
            return 30
        return self._mqtt_raten.get(anzeige.get(), 30)

    def _mqtt_region_geaendert(self):
        gewaehlt = self._mqtt_beschriftungen.get(self.mqtt_region_anzeige.get(), "EU_868")
        if gewaehlt == "+":
            self._mqtt_warnung.pack(anchor="w", padx=20, pady=(2, 4))
        else:
            self._mqtt_warnung.pack_forget()

    def _mqtt_region_wert(self) -> str:
        """Der gewählte Regionsschlüssel (z.B. 'EU_868') — Vorgabe EU_868."""
        anzeige = getattr(self, "mqtt_region_anzeige", None)
        if anzeige is None:
            return "EU_868"
        return self._mqtt_beschriftungen.get(anzeige.get(), "EU_868")

    def _subnetz_geaendert(self):
        if not hasattr(self, "_subnetz_warnung_label"):
            return
        if getattr(self, "subnetz_var", tk.IntVar(value=24)).get() == 16:
            self._subnetz_warnung_label.pack(anchor="w", padx=40, pady=(0, 4))
        else:
            self._subnetz_warnung_label.pack_forget()

    def _audio_geaendert(self):
        if self.audio_var.get():
            self._audio_detail.pack(fill="x", padx=40, pady=(0, 4))
        else:
            self._audio_detail.pack_forget()

    def _netz_modus_geaendert(self):
        if self.netz_modus_var.get() == "router":
            self.hotspot_frame.pack_forget()
            self.router_info_frame.pack(fill="x", padx=40, pady=(2, 4),
                                        after=self._router_rb)
        else:
            self.router_info_frame.pack_forget()
            self.hotspot_frame.pack(fill="x", padx=40, pady=(2, 4),
                                    after=self._hotspot_rb)

    def _zeige_passwort_felder(self, parent):
        self._sektion(parent, "Admin-Passwort")
        tk.Label(parent,
                 text="Schützt die Modellsteuerung im WLAN.\n"
                      "Nur zurücksetzbar wenn du direkt am Gerät sitzt.\n"
                      "⚠️  Schreib es auf — du kannst es nicht per E-Mail zurücksetzen.",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 9), justify="left").pack(anchor="w", padx=20)

        self.pw_var = tk.StringVar()
        self.pw2_var = tk.StringVar()
        tk.Label(parent, text="Passwort (mind. 8 Zeichen):",
                 bg="#201d16", fg="#ece4d3").pack(anchor="w", padx=20, pady=(8, 0))
        tk.Entry(parent, textvariable=self.pw_var, show="●", width=30,
                 bg="#17150f", fg="#ece4d3",
                 insertbackground="#ece4d3").pack(anchor="w", padx=20)
        tk.Label(parent, text="Wiederholen:",
                 bg="#201d16", fg="#ece4d3").pack(anchor="w", padx=20, pady=(8, 0))
        tk.Entry(parent, textvariable=self.pw2_var, show="●", width=30,
                 bg="#17150f", fg="#ece4d3",
                 insertbackground="#ece4d3").pack(anchor="w", padx=20)

    def _sektion(self, parent, titel):
        tk.Label(parent, text=titel,
                 font=("Segoe UI", 10, "bold"),
                 bg="#201d16", fg="#c68a42").pack(anchor="w", padx=10, pady=(12, 4))

    def _lade_wlan(self):
        if CONFIG_FILE.exists():
            try:
                return json.loads(CONFIG_FILE.read_text()).get(
                    "wlan_name", WLAN_STANDARD)
            except Exception:
                pass
        return WLAN_STANDARD

    def _passwort_validieren(self):
        pw = self.pw_var.get()
        if len(pw) < 8:
            messagebox.showerror("Fehler",
                                 "Passwort muss mindestens 8 Zeichen haben.")
            return None
        if pw != self.pw2_var.get():
            messagebox.showerror("Fehler", "Passwörter stimmen nicht überein.")
            return None
        return pw

    def _speichern_und_fertig(self):
        """Fall 1 + Reset: nur Konfiguration und Passwort speichern."""
        pw = self._passwort_validieren()
        if not pw:
            return
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        # Passwort
        with open(HASH_FILE, "w") as f:
            json.dump(passwort_hashen(pw), f)
        _nur_fuer_mich(HASH_FILE)
        # Config
        cfg = {}
        if CONFIG_FILE.exists():
            try:
                cfg = json.loads(CONFIG_FILE.read_text())
            except Exception:
                pass
        modus = getattr(self, "netz_modus_var", tk.StringVar(value="router")).get()
        cfg["netz_modus"] = modus
        if modus == "router":
            # Nur eintragen, wenn wirklich eine ermittelt wurde. Sonst den
            # Schluessel entfernen — start.py ermittelt die Adresse beim
            # Start selbst und tut das gruendlicher (drei Stufen).
            ip = _get_local_ip()
            if ip:
                cfg["server_ip"] = ip
            else:
                cfg.pop("server_ip", None)
            pw_wlan = getattr(self, "wlan_passwort_var", tk.StringVar()).get().strip()
            if pw_wlan:
                cfg["wlan_passwort"] = pw_wlan
            else:
                cfg.pop("wlan_passwort", None)
        else:
            cfg["wlan_name"]  = getattr(self, "wlan_var",
                                        tk.StringVar(value=WLAN_STANDARD)).get() or WLAN_STANDARD
            cfg["hotspot_ip"] = hotspot_adresse()
        if self.modelle_gefunden:
            cfg["modell_datei"] = self.modelle_gefunden[0].name
        if self.archive_gefunden:
            # Allgemeines Archiv: jedes .zim das NICHT das Medizin-Archiv ist.
            #
            # Liegen mehrere da (z.B. mini UND nopic), wird das GROESSTE
            # genommen. Bewusst nach Dateigroesse und nicht nach dem Namen:
            # "erstes gefundenes" haette je nach Sortierung das Mini-Archiv
            # erwischt, und ein Namensverbot ("_mini_") waere derselbe Fehler
            # wie bei der 7B-Schwelle, die die Modellgroesse aus dem
            # Dateinamen las (CLAUDE.md Nr. 11) — eine Umbenennung haette ihn
            # ausgehebelt. Die Dateigroesse laesst sich nicht umbenennen.
            allgemein = [a for a in self.archive_gefunden
                         if "medicine" not in a.name]
            if allgemein:
                # Erst auf vollstaendige Archive einschraenken (gemessen an
                # der Dateigroesse), dann das NEUESTE davon nehmen.
                #
                # "Groesstes" allein reichte nicht mehr, seit man ueber SETUP
                # aktualisieren kann: Danach liegen zwei nopic-Archive da,
                # 2026-01 und z.B. 2026-07, nahezu gleich gross — die
                # Groesse haette willkuerlich entschieden.
                voll = [a for a in allgemein
                        if a.stat().st_size / 1024 ** 3 >= ARCHIV_MIN_GB]
                kandidaten = voll or allgemein
                bestes = max(kandidaten,
                             key=lambda a: (archiv_datum(a.name) or "",
                                            a.stat().st_size))
                cfg["archiv_datei"] = bestes.name
            medizin = [a for a in self.archive_gefunden if "medicine" in a.name]
            if medizin:
                cfg["archiv_medizin_datei"] = medizin[0].name
        cfg["session_minuten"] = 15
        cfg["audio_bruecke"] = getattr(self, "audio_var", tk.BooleanVar()).get()
        geraet = getattr(self, "audio_geraet_var", tk.StringVar()).get().strip()
        if geraet:
            cfg["audio_geraet"] = geraet
        else:
            cfg.pop("audio_geraet", None)
        # Regionsfilter für die Meshtastic-MQTT-Brücke. Ohne ihn abonniert
        # sie alle Regionen weltweit und spiegelt fremden Verkehr ins
        # lokale Netz — siehe _zeige_mqtt_region().
        cfg["mqtt_region"] = self._mqtt_region_wert()
        cfg["mqtt_rate_limit"] = self._mqtt_rate_wert()
        cfg["subnetz_praefix"] = getattr(self, "subnetz_var", tk.IntVar(value=24)).get()
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
        _nur_fuer_mich(CONFIG_FILE)

        # Hotspot einrichten (plattformabhaengig, einmalig)
        self._richte_hotspot_ein()

        # Medizin-Archiv nachladen wenn gewuenscht und noch nicht vorhanden
        med_pfad = WISSEN_DIR / ARCHIVE_MEDIZIN["datei"]
        if getattr(self, "medizin_var", tk.BooleanVar()).get() and not med_pfad.exists():
            self.status_label.configure(text="⬇️  Lade Medizin-Wikipedia…")
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
            threading.Thread(target=self._lade_medizin_archiv,
                             daemon=True).start()
        else:
            self.progress.configure(value=100)
            self.status_label.configure(text="✅ Fertig! Ilija startet...")
            self.root.after(600, self._ilija_starten_und_schliessen)

    def _lade_medizin_archiv(self):
        import urllib.request
        med_pfad = WISSEN_DIR / ARCHIVE_MEDIZIN["datei"]
        try:
            WISSEN_DIR.mkdir(parents=True, exist_ok=True)
            tmp = med_pfad.with_suffix(".tmp")

            def fortschritt(block_nr, block_groesse, gesamt):
                if gesamt <= 0:
                    return
                heruntergeladen = min(block_nr * block_groesse, gesamt)
                prozent = heruntergeladen / gesamt * 100
                mb_geladen = heruntergeladen / 1024 / 1024
                mb_gesamt  = gesamt / 1024 / 1024
                self.root.after(0, lambda p=prozent: self.progress.configure(
                    mode="determinate", value=p))
                self.root.after(0, lambda ml=mb_geladen, mg=mb_gesamt:
                    self.status_label.configure(
                        text=f"⬇️  Medizin-Wiki: {ml:.0f} / {mg:.0f} MB"))

            urllib.request.urlretrieve(ARCHIVE_MEDIZIN["url"], tmp,
                                       reporthook=fortschritt)
            tmp.rename(med_pfad)
            cfg = {}
            if CONFIG_FILE.exists():
                try:
                    cfg = json.loads(CONFIG_FILE.read_text())
                except Exception:
                    pass
            cfg["archiv_medizin_datei"] = med_pfad.name
            CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
            _nur_fuer_mich(CONFIG_FILE)
            self.root.after(0, lambda: self.progress.configure(value=100))
            self.root.after(0, lambda: self.status_label.configure(
                text="✅ Medizin-Wiki heruntergeladen! Ilija startet…"))
        except Exception as e:
            self.root.after(0, lambda: self.status_label.configure(
                text=f"⚠️  Download fehlgeschlagen: {e} — Ilija startet trotzdem…"))
        self.root.after(800, self._ilija_starten_und_schliessen)

    def _ilija_starten_und_schliessen(self):
        if self._soll_installieren():
            self._status("📋 Kopiere auf Festplatte — bitte warten...")
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
            threading.Thread(target=self._kopieren_thread, daemon=True).start()
        else:
            self._starte_von(Path(__file__).parent / "start.py")

    # ── Installations-Methoden ────────────────────────────────────────────────

    def _zeige_installationsziel(self, parent):
        """Abschnitt: Stick bleiben oder auf Festplatte installieren."""
        tk.Frame(parent, bg="#3a3529", height=1).pack(fill="x", padx=16, pady=8)
        self._sektion(parent, "Installationsziel")
        tk.Label(parent,
                 text="Soll Ilija auf dem Stick bleiben oder sich auf\n"
                      "die Festplatte dieses Geräts installieren?",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 9), justify="left").pack(anchor="w", padx=20)

        self.install_ziel_var = tk.StringVar(value="stick")

        tk.Radiobutton(parent,
                       text="Auf dem Stick bleiben  "
                            "(Standard — Pi, alter Laptop, Weitergabe an andere)",
                       variable=self.install_ziel_var, value="stick",
                       command=self._install_ziel_geaendert,
                       bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
                       activebackground="#201d16").pack(anchor="w", padx=20, pady=2)

        lokal_frame = tk.Frame(parent, bg="#201d16")
        lokal_frame.pack(fill="x", padx=20, pady=2)

        tk.Radiobutton(lokal_frame,
                       text="Auf Festplatte installieren:",
                       variable=self.install_ziel_var, value="lokal",
                       command=self._install_ziel_geaendert,
                       bg="#201d16", fg="#ece4d3", selectcolor="#17150f",
                       activebackground="#201d16").pack(side="left")

        self.ziel_pfad_var = tk.StringVar(value="")
        self.ziel_pfad_entry = tk.Entry(lokal_frame, textvariable=self.ziel_pfad_var,
                                        width=20, state="disabled",
                                        bg="#17150f", fg="#ece4d3",
                                        insertbackground="#ece4d3",
                                        disabledbackground="#141209",
                                        disabledforeground="#6e675c")
        self.ziel_pfad_entry.pack(side="left", padx=4)

        self.ziel_waehlen_btn = ttk.Button(lokal_frame, text="Ordner…",
                                           command=self._pfad_waehlen,
                                           state="disabled")
        self.ziel_waehlen_btn.pack(side="left")

        tk.Label(parent,
                 text="→ Stick kopiert sich vollständig ans Ziel.\n"
                      "→ Stick kann danach abgezogen und weitergegeben werden.\n"
                      "→ Große Modelle (8B, 70B) starten dann 5–10× schneller.",
                 bg="#201d16", fg="#9c9184",
                 font=("Segoe UI", 8), justify="left").pack(anchor="w", padx=40, pady=(0, 4))

    def _install_ziel_geaendert(self):
        ist_lokal = self.install_ziel_var.get() == "lokal"
        self.ziel_pfad_entry.configure(state="normal" if ist_lokal else "disabled")
        self.ziel_waehlen_btn.configure(state="normal" if ist_lokal else "disabled")

    def _pfad_waehlen(self):
        from tkinter import filedialog
        pfad = filedialog.askdirectory(title="Installationsordner wählen")
        if pfad:
            self.ziel_pfad_var.set(pfad)
            self.install_ziel_var.set("lokal")
            self._install_ziel_geaendert()

    def _soll_installieren(self):
        return (hasattr(self, "install_ziel_var")
                and self.install_ziel_var.get() == "lokal"
                and bool(getattr(self, "ziel_pfad_var",
                                 tk.StringVar()).get().strip()))

    def _kopieren_thread(self):
        ziel = Path(self.ziel_pfad_var.get().strip())
        try:
            # Alle Dateien zaehlen fuer Fortschrittsanzeige
            dateien = [p for p in STICK_ROOT.rglob("*")
                       if p.is_file() and p.suffix != ".tmp"]
            gesamt = sum(p.stat().st_size for p in dateien)
            kopiert = 0
            for src in dateien:
                rel = src.relative_to(STICK_ROOT)
                dst = ziel / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                kopiert += src.stat().st_size
                if gesamt:
                    pct = kopiert / gesamt * 100
                    mb  = kopiert / 1024 / 1024
                    self.root.after(0, lambda p=pct, m=mb:
                                    self._update_progress(p, "Installiere", m))
            self._erstelle_starter(ziel)
            self.root.after(0, lambda: self.progress.stop())
            self.root.after(0, lambda: self.progress.configure(
                mode="determinate", value=100))
            self._status("✅ Installiert! Ilija startet vom neuen Ort…")
            self.root.after(800, lambda: self._starte_von(
                ziel / "05-genesis-stick" / "start.py"))
        except Exception as e:
            self.root.after(0, lambda: self.progress.stop())
            self._status(f"⚠️  Kopieren fehlgeschlagen: {e} — starte vom Stick…")
            self.root.after(1000, lambda: self._starte_von(
                Path(__file__).parent / "start.py"))

    def _erstelle_starter(self, ziel):
        """Legt ein Doppelklick-Starter-Script im Installationsordner an."""
        start = ziel / "05-genesis-stick" / "start.py"
        if platform.system() == "Windows":
            bat = ziel / "Ilija starten.bat"
            bat.write_text(
                f'@echo off\nstart "" pythonw "{start}"\n', encoding="utf-8")
        else:
            sh = ziel / "ilija-starten.sh"
            sh.write_text(f'#!/bin/sh\npython3 "{start}"\n', encoding="utf-8")
            sh.chmod(0o755)

    # ── Hotspot-Einrichtung ───────────────────────────────────────────────────

    def _richte_hotspot_ein(self):
        """Richtet den WLAN-Hotspot plattformabhaengig ein (nur im Hotspot-Modus)."""
        modus = getattr(self, "netz_modus_var", tk.StringVar(value="router")).get()
        if modus == "router":
            ip = _get_local_ip()
            self._status(f"✅ Router-Modus — andere öffnen: http://{ip}:8080")
            return
        ssid = getattr(self, "wlan_var",
                       tk.StringVar(value=WLAN_STANDARD)).get() or WLAN_STANDARD
        system = platform.system()
        if system == "Linux":
            self._hotspot_linux(ssid)
        elif system == "Windows":
            self._hotspot_windows(ssid)
        elif system == "Darwin":
            self._hotspot_macos_anleitung(ssid)

    @staticmethod
    def _wlan_schnittstelle(vorgabe="wlan0"):
        """Name der WLAN-Schnittstelle dieses Rechners.

        `wlan0` stand bis 05.08.2026 fest verdrahtet in nmcli-Aufruf und
        dnsmasq-Konfiguration. Auf einem Raspberry Pi stimmt das meistens —
        auf einem Linux-Laptop heisst die Karte seit den "predictable network
        interface names" aber `wlp2s0`, `wlp3s0` o.ae.

        Folge dort: nmcli scheitert an einer nicht existierenden
        Schnittstelle, der Fehler wird verschluckt, und die dnsmasq-Datei wird
        fuer `wlan0` geschrieben — fuer ein Geraet, das es nicht gibt.
        Gemeldet wurde trotzdem Erfolg.

        Erkennung ohne Fremdbibliothek: Eine Schnittstelle ist drahtlos, wenn
        /sys/class/net/<name>/wireless existiert.
        """
        try:
            netz_dir = Path("/sys/class/net")
            if netz_dir.exists():
                kandidaten = sorted(p.name for p in netz_dir.iterdir()
                                    if (p / "wireless").exists())
                if kandidaten:
                    # wlan0 bevorzugen, wenn vorhanden — sonst die erste.
                    return vorgabe if vorgabe in kandidaten else kandidaten[0]
        except Exception:
            pass
        return vorgabe

    @staticmethod
    def _dhcp_bereich(server_ip: str, praefix: int):
        """Berechnet (dhcp_start, dhcp_end, netzmaske) für dnsmasq."""
        import ipaddress
        netz  = ipaddress.IPv4Network(f"{server_ip}/{praefix}", strict=False)
        hosts = list(netz.hosts())
        return str(hosts[1]), str(hosts[-1]), str(netz.netmask)

    def _schreibe_dnsmasq_config(self, server_ip: str, praefix: int) -> bool:
        """Schreibt /etc/dnsmasq.d/owlp.conf und startet dnsmasq neu.

        True nur, wenn die Datei geschrieben wurde UND dnsmasq danach lief.
        Vorher galt schon das blosse Schreiben als Erfolg — auch wenn
        `systemctl restart` fehlschlug, weil dnsmasq gar nicht installiert
        war oder die Konfiguration nicht annahm. Gemeldet wurde ein Haken.
        """
        start, ende, maske = self._dhcp_bereich(server_ip, praefix)
        schnittstelle = self._wlan_schnittstelle()
        config = (
            "# OWLP dnsmasq — automatisch generiert\n"
            f"interface={schnittstelle}\n"
            f"dhcp-range={start},{ende},{maske},24h\n"
            f"address=/owlp.local/{server_ip}\n"
        )
        try:
            Path("/etc/dnsmasq.d").mkdir(parents=True, exist_ok=True)
            Path("/etc/dnsmasq.d/owlp.conf").write_text(config)
        except PermissionError:
            self._letzter_hotspot_fehler = (
                "/etc/dnsmasq.d ist nicht beschreibbar — SETUP mit sudo starten")
            return False
        except Exception as e:
            self._letzter_hotspot_fehler = f"dnsmasq-Konfiguration: {e}"
            return False

        try:
            r = subprocess.run(["systemctl", "restart", "dnsmasq"],
                               capture_output=True, timeout=10)
            if r.returncode != 0:
                meldung = (r.stderr or b"").decode(errors="replace").strip()
                self._letzter_hotspot_fehler = (
                    f"dnsmasq startet nicht ({meldung[:120] or 'ohne Meldung'})")
                return False
        except FileNotFoundError:
            self._letzter_hotspot_fehler = "systemctl nicht gefunden"
            return False
        except Exception as e:
            self._letzter_hotspot_fehler = f"systemctl: {e}"
            return False

        self._letzter_hotspot_fehler = ""
        return True

    def _hotspot_linux(self, ssid):
        """Linux / Raspberry Pi: nmcli bevorzugt, Fallback hostapd vom Stick.

        Meldet einen Haken nur fuer das, was wirklich geklappt hat. Bis
        05.08.2026 stand hier "✅ hostapd/dnsmasq installiert", ohne dass
        irgendein Rueckgabewert geprueft wurde: `dpkg -i` scheitert ohne
        root-Rechte, der Fehler wurde verschluckt, und der Betreiber ging von
        einem eingerichteten Hotspot aus. Derselbe rote Faden wie in
        start.py, router.py und den Transporten.
        """
        praefix       = getattr(self, "subnetz_var", tk.IntVar(value=24)).get()
        server_ip     = HOTSPOT_IP
        schnittstelle = self._wlan_schnittstelle()
        self._letzter_hotspot_fehler = ""

        # Versuch 1: nmcli (NetworkManager, meist vorinstalliert)
        # Alte owlp-hotspot-Verbindung entfernen falls vorhanden
        try:
            subprocess.run(["nmcli", "connection", "delete", "owlp-hotspot"],
                           capture_output=True, timeout=5)
        except Exception:
            pass
        try:
            subprocess.run([
                "nmcli", "connection", "add",
                "type", "wifi", "con-name", "owlp-hotspot",
                "ifname", schnittstelle, "ssid", ssid,
                "mode", "ap",
                "ipv4.method", "shared",
                "ipv4.addresses", f"{server_ip}/{praefix}",
            ], capture_output=True, timeout=10, check=True)
            subprocess.run(["nmcli", "connection", "up", "owlp-hotspot"],
                           capture_output=True, timeout=10, check=True)
            self._status(f"✅ WLAN-Hotspot '{ssid}' aktiv "
                         f"(nmcli, {schnittstelle}, /{praefix}) — offenes Netz")
            return
        except FileNotFoundError:
            self._letzter_hotspot_fehler = "nmcli nicht vorhanden"
        except subprocess.CalledProcessError as e:
            meldung = (e.stderr or b"").decode(errors="replace").strip()
            self._letzter_hotspot_fehler = (
                f"nmcli: {meldung[:120] or 'ohne Meldung'}")
        except Exception as e:
            self._letzter_hotspot_fehler = f"nmcli: {e}"

        # Versuch 2: hostapd + dnsmasq vom Stick installieren
        pkg_dir = STICK_ROOT / "packages"
        if not pkg_dir.exists():
            self._status(f"⚠️  Hotspot nicht eingerichtet ({self._letzter_hotspot_fehler}) "
                         f"— und keine Hotspot-Pakete auf dem Stick")
            return

        arch = "arm64" if platform.machine().lower() in ("aarch64", "arm64") \
               else "x86_64"
        installiert, gescheitert = [], []
        for name in (f"hostapd_{arch}.deb", f"dnsmasq_{arch}.deb"):
            pkg = pkg_dir / name
            if not pkg.exists():
                gescheitert.append(f"{name} fehlt")
                continue
            try:
                r = subprocess.run(["dpkg", "-i", str(pkg)],
                                   capture_output=True, timeout=30)
                if r.returncode == 0:
                    installiert.append(name)
                else:
                    meldung = (r.stderr or b"").decode(errors="replace").strip()
                    gescheitert.append(f"{name}: {meldung[:80] or 'dpkg-Fehler'}")
            except FileNotFoundError:
                gescheitert.append("dpkg nicht vorhanden")
                break
            except Exception as e:
                gescheitert.append(f"{name}: {e}")

        if gescheitert:
            hinweis = "; ".join(gescheitert[:2])
            self._status(f"⚠️  Hotspot nicht eingerichtet — {hinweis}. "
                         f"Meist fehlen root-Rechte: SETUP mit sudo starten.")
            return

        if self._schreibe_dnsmasq_config(server_ip, praefix):
            self._status(
                f"✅ hostapd/dnsmasq installiert — Hotspot '{ssid}' "
                f"({schnittstelle}, /{praefix}) beim nächsten Start aktiv, "
                f"offenes Netz")
        else:
            self._status(
                f"⚠️  Pakete installiert, aber dnsmasq nicht eingerichtet: "
                f"{self._letzter_hotspot_fehler or 'unbekannter Fehler'}")

    @staticmethod
    def _hostednetwork_laeuft() -> bool:
        """Fragt Windows, ob das gehostete Netz WIRKLICH laeuft.

        `netsh wlan start hostednetwork` kann Rueckgabewert 0 liefern und
        trotzdem nichts starten. Deshalb wird der Zustand danach nachgelesen
        statt geglaubt.
        """
        try:
            r = subprocess.run(["netsh", "wlan", "show", "hostednetwork"],
                               capture_output=True, text=True, timeout=10)
            for zeile in (r.stdout or "").splitlines():
                z = zeile.strip().lower()
                if z.startswith("status") or z.startswith("zustand"):
                    return "started" in z or "gestartet" in z
        except Exception:
            pass
        return False

    @staticmethod
    def _uplink_vorhanden() -> bool:
        """Hat irgendein Netzwerkadapter Link?

        Windows 11 verweigert den mobilen Hotspot, wenn keine Verbindung
        besteht: "Ein mobiler Hotspot kann nicht eingerichtet werden, weil
        Ihr PC keine Ethernet-, WLAN- oder Datenverbindung aufweist."
        Der Schalter steht dann fest auf Aus.

        Gemessen am 05.08.2026. Internet braucht es dafuer nicht — ein
        Ethernet-Kabel in einen Switch reicht Windows als "Verbindung".
        Aber irgendein Link muss da sein, sonst laeuft der Betreiber durch
        UAC und Einstellungsdialog in eine Sackgasse.

        Bei Unsicherheit True: lieber den Versuch wagen, als ihn wegen
        einer unbekannten netsh-Ausgabe faelschlich zu verweigern.
        """
        try:
            r = subprocess.run(["netsh", "interface", "show", "interface"],
                               capture_output=True, text=True, timeout=10)
        except Exception:
            return True

        gelesen = False
        for zeile in (r.stdout or "").splitlines():
            teile = zeile.split()
            if len(teile) < 4 or teile[0].startswith("-"):
                continue
            zustand = teile[1].lower()
            # Bewusst exakter Vergleich statt Teilstring-Suche:
            # "Disconnected" enthaelt "connected".
            if zustand in ("connected", "verbunden"):
                return True
            if zustand in ("disconnected", "getrennt"):
                gelesen = True

        # Nur verweigern, wenn wir die Tabelle wirklich gelesen haben und
        # darin nichts verbunden war. Kam etwas Unverstandenes zurueck —
        # andere Sprache, anderes Format —, dann lieber den Versuch wagen.
        return not gelesen

    def _hotspot_windows(self, ssid):
        """Windows 10/11: netsh hosted network, Fallback auf Mobile Hotspot."""
        if not self._uplink_vorhanden():
            self._status(
                "⚠️  Kein Netzwerkadapter mit Verbindung — Windows verweigert "
                "den Hotspot in diesem Zustand.")
            messagebox.showwarning(
                "Hotspot nicht möglich",
                "Windows 11 öffnet keinen WLAN-Hotspot, solange der PC "
                "überhaupt keine Verbindung hat — auch dann nicht, wenn "
                "gar kein Internet gebraucht wird.\n\n"
                "Was stattdessen das WLAN aufspannt:\n\n"
                "  •  Ein Router.  Jede FritzBox, jeder Reise-Router "
                "(GL.iNet, TP-Link) strahlt WLAN aus, sobald er Strom hat — "
                "ganz ohne Internet. Ein Reise-Router läuft an der "
                "Powerbank.\n\n"
                "  •  Ein Linux-Gerät.  Raspberry Pi oder Linux-Laptop: "
                "hostapd braucht keine Vorverbindung. Diese Sperre gibt es "
                "nur unter Windows.\n\n"
                "  •  Ein Netzwerkkabel in irgendetwas, das Link gibt — "
                "Switch, Router, zweiter Rechner. Danach diese Einrichtung "
                "erneut starten.\n\n"
                "Ein Handy-Hotspot hilft hier meist NICHT: Android verlangt "
                "dafür in der Regel eine bestehende Mobilfunk-Datenverbindung.\n\n"
                "OWLP läuft in jedem Fall vollständig. Nur das Aufspannen "
                "des WLANs übernimmt dann ein anderes Gerät.")
            return

        # Zeilenweise pruefen — nicht den ganzen String, weil andere Felder
        # (FIPS 140, 802.11w, Wireless Display) ebenfalls ": ja" enthalten
        # und sonst einen False-Positive ausloesen wuerden.
        unterstuetzt = False
        try:
            info = subprocess.run(
                ["netsh", "wlan", "show", "drivers"],
                capture_output=True, text=True, timeout=10)
            for line in info.stdout.splitlines():
                ll = line.strip().lower()
                if "hosted network supported" in ll or "gehostete netzwerke" in ll:
                    unterstuetzt = ": yes" in ll or ": ja" in ll
                    break
        except Exception:
            pass

        if unterstuetzt:
            # Rueckgabewerte AUSWERTEN und den Zustand danach nachlesen.
            #
            # Bis 05.08.2026 liefen beide netsh-Aufrufe ins Blaue und danach
            # stand unbedingt ein gruener Haken da. `netsh wlan start
            # hostednetwork` scheitert auf modernem Windows aber regelmaessig:
            # Die Schnittstelle ist veraltet, viele Treiber melden
            # Unterstuetzung und starten trotzdem nicht. Ohne
            # Administratorrechte scheitert schon `set hostednetwork`.
            #
            # In beiden Faellen las der Betreiber "✅ aktiv" und hatte kein
            # Netz — in einer Krise die teuerste Art von Fehlmeldung.
            fehler = None
            try:
                r1 = subprocess.run(
                    ["netsh", "wlan", "set", "hostednetwork",
                     "mode=allow", f"ssid={ssid}", "key=owlp-netz"],
                    capture_output=True, text=True, timeout=10)
                if r1.returncode != 0:
                    fehler = (r1.stdout or r1.stderr or "").strip()[:140]
                else:
                    r2 = subprocess.run(
                        ["netsh", "wlan", "start", "hostednetwork"],
                        capture_output=True, text=True, timeout=10)
                    if r2.returncode != 0:
                        fehler = (r2.stdout or r2.stderr or "").strip()[:140]
            except Exception as e:
                fehler = str(e)

            if fehler is None and self._hostednetwork_laeuft():
                self._status(f"✅ WLAN-Hotspot '{ssid}' aktiv (netsh) — "
                             f"bestehende WLAN-Verbindung bleibt erhalten")
                return

            grund = fehler or "netsh meldet den Hotspot als nicht gestartet"
            self._status(f"⚠️  netsh-Hotspot nicht gestartet: {grund} — "
                         f"versuche den Weg ueber die Windows-Einstellungen")
            # Kein return: Der Weg unten (Mobiler Hotspot) funktioniert auf
            # modernem Windows meist auch dann, wenn netsh versagt. Genau so
            # laesst sich ein Laptop als WLAN-Verlaengerung nutzen — am
            # 05.08.2026 mit einer FritzBox, einem Galaxy S10 und diesem
            # Laptop praktisch nachvollzogen.

        # Fallback: WinRT Mobile Hotspot via hotspot.ps1
        # Nutzt Ethernet-Adapter als Quelle — funktioniert ohne Internet,
        # ohne VPN, auf jedem Windows-Geraet mit Ethernet-Port.
        ps_script = Path(__file__).parent.parent / "web" / "hotspot.ps1"
        if ps_script.exists():
            try:
                subprocess.Popen(
                    ["powershell", "-ExecutionPolicy", "Bypass",
                     "-Command",
                     f"Start-Process powershell '-ExecutionPolicy Bypass -File \"{ps_script}\"' -Verb RunAs"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                # KEIN Haken: Hier ist nur ein Fenster aufgegangen. Ob der
                # Hotspot laeuft, entscheidet sich erst, wenn der Betreiber
                # die UAC-Abfrage bestaetigt — und wenn er sie ablehnt,
                # passiert gar nichts. Ein ✅ waere an dieser Stelle geraten.
                self._status("⏳ Hotspot-Skript gestartet — bitte die "
                             "Windows-Abfrage bestätigen. Danach im "
                             "Netzwerk-Symbol prüfen, ob "
                             f"'{ssid}' erscheint.")
            except Exception as e:
                self._status(f"⚠️  Hotspot-Skript nicht gestartet: {e}")
        else:
            try:
                subprocess.Popen(["explorer.exe", "ms-settings:network-mobilehotspot"])
            except Exception:
                pass
            messagebox.showinfo(
                "WLAN-Hotspot einrichten",
                f"Dein WLAN-Adapter unterstützt keinen automatischen Hotspot.\n\n"
                f"Bitte in Windows-Einstellungen:\n"
                f"  1.  Hotspot-Name auf  '{ssid}'  setzen\n"
                f"  2.  Passwort:  owlp-netz\n"
                f"  3.  Mobiler Hotspot einschalten\n\n"
                f"Die bestehende WLAN-Verbindung bleibt dabei erhalten.")
            self._status(f"⏳ Bitte Mobile Hotspot in Windows-Einstellungen aktivieren")

    def _hotspot_macos_anleitung(self, ssid):
        """macOS: Apple sperrt automatischen Zugriff — Anleitung anzeigen."""
        messagebox.showinfo(
            "WLAN-Hotspot einrichten (einmalig)",
            f"Apple erlaubt keinen automatischen Hotspot per Skript.\n\n"
            f"Bitte einmalig manuell einrichten — dauert 30 Sekunden:\n\n"
            f"  1.  Systemeinstellungen → Allgemein → Teilen\n"
            f"  2.  'Internetfreigabe' aktivieren\n"
            f"  3.  Von: Ethernet   Über: WLAN\n"
            f"  4.  WLAN-Optionen: Name '{ssid}'\n\n"
            f"Danach startet der Hotspot bei jedem Neustart automatisch.")

    def _starte_von(self, start_script):
        start_script = Path(start_script)
        if start_script.exists():
            subprocess.Popen([sys.executable, str(start_script)],
                             cwd=str(start_script.parent.parent))
        else:
            messagebox.showinfo("Fertig",
                                "Einrichtung abgeschlossen!\n\n"
                                "start.py wurde nicht gefunden — bitte START "
                                "manuell ausführen um Ilija zu starten.")
        self.root.destroy()

    def _herunterladen_und_einrichten(self):
        """Fall 2: Passwort validieren, dann Downloads starten."""
        if self.download_laeuft:
            return
        pw = self._passwort_validieren()
        if not pw:
            return
        self.download_laeuft = True
        threading.Thread(target=self._download_thread, args=(pw,),
                         daemon=True).start()

    def _wissen_ziel(self):
        """Der gewaehlte Wissens-Ordner, sonst der Standard auf dem Stick."""
        roh = getattr(self, "wissen_ziel_var", None)
        pfad = Path(roh.get().strip()) if roh and roh.get().strip() else WISSEN_DIR
        return pfad

    def _wissen_ordner_waehlen(self):
        from tkinter import filedialog
        pfad = filedialog.askdirectory(
            title="Ordner für die Wikipedia-Archive wählen",
            initialdir=str(self._wissen_ziel()))
        if pfad:
            self.wissen_ziel_var.set(str(Path(pfad)))
            self._wissen_platz_anzeigen()

    def _wissen_platz_anzeigen(self):
        """Zeigt den freien Platz am gewaehlten Ort — VOR dem Download.

        Ohne diese Anzeige waehlt jemand die 52-GB-Fassung, wartet Stunden
        und erfaehrt erst dann, dass es nie gepasst haette.
        """
        ziel = self._wissen_ziel()
        # Auf den naechsten existierenden Ordner hochlaufen: Ein noch nicht
        # angelegtes Ziel hat noch keine Belegungsdaten.
        pruef = ziel
        while not pruef.exists() and pruef.parent != pruef:
            pruef = pruef.parent
        try:
            frei = shutil.disk_usage(str(pruef)).free / 1024 ** 3
            text = f"Frei an diesem Ort: {frei:.1f} GB"
            farbe = "#9c9184"
            wahl = getattr(self, "archiv_var", None)
            info = ARCHIVE.get(wahl.get()) if wahl else None
            if info:
                noetig = info["groesse"] + ARCHIVE_MEDIZIN["groesse"] + 2.0
                text += f"  ·  benötigt: {noetig:.1f} GB"
                if frei < noetig:
                    text += "  ·  REICHT NICHT"
                    farbe = "#c68a42"
            self.wissen_platz_label.configure(text=text, fg=farbe)
        except Exception as e:
            self.wissen_platz_label.configure(
                text=f"Freier Platz nicht ermittelbar: {e}", fg="#c68a42")

    def _download_thread(self, pw):
        import urllib.request
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            MODELLE_DIR.mkdir(parents=True, exist_ok=True)
            # Archive landen im gewaehlten Ordner, nicht zwangslaeufig auf
            # dem Stick — ein 52-GB-Archiv passt dort nicht.
            wissen_ziel = self._wissen_ziel()
            wissen_ziel.mkdir(parents=True, exist_ok=True)

            with open(HASH_FILE, "w") as f:
                json.dump(passwort_hashen(pw), f)
            _nur_fuer_mich(HASH_FILE)

            modell_info = MODELLE.get(getattr(self, "modell_var",
                                              tk.StringVar()).get(),
                                      list(MODELLE.values())[0])
            # KEIN_ARCHIV ist eine gueltige Wahl (nur Medizin-Archiv). Ohne
            # diese Abfrage wuerde der .get()-Rueckfall stillschweigend die
            # 14-GB-Wikipedia laden, obwohl der Nutzer sie abgewaehlt hat.
            archiv_wahl = getattr(self, "archiv_var", tk.StringVar()).get()
            archiv_info = (None if archiv_wahl == KEIN_ARCHIV
                           else ARCHIVE.get(archiv_wahl, list(ARCHIVE.values())[0]))

            downloads = []
            mp = MODELLE_DIR / modell_info["datei"]
            if not mp.exists():
                downloads.append({"url": modell_info["url"], "art": "datei",
                                  "ziel": mp, "groesse": modell_info["groesse"],
                                  "name": "Modell"})
            # Nachsehen, welche Fassung heute wirklich auf dem Spiegel liegt —
            # der Katalog nennt ein festes Datum, und das veraltet.
            archiv_url = archiv_datei_neu = None
            if archiv_info:
                self._status("Suche aktuelle Archiv-Fassung…")
                archiv_url, archiv_datei_neu = aktuelle_archiv_url(
                    archiv_info["url"], archiv_info["datei"])
                if archiv_datei_neu != archiv_info["datei"]:
                    self._status(f"Neuere Fassung gefunden: {archiv_datei_neu}")
                ap = wissen_ziel / archiv_datei_neu
                if not ap.exists():
                    downloads.append({"url": archiv_url, "art": "datei",
                                      "ziel": ap, "groesse": archiv_info["groesse"],
                                      "name": "Wikipedia"})
            med_url, med_datei = aktuelle_archiv_url(
                ARCHIVE_MEDIZIN["url"], ARCHIVE_MEDIZIN["datei"])
            if getattr(self, "medizin_var", tk.BooleanVar()).get():
                mp2 = wissen_ziel / med_datei
                if not mp2.exists():
                    downloads.append({"url": med_url, "art": "datei",
                                      "ziel": mp2, "groesse": ARCHIVE_MEDIZIN["groesse"],
                                      "name": "Medizin-Wikipedia"})
            # Fehlende Programme (llama.cpp/kiwix-tools) IMMER mit einplanen,
            # unabhaengig von der Modell-/Archiv-Auswahl -- keine eigene UI-
            # Auswahl noetig, da pro Plattform nur eine Variante existiert.
            for key, info in self.tools_fehlend.items():
                downloads.append({"url": info["url"], "art": info["format"],
                                  "ziel": TOOLS_DIR / info["ordner"],
                                  "groesse": info["groesse"],
                                  "name": TOOL_NAMEN[key]})

            gesamt = sum(d["groesse"] for d in downloads)

            # Platz PRUEFEN, bevor irgendetwas geladen wird.
            #
            # Bisher gab es diese Pruefung nicht. Bei 14 GB ging das meist
            # gut; seit die Bildfassung (52 GB) waehlbar ist, hiesse "kein
            # Platz" sonst: Der Nutzer wartet stundenlang, und der Download
            # stirbt bei 90 Prozent an einer vollen Platte. Frueh und
            # verstaendlich scheitern ist besser als spaet und teuer.
            #
            # 2 GB Reserve, weil beim Entpacken der Werkzeuge kurzzeitig
            # beide Fassungen nebeneinander liegen und ein randvolles
            # Dateisystem auch sonst nichts Gutes tut.
            # Am ZIELORT der Archive messen, nicht am Stick — sie machen den
            # Loewenanteil aus und liegen moeglicherweise ganz woanders.
            frei_gb = shutil.disk_usage(str(wissen_ziel)).free / 1024 ** 3
            noetig_gb = gesamt + 2.0
            if frei_gb < noetig_gb:
                raise IOError(
                    f"Zu wenig Speicherplatz: {frei_gb:.1f} GB frei, "
                    f"benoetigt werden {noetig_gb:.1f} GB "
                    f"({gesamt:.1f} GB Download + 2 GB Reserve).\n"
                    f"Waehle ein kleineres Archiv oder einen groesseren "
                    f"Datentraeger.")

            geladen_gb = 0
            TOOLS_DIR.mkdir(parents=True, exist_ok=True)
            for d in downloads:
                gb = d["groesse"]
                groesse_text = f"{gb*1024:.0f} MB" if gb < 1 else f"{gb:.1f} GB"
                self._status(f"Lade {d['name']} ({groesse_text})...")
                if d["art"] == "datei":
                    tmp = Path(str(d["ziel"]) + ".tmp")
                else:
                    endung = "zip" if d["art"] == "zip" else "tar.gz"
                    tmp = TOOLS_DIR / f"{d['ziel'].name}.{endung}.tmp"
                erwartet_sha = d.get("sha256", "")
                hasher = hashlib.sha256() if erwartet_sha else None
                with urllib.request.urlopen(d["url"], timeout=30) as resp:
                    total = int(resp.headers.get("Content-Length", 0))
                    done = 0
                    with open(tmp, "wb") as f:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            if hasher:
                                hasher.update(chunk)
                            done += len(chunk)
                            if total:
                                basis = geladen_gb / gesamt if gesamt else 0
                                eigen = (gb / gesamt) * (done / total) if gesamt else done / total
                                pct = (basis + eigen) * 100
                                mb = done / 1024 / 1024
                                self.root.after(0, lambda p=pct, m=mb, n=d["name"]:
                                                self._update_progress(p, n, m))
                # Vollstaendigkeit pruefen, BEVOR die Datei ihren richtigen
                # Namen bekommt.
                #
                # resp.read() liefert bei einer abgebrochenen Verbindung einen
                # leeren Block — nicht unterscheidbar vom regulaeren Dateiende.
                # Ohne diesen Vergleich wurde eine bei 3,8 von 4 GB
                # abgerissene Datei umbenannt und galt als installiert; der
                # Fehler fiel erst beim *Start* auf, wenn llama.cpp sie nicht
                # laden kann — moeglicherweise im Ernstfall.
                if total and done != total:
                    tmp.unlink(missing_ok=True)
                    raise IOError(
                        f"{d['name']}: Download unvollstaendig "
                        f"({done / 1048576:.0f} von {total / 1048576:.0f} MB). "
                        f"Verbindung pruefen und SETUP erneut starten.")
                if erwartet_sha and hasher.hexdigest().lower() != erwartet_sha.lower():
                    tmp.unlink(missing_ok=True)
                    raise IOError(
                        f"{d['name']}: Pruefsumme stimmt nicht. Datei verworfen.")

                if d["art"] == "datei":
                    tmp.replace(d["ziel"])
                else:
                    self._status(f"Entpacke {d['name']}...")
                    self._entpacke_tool(tmp, d["art"], d["ziel"])
                    tmp.unlink()
                geladen_gb += gb

            modus = getattr(self, "netz_modus_var", tk.StringVar(value="router")).get()
            cfg = {
                "netz_modus":   modus,
                "modell_datei": modell_info["datei"],
                "session_minuten": 15,
            }
            # Ohne allgemeines Archiv bleibt der Schluessel weg — start.py
            # wertet das als "kein Archiv gewaehlt" und startet kiwix auf
            # Port 8081 gar nicht erst.
            #
            # Eingetragen wird der TATSAECHLICH geladene Dateiname, nicht der
            # aus dem Katalog: Wenn der Spiegel inzwischen eine neuere Fassung
            # fuehrt, heisst die Datei anders. Stuende hier der Katalogname,
            # suchte start.py beim naechsten Start eine Datei, die es nicht
            # gibt — und meldete "Archiv nicht gefunden", obwohl es danebenliegt.
            if archiv_info:
                cfg["archiv_datei"] = archiv_datei_neu or archiv_info["datei"]
            if getattr(self, "medizin_var", tk.BooleanVar()).get():
                cfg["archiv_medizin_datei"] = med_datei
            # Nur eintragen, wenn er vom Standard abweicht: Eine
            # Konfiguration ohne diesen Schluessel bleibt auf jedem Rechner
            # gueltig, eine mit fest eingetragenem Stick-Pfad nicht mehr,
            # sobald der Stick einen anderen Laufwerksbuchstaben bekommt.
            if wissen_ziel.resolve() != WISSEN_DIR.resolve():
                cfg["wissen_pfad"] = str(wissen_ziel)
            if modus == "router":
                cfg["server_ip"] = _get_local_ip()
                pw_wlan = getattr(self, "wlan_passwort_var", tk.StringVar()).get().strip()
                if pw_wlan:
                    cfg["wlan_passwort"] = pw_wlan
            else:
                cfg["wlan_name"]  = (getattr(self, "wlan_var",
                                             tk.StringVar(value=WLAN_STANDARD)).get()
                                     or WLAN_STANDARD)
                cfg["hotspot_ip"] = hotspot_adresse()
            cfg["audio_bruecke"] = getattr(self, "audio_var", tk.BooleanVar()).get()
            geraet = getattr(self, "audio_geraet_var", tk.StringVar()).get().strip()
            if geraet:
                cfg["audio_geraet"] = geraet
            # Regionsfilter für die Meshtastic-MQTT-Brücke (siehe
            # _zeige_mqtt_region()).
            cfg["mqtt_region"] = self._mqtt_region_wert()
            cfg["mqtt_rate_limit"] = self._mqtt_rate_wert()
            cfg["subnetz_praefix"] = getattr(self, "subnetz_var", tk.IntVar(value=24)).get()
            CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
            _nur_fuer_mich(CONFIG_FILE)

            # Hotspot einrichten (plattformabhaengig, einmalig)
            self.root.after(0, self._richte_hotspot_ein)

            self.root.after(0, lambda: self.progress.configure(value=100))
            self._status("✅ Fertig! Ilija startet...")
            # Wie bei Fall 1: direkt starten statt nur eine Anleitung zu
            # zeigen -- siehe _ilija_starten_und_schliessen().
            self.root.after(600, self._ilija_starten_und_schliessen)
        except Exception as e:
            self._status(f"❌ Fehler: {e}")
            self.download_laeuft = False

    def _entpacke_tool(self, archiv_pfad, format_, zielordner):
        """Entpackt ein heruntergeladenes Tool-Archiv nach zielordner.

        Windows-Zips von llama.cpp/kiwix-tools sind flach (Programme direkt
        im Archiv-Wurzelverzeichnis). Die Linux-tar.gz-Releases haben dagegen
        genau einen Wurzelordner (z.B. "llama-b10068/"), dessen INHALT eine
        Ebene hoeher gehoert -- start.py erwartet z.B.
        tools/llama-linux-arm64/llama-server, nicht
        tools/llama-linux-arm64/llama-b10068/llama-server.
        """
        zielordner.mkdir(parents=True, exist_ok=True)

        def _sicher(name: str) -> bool:
            """Bleibt dieser Archiveintrag innerhalb des Zielordners?

            extractall() ohne Pruefung schreibt einen Eintrag namens
            '../../etc/cron.d/x' genau dorthin (Zip-Slip). Die Archive kommen
            zwar von festen HTTPS-Adressen, aber genau dieselbe Vertrauens-
            kette hat schon bei den Pruefsummen gefehlt — beides gehoert
            zusammen abgesichert.

            Bewusst NICHT ueber Path.is_absolute(): Das ist
            plattformabhaengig. Unter Windows gilt '/etc/shadow' als
            *relativ* (kein Laufwerksbuchstabe) — die Pruefung haette auf
            dem Pi gegriffen und beim Entwickeln durchgelassen. Archivpfade
            sind immer POSIX-artig, also werden sie auch so beurteilt.
            """
            n = name.replace("\\", "/")
            if not n or n.startswith("/"):
                return False
            if len(n) > 1 and n[1] == ":":        # C:\... unter Windows
                return False
            return ".." not in n.split("/")

        if format_ == "zip":
            with zipfile.ZipFile(archiv_pfad) as z:
                eintraege = [n for n in z.namelist() if _sicher(n)]
                verworfen = len(z.namelist()) - len(eintraege)
                if verworfen:
                    raise IOError(f"Archiv enthaelt {verworfen} Eintrag/Eintraege "
                                  f"ausserhalb des Zielordners — abgebrochen.")
                z.extractall(zielordner, members=eintraege)
            return

        with tempfile.TemporaryDirectory() as tmp_extract_str:
            tmp_extract = Path(tmp_extract_str)
            with tarfile.open(archiv_pfad) as t:
                mitglieder = []
                for m in t.getmembers():
                    if not _sicher(m.name):
                        raise IOError("Archiv enthaelt Eintrag ausserhalb des "
                                      "Zielordners — abgebrochen.")
                    # Symlinks und Hardlinks koennen aus dem Ordner
                    # herauszeigen; wenige Zeilen weiter wird mit rmtree
                    # geloescht, wenn das Ziel existiert.
                    if m.issym() or m.islnk():
                        if not _sicher(m.linkname):
                            raise IOError("Archiv enthaelt Verweis nach "
                                          "ausserhalb — abgebrochen.")
                    mitglieder.append(m)
                t.extractall(tmp_extract, members=mitglieder)
            wurzel = list(tmp_extract.iterdir())
            quelle = wurzel[0] if len(wurzel) == 1 and wurzel[0].is_dir() else tmp_extract
            for eintrag in quelle.iterdir():
                ziel_pfad = zielordner / eintrag.name
                if ziel_pfad.exists():
                    if ziel_pfad.is_dir():
                        shutil.rmtree(ziel_pfad)
                    else:
                        ziel_pfad.unlink()
                shutil.move(str(eintrag), str(ziel_pfad))

    def _update_progress(self, pct, name, mb):
        self.progress.configure(value=pct)
        self.status_label.configure(
            text=f"{name}: {mb:.0f} MB  ({pct:.0f}%)")

    def _status(self, text):
        self.root.after(0, lambda: self.status_label.configure(text=text))


if __name__ == "__main__":
    reset = "--reset-password" in sys.argv
    SetupGUI(reset_password_only=reset)
