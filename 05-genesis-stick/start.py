#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
Ilija START — Startet alle Dienste ohne Internet.
Wird beim Einstecken des Sticks automatisch ausgeführt.
"""

import os
import sys
import json
import time
import platform
import subprocess
import webbrowser
import threading
import tkinter as tk
from tkinter import ttk
from pathlib import Path

STICK_ROOT = Path(__file__).parent.parent
# Vendored-Bibliotheken (qrcode) — kein pip, kein Internet nötig
sys.path.insert(0, str(STICK_ROOT / "tools" / "vendored"))
CONFIG_FILE = STICK_ROOT / "config" / "ilija.json"
MODELLE_DIR = STICK_ROOT / "modelle"
WISSEN_DIR = STICK_ROOT / "wissen"

# Mindesttiefe eines Wikipedia-Archivs, gemessen am Artikel "Erste Hilfe".
# Darunter enthaelt das Archiv nur Artikel-Einleitungen — es beantwortet
# "was ist das", aber nicht "was tue ich jetzt". Genau der Teil, der in
# einer Krise zaehlt, fehlt dort. Siehe CLAUDE.md Nr. 17.
ARCHIV_MIN_ZEICHEN = 5000
WEB_DIR = STICK_ROOT / "web"
TOOLS_DIR = STICK_ROOT / "tools"

IS_WIN  = platform.system() == "Windows"
IS_MAC  = platform.system() == "Darwin"
IS_ARM  = platform.machine().lower() in ("aarch64", "armv7l", "arm64")

LLAMA_BIN = {
    "win":       TOOLS_DIR / "llama-win"        / "llama-server.exe",
    "macos_arm": TOOLS_DIR / "llama-macos-arm64"/ "llama-server",
    "macos_x64": TOOLS_DIR / "llama-macos-x64"  / "llama-server",
    "linux_arm": TOOLS_DIR / "llama-linux-arm64" / "llama-server",
    "linux_x64": TOOLS_DIR / "llama-linux-x64"  / "llama-server",
}
KIWIX_BIN = {
    "win":       TOOLS_DIR / "kiwix-win"        / "kiwix-serve.exe",
    "macos_arm": TOOLS_DIR / "kiwix-macos-arm64"/ "kiwix-serve",
    "macos_x64": TOOLS_DIR / "kiwix-macos-x64"  / "kiwix-serve",
    # Getrennt nach Architektur wie LLAMA_BIN -- ein einzelner "linux"-
    # Schluessel wuerde auf ARM64-Hardware (Raspberry Pi) den x86_64-Build
    # ueberschreiben/verwenden und mit "exec format error" scheitern.
    "linux_arm": TOOLS_DIR / "kiwix-linux-arm64" / "kiwix-serve",
    "linux_x64": TOOLS_DIR / "kiwix-linux-x64"  / "kiwix-serve",
}


def get_plattform():
    if IS_WIN:
        return "win"
    if IS_MAC:
        return "macos_arm" if IS_ARM else "macos_x64"
    if IS_ARM:
        return "linux_arm"
    return "linux_x64"


def aktuelles_wlan():
    """Aktuell verbundenen WLAN-Namen (SSID) ermitteln — nur zur Anzeige.
    Schlägt es fehl, wird "" zurückgegeben und ein generischer Hinweis gezeigt."""
    import subprocess as sp

    def _run(*cmd):
        return sp.check_output(
            list(cmd), encoding="utf-8", errors="ignore",
            stderr=sp.DEVNULL, timeout=3,
            **({"creationflags": 0x08000000} if IS_WIN else {}),
        )

    try:
        if IS_WIN:
            out = _run("netsh", "wlan", "show", "interfaces")
            for zeile in out.splitlines():
                if "SSID" in zeile and "BSSID" not in zeile:
                    return zeile.split(":", 1)[-1].strip()

        elif IS_MAC:
            # networksetup: in allen macOS-Versionen vorhanden
            for iface in ("en0", "en1"):
                try:
                    out = _run("networksetup", "-getairportnetwork", iface)
                    # Ausgabe: "Current Wi-Fi Network: MyHome"
                    if ":" in out and "not associated" not in out.lower():
                        return out.split(":", 1)[-1].strip()
                except Exception:
                    continue

        else:
            # Linux / Raspberry Pi — mehrere Fallbacks
            # 1. nmcli (NetworkManager, auf Desktop-Linux und Raspberry Pi OS üblich)
            try:
                out = _run("nmcli", "-t", "-f", "active,ssid", "dev", "wifi")
                for zeile in out.splitlines():
                    if zeile.startswith("yes:"):
                        return zeile[4:].strip()
            except Exception:
                pass
            # 2. iwgetid (wireless-tools)
            try:
                return _run("iwgetid", "-r").strip()
            except Exception:
                pass
            # 3. iw (auf minimalen Systemen ohne NetworkManager)
            try:
                out = _run("iw", "dev")
                for zeile in out.splitlines():
                    if "ssid " in zeile.lower():
                        return zeile.split(None, 1)[-1].strip()
            except Exception:
                pass

    except Exception:
        pass
    return ""


def lokale_ip():
    """Im LAN erreichbare IP-Adresse dieses Geraets. Auf einem echten Pi im
    Access-Point-Modus (hostapd) ist das ueblicherweise 192.168.4.1 -- auf
    einem normalen PC/Laptop im Hausnetz ist es die tatsaechliche DHCP-
    Adresse, die von Geraet zu Geraet und Netz zu Netz unterschiedlich ist.
    Ein hart codiertes "192.168.4.1" waere hier schlicht falsch (genau das
    hat den Verbindungsaufbau in einem Windows-Test unnoetig verwirrend
    gemacht -- die Seite war unter der echten IP erreichbar, aber die
    Statuszeile zeigte eine andere, nicht existierende Adresse an)."""
    import socket
    # 1. Ueblicher Weg: Routing-Tabelle fragen. Es wird kein Paket gesendet,
    #    der Kernel waehlt nur die Quelladresse fuer dieses Ziel.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass

    # 2. Ohne Standardroute schlaegt Schritt 1 fehl — und genau das ist der
    #    Normalfall, fuer den dieses Projekt gebaut ist: ein Pi im eigenen
    #    Hotspot, ohne Internet, ohne Gateway. Frueher kam dann "localhost"
    #    heraus, und QR-Code wie Statuszeile nannten eine Adresse, unter der
    #    kein anderes Geraet den Stick erreicht.
    #
    #    Deshalb: die konfigurierte Hotspot-Adresse nehmen.
    try:
        cfg = lade_config() or {}
        fuer_hotspot = cfg.get("hotspot_ip") or cfg.get("server_ip")
        if fuer_hotspot:
            return str(fuer_hotspot)
    except Exception:
        pass

    # 3. Letzter Versuch: irgendeine nicht-lokale Adresse dieses Rechners.
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            adr = info[4][0]
            if adr and not adr.startswith("127."):
                return adr
    except Exception:
        pass

    return "localhost"


def lade_config():
    if not CONFIG_FILE.exists():
        return None
    with open(CONFIG_FILE) as f:
        return json.load(f)


def aktualisiere_dnsmasq(cfg: dict):
    """Schreibt dnsmasq-Konfiguration basierend auf ilija.json.

    Nur im Hotspot-Modus relevant. Gibt einen Fehlertext zurueck, wenn es
    nicht geklappt hat — "" bedeutet Erfolg oder "nicht zustaendig".

    Frueher schluckte diese Funktion jeden Fehler (`except: pass`) mit der
    Begruendung "kein Root, kein dnsmasq — ignorieren". Im Hotspot-Modus ist
    das aber kein Randfall: Ohne dnsmasq gibt es kein DHCP, und ohne DHCP
    bekommt kein einziges Geraet eine Adresse. Der Stick laeuft dann
    tadellos und ist fuer niemanden erreichbar — der Fehlermodus, den dieses
    Projekt am wenigsten gebrauchen kann.
    """
    if not cfg or cfg.get("netz_modus") != "hotspot":
        return ""

    # dnsmasq ist ein LINUX-Mechanismus. Windows bringt beim mobilen
    # Hotspot sein eigenes DHCP mit (Internetverbindungsfreigabe,
    # 192.168.137.x), macOS ebenso bei "Internetfreigabe". Dort ist
    # dnsmasq nicht kaputt, sondern nicht zustaendig.
    #
    # Bis 11.08.2026 lief diese Funktion trotzdem los, scheiterte an
    # "systemctl nicht gefunden" und liess start.py die gesamte
    # Konfiguration mit einem roten Kreuz melden — auf einem System, auf
    # dem alle neun Dienste sauber hochkamen und die Oberflaeche unter
    # der angezeigten IP erreichbar war. Beim ersten echten Start
    # aufgefallen; syntaktisch war daran nie etwas auszusetzen.
    #
    # Eine Anzeige, die Fehler meldet, wo keine sind, ist genauso
    # schaedlich wie eine, die Erfolg meldet, wo keiner ist: Man lernt,
    # sie zu ignorieren.
    if platform.system() != "Linux":
        return ""

    import ipaddress
    # Vorgabe plattformabhaengig: Windows vergibt fuer den mobilen Hotspot
    # fest 192.168.137.1 (Internetverbindungsfreigabe), Linux/nmcli dagegen
    # 192.168.44.1. Ein fester Wert waere auf der jeweils anderen Plattform
    # eine Adresse, die es im Hotspot-Netz nicht gibt — und genau die landet
    # dann in Statuszeile und QR-Code. Am 05.08.2026 am laufenden
    # Windows-Hotspot nachgemessen: Rechner 192.168.137.1, verbundenes Handy
    # 192.168.137.247, waehrend die Konfiguration 192.168.44.1 sagte.
    # Siehe SETUP.py, hotspot_adresse().
    server_ip = cfg.get("hotspot_ip") or (
        "192.168.137.1" if platform.system() == "Windows" else "192.168.44.1")
    praefix   = int(cfg.get("subnetz_praefix", 24))
    try:
        netz  = ipaddress.IPv4Network(f"{server_ip}/{praefix}", strict=False)
        hosts = list(netz.hosts())
        start, ende, maske = str(hosts[1]), str(hosts[-1]), str(netz.netmask)
        config = (
            "# OWLP dnsmasq — automatisch generiert von start.py\n"
            "interface=wlan0\n"
            f"dhcp-range={start},{ende},{maske},24h\n"
            f"address=/owlp.local/{server_ip}\n"
        )
        from pathlib import Path as _P
        _P("/etc/dnsmasq.d").mkdir(parents=True, exist_ok=True)
        _P("/etc/dnsmasq.d/owlp.conf").write_text(config)
        r = subprocess.run(["systemctl", "restart", "dnsmasq"],
                           capture_output=True, timeout=10)
        if r.returncode != 0:
            meldung = (r.stderr or b"").decode("utf-8", "ignore").strip()
            return f"dnsmasq startet nicht ({meldung or 'Code %d' % r.returncode})"
        return ""
    except PermissionError:
        return ("keine Rechte fuer /etc/dnsmasq.d — als root starten, "
                "sonst bekommt kein Geraet eine Adresse")
    except FileNotFoundError:
        return "dnsmasq/systemctl nicht gefunden — DHCP fehlt im Hotspot-Modus"
    except Exception as e:
        return f"dnsmasq: {type(e).__name__}: {e}"


class StarterGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Eulennetzwerk — Start")
        self.root.resizable(False, True)
        self.root.configure(bg="#17150f")

        self.prozesse = []
        # Prozess → Name der Zeile in der Oberflaeche. Grundlage fuer
        # _ueberwache_dienste(): Ein Dienst, der spaeter stirbt, soll seinen
        # gruenen Haken verlieren.
        self._dienste = {}
        self.cfg = lade_config()

        self._baue_gui()
        threading.Thread(target=self._starten, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self._beenden)
        self.root.mainloop()

    def _baue_gui(self):
        # Scrollbares Hauptfenster
        container = tk.Frame(self.root, bg="#17150f")
        container.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(container, bg="#17150f",
                                 highlightthickness=0, width=460)
        sb = tk.Scrollbar(container, orient="vertical",
                          command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self._scroll_frame = tk.Frame(self._canvas, bg="#17150f")
        self._scroll_win = self._canvas.create_window(
            (0, 0), window=self._scroll_frame, anchor="nw")

        self._scroll_frame.bind("<Configure>", self._on_frame_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._canvas.bind_all("<MouseWheel>",
            lambda e: self._canvas.yview_scroll(-1*(e.delta//120), "units"))

        inner = self._scroll_frame

        tk.Label(inner, text="🦉 Eulennetzwerk startet...",
                 font=("Segoe UI", 18, "bold"),
                 bg="#17150f", fg="#c68a42").pack(pady=(25, 5))

        self.checks = {}
        for key, text in [
            ("config", "Konfiguration"),
            ("modell", "KI-Modell"),
            ("kiwix", "Wikipedia-Archiv"),
            ("kiwix_med", "Medizin-Wikipedia"),
            ("kiwix_user", "Eigenes Wissen (ungeprüft)"),
            ("owlp", "OWLP-Netz"),
            ("web", "Web-Interface"),
            ("audio",     "Audio-Brücke"),
            ("discovery", "Stick-Discovery"),
            ("transport", "Transport-Stack"),
        ]:
            f = tk.Frame(inner, bg="#17150f")
            f.pack(fill="x", padx=40, pady=3)
            lbl = tk.Label(f, text="⏳", font=("Segoe UI", 12),
                           bg="#17150f", fg="#9c9184", width=3)
            lbl.pack(side="left")
            tk.Label(f, text=text, font=("Segoe UI", 11),
                     bg="#17150f", fg="#ece4d3").pack(side="left", padx=8)
            self.checks[key] = lbl

        self.status = tk.Label(inner, text="Bitte warten...",
                               font=("Segoe UI", 9),
                               bg="#17150f", fg="#9c9184")
        self.status.pack(pady=(15, 0))

        # Hinweis auf eine neuere Archiv-Fassung. Bleibt leer, solange es
        # nichts zu melden gibt — und das ist der Normalfall.
        self.update_hinweis = tk.Label(inner, text="", font=("Segoe UI", 9),
                                       bg="#17150f", fg="#5ba05b", cursor="hand2")
        self.update_hinweis.pack(pady=(4, 0))
        # Was der Klick tut, haengt vom Hinweis ab: Archiv -> SETUP,
        # neue Stick-Fassung -> Download-Seite im Browser.
        self._hinweis_aktion = self._setup_oeffnen
        self.update_hinweis.bind("<Button-1>", lambda e: self._hinweis_aktion())

        # Zweite Zeile fuer den Fassungs-Hinweis — er soll den Archiv-Hinweis
        # nicht verdraengen, beide koennen zugleich gelten.
        self.stick_hinweis = tk.Label(inner, text="", font=("Segoe UI", 9),
                                      bg="#17150f", fg="#c68a42", cursor="hand2")
        self.stick_hinweis.pack(pady=(3, 0))
        self._stick_url = None
        self.stick_hinweis.bind(
            "<Button-1>",
            lambda e: self._stick_url and webbrowser.open(self._stick_url))

        self.progress = ttk.Progressbar(inner, length=380, mode="indeterminate")
        self.progress.pack(pady=8)
        self.progress.start(12)

        self.btn_beenden = tk.Button(
            inner, text="Beenden", bg="#3a3529", fg="#ece4d3",
            relief="flat", padx=16, command=self._beenden)
        self.btn_beenden.pack(pady=10)

        # Fenstergröße: max. 85% der Bildschirmhöhe
        sh = self.root.winfo_screenheight()
        start_h = min(340, int(sh * 0.85))
        sw = self.root.winfo_screenwidth()
        x = (sw - 460) // 2
        y = max(10, (sh - start_h) // 2)
        self.root.geometry(f"460x{start_h}+{x}+{y}")

    def _on_frame_configure(self, _event=None):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self._canvas.itemconfig(self._scroll_win, width=event.width)

    def _check(self, key, ok, fehler=""):
        symbol = "✅" if ok else "❌"
        farbe = "#5ba05b" if ok else "#c1442a"
        self.root.after(0, lambda: self.checks[key].configure(
            text=symbol, fg=farbe))
        if not ok and fehler:
            self.root.after(0, lambda: self.status.configure(
                text=f"Fehler: {fehler}", fg="#c1442a"))

    def _status(self, text):
        self.root.after(0, lambda: self.status.configure(
            text=text, fg="#9c9184"))

    def _setup_oeffnen(self):
        """Oeffnet SETUP.py — dort sitzen Platzpruefung und Konfiguration.

        Bewusst NICHT direkt den Download starten: SETUP prueft vorher den
        freien Platz, kennt den gewaehlten Speicherort und schreibt die
        Konfiguration hinterher richtig. Ein Direktdownload von hier aus
        muesste all das noch einmal koennen.
        """
        setup = STICK_ROOT / "05-genesis-stick" / "SETUP.py"
        if not setup.exists():
            setup = Path(__file__).parent / "SETUP.py"
        try:
            subprocess.Popen([sys.executable, str(setup)])
        except Exception as e:
            self._status(f"SETUP konnte nicht geöffnet werden: {e}")

    def _pruefe_stick_update(self):
        """Sieht nach, ob es eine neuere Fassung des Sticks gibt.

        PRUEFT NUR. Es wird nichts geladen und nichts ersetzt — bei einem
        Treffer erscheint ein Hinweis, und ein Klick oeffnet die
        Download-Seite im Browser. Den Rest macht ein Mensch.

        Das ist Absicht, nicht Bequemlichkeit. Ein automatischer Updater
        waere der eine Mechanismus, der alle Sticks auf einmal umlegen kann:
        Wer den Kanal kontrolliert, kontrolliert jedes Geraet, das ihm
        vertraut. OWLP ist darauf gebaut, dass es diesen Punkt nicht gibt.
        Und "das Internet ist kurz wieder da" ist der schlechteste denkbare
        Moment, um laufende Software zu ersetzen.

        Noetig ist die Pruefung trotzdem: Ein Stick von vor drei Monaten hat
        weder Merkblatt noch Notfall-Zuordnung noch Herkunftskennzeichen.
        Das ist keine Kosmetik — bei "schlagader gerissen" war das der
        Unterschied zwischen Druckverband und "Druck vermeiden".

        Sollte hier je automatisch installiert werden, braucht es vorher
        SIGNATUREN (Ed25519 liegt in identity.js/nacl-fast.js schon bereit).
        Ohne die nicht.
        """
        import json as _json
        import urllib.request

        eigene = None
        datei = STICK_ROOT / "VERSION"
        try:
            eigene = datei.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        except Exception:
            return          # keine Versionsdatei — nichts zu vergleichen

        try:
            roh = urllib.request.urlopen(
                "https://innobytix-it.de/eulennetzwerk/version.json",
                timeout=8).read().decode("utf-8", "replace")
            d = _json.loads(roh)
        except Exception:
            return          # offline — der Normalfall, lautlos

        neu = str(d.get("version", "")).strip()
        # Datumsstempel "JJJJ-MM-TT": Zeichenvergleich reicht und ist
        # robuster als ein Parser, der an einer Tippfehler-Zeile scheitert.
        if not neu or neu <= eigene:
            return

        dringend = bool(d.get("dringend"))
        self._update_ziel = d.get(
            "download", "https://innobytix-it.de/eulennetzwerk/welcome.html")
        text = (f"⬆  Neuere Fassung des Sticks verfügbar ({eigene} → {neu})"
                + ("  ·  wichtig für Notfallantworten" if dringend else "")
                + "  — hier klicken")
        self.root.after(0, lambda: self.update_hinweis.configure(
            text=text, fg="#c1442a" if dringend else "#5ba05b"))

    def _pruefe_stick_update(self):
        """Sieht nach, ob es eine neuere Fassung des Sticks gibt.

        ZEIGT NUR AN. Es wird nichts geladen und nichts ersetzt — der Mensch
        entscheidet und packt selbst aus.

        Das ist Absicht, keine Bequemlichkeit: Ein automatischer Updater ist
        der eine Mechanismus, der alle Sticks auf einmal umlegen kann. OWLP
        ist darauf gebaut, dass niemand es abschalten kann; ein Update-Kanal
        wuerde genau das wieder einfuehren — wer ihn kontrolliert,
        kontrolliert jeden Stick, der ihm vertraut.
        Und der Zeitpunkt waere der schlechteste denkbare: "Das Internet ist
        kurz wieder da" ist kein guter Moment, laufende Software zu ersetzen.

        Noetig ist der Hinweis trotzdem. Ein Stick von vor drei Monaten hat
        weder Merkblatt noch Notfall-Zuordnung — und das ist kein Schoenheits-
        fehler: Bei "schlagader gerissen" war das der Unterschied zwischen
        "Druckverband" und "Druck vermeiden".

        Laeuft im eigenen Thread; ohne Internet passiert lautlos nichts.
        """
        import urllib.request

        datei = STICK_ROOT / "VERSION"
        try:
            hier = datei.read_text(encoding="utf-8").strip()
        except OSError:
            return                      # keine Kennung — nichts zu vergleichen
        if not hier:
            return

        try:
            roh = urllib.request.urlopen(
                "https://innobytix-it.de/eulennetzwerk/version.json",
                timeout=8).read().decode("utf-8", "replace")
            daten = json.loads(roh)
        except Exception:
            return                      # kein Internet — voellig in Ordnung

        dort = str(daten.get("version", "")).strip()
        if not dort or dort <= hier:
            return                      # aktuell oder neuer als der Server

        self._stick_url = daten.get(
            "download", "https://innobytix-it.de/eulennetzwerk/welcome.html")
        dringend = bool(daten.get("dringend"))
        text = (f"{'⚠' if dringend else '⬆'}  Neuere Fassung des Eulennetzwerks "
                f"verfügbar ({hier} → {dort}) — hier klicken")
        farbe = "#c1442a" if dringend else "#c68a42"
        self.root.after(0, lambda: self.stick_hinweis.configure(
            text=text, fg=farbe))

    def _pruefe_archiv_update(self, archiv_datei):
        """Sieht nach, ob es eine neuere Fassung des Archivs gibt.

        Laeuft in einem eigenen Thread und beeinflusst den Start in keinem
        Fall — OWLP muss ohne Internet vollstaendig hochkommen. Ohne
        Verbindung passiert hier lautlos gar nichts; das ist der Normalfall
        in genau den Lagen, fuer die das Programm gebaut ist.

        Verglichen wird der Datumsstempel im Dateinamen. Das ist bewusst
        eine Namensauswertung — sie fuehrt hoechstens zu einem
        ueberfluessigen Hinweis. Ob ein Archiv taugt, wird weiterhin
        gemessen (_archivtiefe), nie am Namen (CLAUDE.md Nr. 11).
        """
        import urllib.request
        import re as _re

        # Ein gekuerztes Archiv ist kein Fall fuer einen Datumsvergleich,
        # sondern immer ein Fall fuer den Hinweis: Es hat keine neuere
        # Fassung, es hat die falsche Fassung. Wer eines hat, braucht den
        # Hinweis am dringendsten — bei ihm sind die Notfallantworten
        # gesperrt.
        if "_all_mini_" in str(archiv_datei):
            self.root.after(0, lambda: self.update_hinweis.configure(
                text="⬆  Gekürztes Archiv — vollständige Fassung verfügbar. Hier klicken",
                fg="#c68a42"))
            return

        m = _re.search(r"(wikipedia_de_all_(?:nopic|maxi))_(\d{4}-\d{2})\.zim$",
                       str(archiv_datei))
        if not m:
            return
        familie, aktuell = m.group(1), m.group(2)
        try:
            html = urllib.request.urlopen(
                "https://download.kiwix.org/zim/wikipedia/",
                timeout=8).read().decode("utf-8", "replace")
        except Exception:
            return          # kein Internet — voellig in Ordnung
        daten = _re.findall(_re.escape(familie) + r"_(\d{4}-\d{2})\.zim", html)
        if not daten:
            return
        neuestes = max(daten)
        if neuestes <= aktuell:
            return
        self.root.after(0, lambda: self.update_hinweis.configure(
            text=f"⬆  Neue Fassung des Wiki-Archivs verfügbar "
                 f"({aktuell} → {neuestes}) — hier klicken",
            fg="#5ba05b"))

    def _archivtiefe(self, port, timeout=25):
        """Misst, ob ein kiwix-Archiv vollstaendige Artikel enthaelt.

        Gibt die Zeichenzahl des Artikels "Erste Hilfe" zurueck, oder None,
        wenn kiwix nicht rechtzeitig antwortet (dann wird nicht geurteilt —
        ein langsamer Start darf kein Archiv abwerten).

        Gemessen wird der INHALT, nicht der Dateiname. Ein Verbot von
        "_mini_" im Namen waere derselbe Fehler wie bei der 7B-Schwelle,
        die die Modellgroesse aus dem Dateinamen las (CLAUDE.md Nr. 11):
        eine Umbenennung haette sie ausgehebelt.

        Der Unterschied ist nicht knapp:
            wikipedia_de_all_mini    "Erste Hilfe" ~   600 Zeichen
            wikipedia_de_all_nopic   "Erste Hilfe" ~ 25800 Zeichen
        """
        import urllib.request
        import urllib.parse
        import re

        ende = time.time() + timeout
        while time.time() < ende:
            try:
                such = (f"http://127.0.0.1:{port}/search?"
                        f"pattern={urllib.parse.quote('Erste Hilfe')}&pageLength=3")
                html = urllib.request.urlopen(such, timeout=5).read().decode("utf-8", "replace")
                treffer = [h for h, _t in
                           re.findall(r'<a href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)
                           if "/content/" in h]
                if not treffer:
                    time.sleep(1)
                    continue
                url = f"http://127.0.0.1:{port}" + (treffer[0] if treffer[0].startswith("/")
                                                    else "/" + treffer[0])
                art = urllib.request.urlopen(url, timeout=10).read().decode("utf-8", "replace")
                absaetze = [re.sub(r"<[^>]+>", "", p).strip()
                            for p in re.findall(r"<p\b[^>]*>(.*?)</p>", art, re.S)]
                return len("\n\n".join(p for p in absaetze if len(p) > 30))
            except Exception:
                time.sleep(1)
        return None

    def _starten(self):
        """Auffangnetz um den gesamten Startvorgang.

        Der eigentliche Ablauf steht in _starten_ablauf(). Ohne diese Klammer
        beendete jede unerwartete Ausnahme — eine fehlende Datei, ein
        Rechteproblem beim chmod, ein Schluessel, den die Konfiguration nicht
        hat — still den Thread: Der Fortschrittsbalken drehte sich weiter,
        keine Meldung, kein Hinweis. Von "startet noch" nicht zu
        unterscheiden.

        Fuer ein Werkzeug, das Laien im Ernstfall bedienen, ist das der
        teuerste Fehlermodus ueberhaupt. Lieber eine haessliche Meldung als
        ein huebscher Balken, der nichts mehr bedeutet.
        """
        try:
            self._starten_ablauf()
        except Exception as e:
            import traceback
            spur = traceback.format_exc()
            print(spur, flush=True)          # fuer den, der die Konsole sieht
            try:
                (STICK_ROOT / "start_fehler.log").write_text(spur, encoding="utf-8")
            except Exception:
                pass
            self.root.after(0, lambda: self.progress.stop())
            self._status(f"Abbruch: {type(e).__name__}: {e}  "
                         f"(Einzelheiten in start_fehler.log)")
            self.root.after(0, lambda: self.status.configure(fg="#c1442a"))

    def _starten_ablauf(self):
        plattform = get_plattform()

        # 1. Konfiguration
        if not self.cfg:
            self._check("config", False, "Keine Konfiguration. Bitte SETUP ausführen.")
            return
        self._check("config", True)
        # Subnetz aus ilija.json anwenden. Schlaegt das im Hotspot-Modus
        # fehl, gibt es kein DHCP — der Stick liefe dann fuer niemanden.
        dnsmasq_fehler = aktualisiere_dnsmasq(self.cfg)
        if dnsmasq_fehler:
            self._check("config", False, dnsmasq_fehler)
        time.sleep(0.3)

        # 2. KI-Modell mit llama.cpp starten
        modell_pfad = MODELLE_DIR / self.cfg.get("modell_datei", "")
        if not modell_pfad.exists():
            self._check("modell", False, f"Modell nicht gefunden: {modell_pfad.name}")
        else:
            self._status(f"Lade {modell_pfad.name}...")
            llama_bin = LLAMA_BIN.get(plattform)
            if llama_bin and llama_bin.exists():
                if not IS_WIN:
                    llama_bin.chmod(0o755)
                p = subprocess.Popen([
                    str(llama_bin),
                    "--model", str(modell_pfad),
                    "--port", "8080",
                    "--host", "0.0.0.0",
                    "--ctx-size", "4096",
                    "--threads", "4",
                    "--log-disable",
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.prozesse.append(p)
                # Warten bis llama-server bereit ist — und das Ergebnis auch
                # auswerten. Frueher wurde nach der Schleife bedingungslos
                # _check("modell", True) gesetzt: Kam der Server nie hoch,
                # stand trotzdem ein gruener Haken da.
                import urllib.request
                bereit = False
                for _ in range(30):
                    if p.poll() is not None:
                        break          # Prozess ist gestorben, warten zwecklos
                    try:
                        urllib.request.urlopen(
                            "http://127.0.0.1:8080/health", timeout=1)
                        bereit = True
                        break
                    except Exception:
                        time.sleep(1)
                if bereit:
                    self._laeuft(p, "modell")
                elif p.poll() is not None:
                    self._check("modell", False,
                                f"llama-server sofort beendet (Code {p.returncode}) "
                                f"— Port 8080 belegt?")
                else:
                    self._check("modell", False,
                                "llama-server antwortet nach 30 s nicht")
            else:
                self._check("modell", False, "llama.cpp nicht gefunden")
        time.sleep(0.2)

        # Archive koennen woanders liegen als auf dem Stick — ein 52-GB-
        # Archiv passt dort nicht. SETUP.py schreibt "wissen_pfad" nur, wenn
        # er vom Standard abweicht; fehlt er, gilt der Ordner auf dem Stick.
        wissen_dir = Path(self.cfg.get("wissen_pfad") or WISSEN_DIR)

        # 3. Kiwix für Wikipedia starten
        archiv_datei = self.cfg.get("archiv_datei")
        if archiv_datei:
            archiv_pfad = wissen_dir / archiv_datei
            if not archiv_pfad.exists():
                # VOLLEN Pfad melden, nicht nur den Dateinamen. Seit die
                # Archive woanders liegen duerfen, ist der haeufigste Grund
                # eine nicht angesteckte externe Platte — und den erkennt
                # man nur am Pfad.
                hinweis = f"Archiv nicht gefunden: {archiv_pfad}"
                if not wissen_dir.exists():
                    hinweis += "  — Ordner nicht erreichbar (externe Platte angesteckt?)"
                self._check("kiwix", False, hinweis)
            else:
                kiwix_bin = KIWIX_BIN.get(plattform)
                if kiwix_bin and kiwix_bin.exists():
                    if not IS_WIN:
                        kiwix_bin.chmod(0o755)
                    p = subprocess.Popen([
                        str(kiwix_bin),
                        str(archiv_pfad),
                        "--port", "8081",
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._laeuft(p, "kiwix")
                    # Tiefe messen, sobald kiwix antwortet. Ein Archiv, das
                    # nur Einleitungen enthaelt, laeuft fehlerfrei und
                    # liefert Treffer — es liefert nur nicht die Massnahme.
                    tiefe = self._archivtiefe(8081)
                    if tiefe is not None and tiefe < ARCHIV_MIN_ZEICHEN:
                        self._check("kiwix", False,
                                    f"Nur Artikel-Einleitungen ({tiefe} statt >{ARCHIV_MIN_ZEICHEN} "
                                    f"Zeichen) — fuer Notfaelle unbrauchbar")
                    # Nebenher nach einer neueren Fassung sehen. Eigener
                    # Thread, damit der Start auch dann durchlaeuft, wenn
                    # die Verbindung haengt statt sauber zu scheitern.
                    threading.Thread(
                        target=self._pruefe_archiv_update,
                        args=(archiv_datei,), daemon=True).start()
                else:
                    self._check("kiwix", False, "kiwix-serve nicht gefunden")
        else:
            self._check("kiwix", True)  # Kein Archiv gewählt — OK
        time.sleep(0.2)

        # 3b. Medizin-Wikipedia auf Port 8082 (optional)
        archiv_medizin = self.cfg.get("archiv_medizin_datei")
        if archiv_medizin:
            med_pfad = wissen_dir / archiv_medizin
            if not med_pfad.exists():
                self._check("kiwix_med", False, f"Nicht gefunden: {med_pfad}")
            else:
                kiwix_bin = KIWIX_BIN.get(plattform)
                if kiwix_bin and kiwix_bin.exists():
                    if not IS_WIN:
                        kiwix_bin.chmod(0o755)
                    p = subprocess.Popen([
                        str(kiwix_bin),
                        str(med_pfad),
                        "--port", "8082",
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._laeuft(p, "kiwix_med")
                else:
                    self._check("kiwix_med", False, "kiwix-serve nicht gefunden")
        else:
            # Kein Medizin-Archiv konfiguriert — Zeile als "nicht vorhanden" ausblenden
            self.root.after(0, lambda: self.checks["kiwix_med"].configure(
                text="—", fg="#6e675c"))
        time.sleep(0.2)

        # 3c. Eigenes Wissen auf Port 8083 — NUR aus wissen/eigenes/
        #
        # Bis hierher gab es genau zwei Plaetze. Wer eine dritte .zim
        # hineinlegte, merkte nichts: Sie wurde stillschweigend ignoriert.
        # Damit war das Wissen auf das festgelegt, was ausgeliefert wurde —
        # ein Landwirt konnte kein Agrarwissen, ein Funker keine Technik
        # dazulegen.
        #
        # EIGENER ORDNER, nicht "alles Uebrige in wissen/".
        #
        # Die erste Fassung nahm jede .zim, die nicht konfiguriert war. Am
        # 11.08.2026 kam dabei heraus: Das stillgelegte mini-Archiv lag noch
        # im Ordner, wurde als "eigenes Wissen" eingestuft und lieferte
        # wieder Treffer — genau der Stummel-Bestand, den wir am Vortag
        # ausdruecklich verboten hatten (CLAUDE.md Nr. 17). Es kam durch die
        # Hintertuer zurueck, nur mit anderem Kennzeichen.
        #
        # Und "unbestaetigt" war dafuer doppelt falsch: Es ist
        # Wikipedia-Inhalt, kein Nutzerwissen.
        #
        # Deshalb muss der Nutzer es HINLEGEN, nicht bloss liegenlassen. Ein
        # ausrangiertes Archiv im Wissens-Ordner ist keine Entscheidung; eine
        # Datei in wissen/eigenes/ ist eine.
        #
        # Diese Archive gelten als UNGEPRUEFT und sind im Frontend eigens
        # gekennzeichnet. Sie sind ausdruecklich VOM NOTFALLPFAD
        # AUSGESCHLOSSEN (siehe NOTFALL_ZUORDNUNG in index.html): Im Notfall
        # hat niemand Zeit zu pruefen, wer einen Text geschrieben hat.
        eigenes_dir = wissen_dir / "eigenes"
        # Ordner samt Erklaerung anlegen, wenn er fehlt. Eine Moeglichkeit,
        # die niemand findet, ist keine.
        try:
            if wissen_dir.is_dir() and not eigenes_dir.exists():
                eigenes_dir.mkdir(parents=True, exist_ok=True)
                (eigenes_dir / "LIES_MICH.txt").write_text(
                    "Eigene Wissens-Archive\n"
                    "======================\n\n"
                    "Lege hier .zim-Dateien ab, die zusaetzlich durchsucht\n"
                    "werden sollen — zum Beispiel von library.kiwix.org:\n\n"
                    "  appropedia_en_all       Selbstbau, Wasser, Energie, Landwirtschaft\n"
                    "  wikibooks_de_all_nopic  Lehrbuecher und Anleitungen\n"
                    "  wikem_en_all_nopic      Notfallmedizin\n\n"
                    "Beim naechsten Start werden sie automatisch mitgeladen.\n\n"
                    "WICHTIG\n"
                    "-------\n"
                    "Diese Archive sind als UNBESTAETIGT gekennzeichnet. Antworten\n"
                    "daraus tragen ein eigenes Zeichen, und der Notfall-Pfad\n"
                    "benutzt sie NIE — im Notfall hat niemand Zeit zu pruefen,\n"
                    "wer einen Text geschrieben hat.\n\n"
                    "Die beiden Haupt-Archive gehoeren NICHT hierher, sondern\n"
                    "eine Ebene hoeher in wissen/.\n",
                    encoding="utf-8")
        except OSError:
            pass          # Nur-Lese-Datentraeger — kein Grund, den Start abzubrechen
        eigene = sorted(eigenes_dir.glob("*.zim")) if eigenes_dir.is_dir() else []
        if eigene:
            kiwix_bin = KIWIX_BIN.get(plattform)
            if kiwix_bin and kiwix_bin.exists():
                if not IS_WIN:
                    kiwix_bin.chmod(0o755)
                # kiwix-serve nimmt beliebig viele Buecher auf einmal — es
                # braucht also keinen Port je Datei.
                p = subprocess.Popen(
                    [str(kiwix_bin)] + [str(x) for x in eigene] + ["--port", "8083"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._laeuft(p, "kiwix_user")
            else:
                self._check("kiwix_user", False, "kiwix-serve nicht gefunden")
        else:
            self.root.after(0, lambda: self.checks["kiwix_user"].configure(
                text="—", fg="#6e675c"))
        time.sleep(0.2)

        # 4. owlp2d.py starten
        owlp_script = STICK_ROOT / "web" / "owlp2d.py"
        if owlp_script.exists():
            p = subprocess.Popen([
                sys.executable, str(owlp_script),
                "run",
                "--name", "ilija-pi",
                "--tcp-port", "4712",
                "--backend", "openai",
                "--api-url", "http://127.0.0.1:8080/v1",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.prozesse.append(p)
            time.sleep(0.5)  # kurz warten, damit ein sofortiger Crash (z.B.
                              # ein von argparse abgelehntes Flag) sichtbar wird
            if p.poll() is None:
                self._laeuft(p, "owlp")
            else:
                self._check("owlp", False, "owlp2d.py sofort beendet (Exit-Code %d)" % p.returncode)
        else:
            self._check("owlp", False, "owlp2d.py nicht gefunden")
        time.sleep(0.2)

        # 5. Web-Server + lokaler Signaling-Server (ersetzt signaling.php)
        #
        # Das ist der Dienst, ohne den gar nichts geht: keine Seite, kein
        # Signaling, kein Chat. Frueher stand hier ein bedingungsloses
        # _check("web", True) — schlugen BEIDE Ports fehl, zeigte die
        # Oberflaeche trotzdem einen gruenen Haken. Der Betreiber sah "alles
        # in Ordnung", waehrend das Netz stand. Genau das darf hier nicht
        # passieren.
        signaling_script = WEB_DIR / "signaling_server.py"
        web_server  = None
        self._web_port = None
        if not signaling_script.exists():
            self._check("web", False, "signaling_server.py nicht gefunden")
        else:
            for kandidat in (80, 8088):
                try:
                    p = subprocess.Popen([
                        sys.executable, str(signaling_script),
                        str(kandidat), str(WEB_DIR),
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as e:
                    self._status(f"Web-Server auf Port {kandidat}: {e}")
                    continue
                time.sleep(0.5)
                if p.poll() is None:
                    web_server, self._web_port = p, kandidat
                    break
                # Port belegt oder Rechte fehlen (80 braucht unter Linux root)
                self._status(f"Port {kandidat} nicht verfuegbar, versuche naechsten...")

            if web_server is not None:
                self._laeuft(web_server, "web")
            else:
                self._web_port = 8088   # nur damit Folgeschritte rechnen koennen
                self._check("web", False,
                            "Web-Server startet nicht (Port 80 und 8088 belegt?)")
        # Nebenher nachsehen, ob es eine neuere Fassung des Sticks gibt.
        # Eigener Thread wie bei der Archivpruefung: Der Start darf nicht
        # daran haengen, ob eine Verbindung antwortet.
        threading.Thread(target=self._pruefe_stick_update, daemon=True).start()
        time.sleep(0.2)

        # 6. Audio-FSK-Brücke (optional, nur wenn konfiguriert)
        audio_aktiv = self.cfg.get("audio_bruecke", False)
        if audio_aktiv:
            audio_script = STICK_ROOT / "07-audio-bruecke" / "audio_bridge.py"
            if audio_script.exists():
                signaling_url = f"http://127.0.0.1:{self._web_port}"
                audio_kanal   = self.cfg.get("audio_kanal", "audio")
                audio_geraet  = self.cfg.get("audio_geraet", None)
                audio_cmd = [
                    sys.executable, str(audio_script),
                    "--owlp", signaling_url,
                    "--kanal", audio_kanal,
                    "--tx-intervall", "3",
                    "--rx-dauer", "4",
                ]
                if audio_geraet:
                    audio_cmd += ["--audio-geraet", audio_geraet]
                p = subprocess.Popen(
                    audio_cmd,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.prozesse.append(p)
                time.sleep(0.5)
                if p.poll() is None:
                    self._laeuft(p, "audio")
                else:
                    self._check("audio", False, "audio_bridge.py sofort beendet")
            else:
                self._check("audio", False, "audio_bridge.py nicht gefunden")
        else:
            # Nicht konfiguriert — Zeile ausblenden
            self.root.after(0, lambda: self.checks["audio"].configure(
                text="—", fg="#6e675c"))

        # 7. Stick-Discovery (immer aktiv)
        discovery_script = STICK_ROOT / "05-genesis-stick" / "discovery.py"
        if discovery_script.exists():
            ip       = lokale_ip()
            port_str = "" if self._web_port == 80 else f":{self._web_port}"
            eigene_url = f"http://{ip}{port_str}"
            stick_name = self.cfg.get("wlan_name", "Genesis-Stick")
            registry_pfad = str(WEB_DIR / "registry.json")
            # MAX_PEERS nach Kernzahl (8/16/32 wie in network.js)
            _cores = os.cpu_count() or 2
            _max_peers = 32 if _cores >= 8 else 16

            p = subprocess.Popen([
                sys.executable, str(discovery_script),
                "--url",       eigene_url,
                "--name",      stick_name,
                "--registry",  registry_pfad,
                "--max-peers", str(_max_peers),
                "--config",    str(CONFIG_FILE),
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.prozesse.append(p)
            time.sleep(0.5)
            if p.poll() is None:
                self._laeuft(p, "discovery")
            else:
                self._check("discovery", False, "discovery.py sofort beendet")
        else:
            self._check("discovery", False, "discovery.py nicht gefunden")

        # 8. Federation: bei bekannten Partnern aus registry.json anmelden
        try:
            import json as _json, urllib.request as _req
            registry_pfad = WEB_DIR / "registry.json"
            if registry_pfad.exists():
                registry = _json.loads(registry_pfad.read_text(encoding="utf-8"))
                ip        = lokale_ip()
                port_str  = "" if self._web_port == 80 else f":{self._web_port}"
                eigene_signaling = f"http://{ip}{port_str}/signaling.php"
                stick_name       = self.cfg.get("wlan_name", "Genesis-Stick")
                for eintrag in registry:
                    partner_sig = eintrag.get("signaling", "")
                    if not partner_sig or partner_sig == eigene_signaling:
                        continue
                    try:
                        payload = _json.dumps({"url": eigene_signaling, "name": stick_name}).encode()
                        r = _req.urlopen(
                            _req.Request(partner_sig + "?action=fed_register",
                                         data=payload,
                                         headers={"Content-Type": "application/json"}),
                            timeout=3
                        )
                        r.read()
                    except Exception:
                        pass  # Partner offline — kein Problem
        except Exception:
            pass

        # 9. Transport-Stack starten
        try:
            import sys as _sys
            _sys.path.insert(0, str(STICK_ROOT / "05-genesis-stick"))
            from transport import (
                TransportRouter, HTTPTransport,
                MeshtasticTransport, PacketRadioTransport,
                StarlinkTransport, BluetoothTransport,
            )

            port_str     = "" if self._web_port == 80 else f":{self._web_port}"
            lokale_sig   = f"http://127.0.0.1{port_str}/signaling.php"
            stick_name   = self.cfg.get("wlan_name", "Genesis-Stick")

            # Partner-Sticks aus registry.json sammeln
            partner_urls = []
            try:
                import json as _j
                reg = _j.loads((WEB_DIR / "registry.json").read_text(encoding="utf-8"))
                ip  = lokale_ip()
                for e in reg:
                    sig = e.get("signaling", "")
                    if sig and f"{ip}{port_str}" not in sig:
                        partner_urls.append(sig)
            except Exception:
                pass

            sf_pfad = str(STICK_ROOT / "05-genesis-stick" / "store_forward.json")
            self._router = TransportRouter(sf_pfad=sf_pfad)

            http_t = HTTPTransport(lokale_sig, partner_urls, stick_name)
            self._router.transport_hinzufuegen(http_t)

            # LoRa/Meshtastic (nur wenn Brücke konfiguriert)
            if self.cfg.get("meshtastic_aktiv", False):
                self._router.transport_hinzufuegen(
                    MeshtasticTransport(lokale_sig, stick_name))

            # Packet Radio (nur wenn Dire Wolf läuft)
            if self.cfg.get("packet_radio_aktiv", False):
                rufzeichen = self.cfg.get("rufzeichen", "OWLP-1")
                self._router.transport_hinzufuegen(
                    PacketRadioTransport(rufzeichen=rufzeichen))

            # Starlink (automatische Erkennung)
            starlink_t = StarlinkTransport(http_t)
            self._router.transport_hinzufuegen(starlink_t)

            # Bluetooth (falls bleak installiert)
            self._router.transport_hinzufuegen(BluetoothTransport(stick_name))

            n_gestartet = self._router.starten()
            self._check("transport", True)
            self._status(f"Transport-Stack: {n_gestartet} Kanal/Kanäle aktiv")
        except Exception as e:
            self._check("transport", False, str(e))

        # Fertig
        self.root.after(0, lambda: self.progress.stop())
        self.root.after(0, lambda: self.progress.configure(mode="determinate", value=100))
        self._status("✅ Bereit — Browser öffnet sich...")

        time.sleep(1)
        port_str = "" if self._web_port == 80 else f":{self._web_port}"
        webbrowser.open(f"http://localhost{port_str}/welcome.html")

        ip = lokale_ip()
        self.root.after(0, lambda: self.status.configure(
            text=f"✅ Läuft — http://{ip}{port_str}", fg="#5ba05b"))
        self._qr_port_str = port_str
        self.root.after(200, self._zeige_qr)
        self.root.after(5000, self._ueberwache_dienste)

    def _ueberwache_dienste(self):
        """Alle 5 s pruefen, ob die gestarteten Dienste noch laufen.

        Bis hierher wurde nur der Start geprueft. Stirbt llama-server eine
        Minute spaeter — Speicher alle, Modell zu gross, Stromspitze —, blieb
        der gruene Haken stehen. Wer auf den Stick schaut, soll sehen was
        IST, nicht was einmal war.
        """
        for p in [p for p, _ in list(self._dienste.items()) if p.poll() is not None]:
            name = self._dienste.pop(p)
            self._check(name, False, f"{name}: Dienst nicht mehr aktiv")
        self.root.after(5000, self._ueberwache_dienste)

    def _laeuft(self, p, key):
        """Prozess als laufenden Dienst vormerken und gruen melden."""
        self.prozesse.append(p)
        self._dienste[p] = key
        self._check(key, True)

    def _zeige_qr(self):
        """QR-Codes nach dem Start anzeigen — läuft im Tkinter-Thread."""
        try:
            import qrcode
        except ImportError:
            return

        ip = lokale_ip()
        port_str = getattr(self, "_qr_port_str",
                           "" if self._web_port == 80 else f":{self._web_port}")
        url = f"http://{ip}{port_str}/welcome.html"

        wlan_passwort = self.cfg.get("wlan_passwort", "").strip()
        wlan_name = self.cfg.get("wlan_name", "OWLP-Netz")

        inner = self._scroll_frame

        # Fortschrittsbalken ausblenden; alten QR-Bereich entfernen falls Refresh
        self.progress.pack_forget()
        if hasattr(self, "_qr_bereich") and self._qr_bereich.winfo_exists():
            self._qr_bereich.destroy()

        # Alles ab hier in einem Container — für einfaches Neuzeichnen
        self._qr_bereich = tk.Frame(inner, bg="#17150f")
        self._qr_bereich.pack(fill="x")
        bereich = self._qr_bereich

        tk.Frame(bereich, height=1, bg="#3a3529").pack(fill="x", padx=20, pady=(4, 0))

        qr_frame = tk.Frame(bereich, bg="#17150f")
        qr_frame.pack(pady=12)

        if wlan_passwort:
            wifi_data = f"WIFI:T:WPA;S:{wlan_name};P:{wlan_passwort};H:false;;"
            self._zeichne_qr_canvas(qr_frame, wifi_data, "① WLAN verbinden", 148)
            tk.Frame(qr_frame, width=16, bg="#17150f").pack(side="left")
            self._zeichne_qr_canvas(qr_frame, url, "② OWLP öffnen", 148)
        else:
            self._zeichne_qr_canvas(qr_frame, url, "OWLP öffnen", 190)

        url_kurz = url.replace("/welcome.html", "")
        tk.Label(bereich, text=url_kurz,
                 font=("Segoe UI", 10, "bold"),
                 bg="#17150f", fg="#c68a42").pack(pady=(0, 4))

        ssid = aktuelles_wlan() or self.cfg.get("wlan_name", "")
        hinweis = (f"Alle Geräte müssen mit '{ssid}' verbunden sein."
                   if ssid else "Alle Geräte müssen im gleichen Netzwerk sein.")
        tk.Label(bereich, text=hinweis,
                 font=("Segoe UI", 8),
                 bg="#17150f", fg="#6e675c",
                 wraplength=400).pack(pady=(0, 6))

        tk.Button(bereich, text="🔑  WLAN-Passwort ändern",
                  bg="#2a261e", fg="#9c9184", relief="flat",
                  font=("Segoe UI", 8), padx=10,
                  command=self._wlan_passwort_aendern).pack(pady=(0, 14))

        # Fenster auf Inhaltshöhe anpassen (max. 90% Bildschirm)
        self.root.update_idletasks()
        inhalt_h = self._scroll_frame.winfo_reqheight()
        sh = self.root.winfo_screenheight()
        fenster_h = min(inhalt_h, int(sh * 0.90))
        sw = self.root.winfo_screenwidth()
        x = (sw - 460) // 2
        y = max(10, (sh - fenster_h) // 2)
        self.root.geometry(f"460x{fenster_h}+{x}+{y}")

    def _wlan_passwort_aendern(self):
        """Kleiner Dialog zum Ändern des WLAN-Passworts ohne SETUP.py."""
        dlg = tk.Toplevel(self.root)
        dlg.title("WLAN-Passwort")
        dlg.geometry("360x220")
        dlg.resizable(False, False)
        dlg.configure(bg="#17150f")
        dlg.grab_set()
        dlg.transient(self.root)

        ssid = aktuelles_wlan() or self.cfg.get("wlan_name", "")
        netz_text = f"Netzwerk: {ssid}" if ssid else "Aktuelles Netzwerk"

        tk.Label(dlg, text="🔑  WLAN-Passwort",
                 font=("Segoe UI", 13, "bold"),
                 bg="#17150f", fg="#c68a42").pack(pady=(18, 2))
        tk.Label(dlg, text=netz_text,
                 font=("Segoe UI", 9), bg="#17150f", fg="#6e675c").pack()
        tk.Label(dlg,
                 text="Passwort eintragen damit Gäste per QR-Code\n"
                      "direkt ins WLAN kommen. Leer lassen = kein WLAN-QR.",
                 font=("Segoe UI", 8), bg="#17150f", fg="#9c9184",
                 justify="center").pack(pady=(6, 10))

        pw_var = tk.StringVar(value=self.cfg.get("wlan_passwort", ""))
        entry = tk.Entry(dlg, textvariable=pw_var, show="●", width=28,
                         font=("Segoe UI", 11),
                         bg="#2a261e", fg="#ece4d3",
                         insertbackground="#ece4d3", relief="flat")
        entry.pack(ipady=6)
        entry.focus_set()

        def _speichern():
            neues_pw = pw_var.get().strip()
            if neues_pw:
                self.cfg["wlan_passwort"] = neues_pw
            else:
                self.cfg.pop("wlan_passwort", None)
            try:
                CONFIG_FILE.write_text(
                    json.dumps(self.cfg, indent=2, ensure_ascii=False))
            except Exception as e:
                import tkinter.messagebox as mb
                mb.showerror("Fehler", f"Konnte nicht speichern:\n{e}", parent=dlg)
                return
            dlg.destroy()
            self._zeige_qr()

        btn_frame = tk.Frame(dlg, bg="#17150f")
        btn_frame.pack(pady=12)
        tk.Button(btn_frame, text="Abbrechen", bg="#2a261e", fg="#9c9184",
                  relief="flat", padx=12, command=dlg.destroy).pack(side="left", padx=6)
        tk.Button(btn_frame, text="Speichern", bg="#c68a42", fg="#17150f",
                  relief="flat", padx=16, font=("Segoe UI", 10, "bold"),
                  command=_speichern).pack(side="left", padx=6)

        dlg.bind("<Return>", lambda _: _speichern())
        dlg.bind("<Escape>", lambda _: dlg.destroy())

    def _zeichne_qr_canvas(self, parent, data, titel, canvas_groesse):
        """Zeichnet einen QR-Code als weißes Tkinter-Canvas."""
        import qrcode

        qr = qrcode.QRCode(
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=1,
            border=2,
        )
        qr.add_data(data)
        qr.make(fit=True)
        matrix = qr.modules
        n = len(matrix)
        modul_px = max(1, canvas_groesse // n)
        echt = n * modul_px

        rahmen = tk.Frame(parent, bg="#17150f")
        rahmen.pack(side="left")

        tk.Label(rahmen, text=titel,
                 font=("Segoe UI", 9),
                 bg="#17150f", fg="#9c9184").pack(pady=(0, 4))

        c = tk.Canvas(rahmen, width=echt, height=echt,
                      bg="white", highlightthickness=2,
                      highlightbackground="#4d4636")
        c.pack()

        for r, zeile in enumerate(matrix):
            for k, dunkel in enumerate(zeile):
                if dunkel:
                    x0, y0 = k * modul_px, r * modul_px
                    c.create_rectangle(x0, y0, x0 + modul_px, y0 + modul_px,
                                       fill="black", outline="")

    def _beenden(self):
        """Alle Kindprozesse wirklich beenden, nicht nur darum bitten.

        Vorher stand hier nur terminate() ohne wait(). llama-server und
        kiwix-serve brauchen einen Moment — und wenn sie ihn nicht bekommen,
        haengen sie beim naechsten Start noch an Port 8080/8081, der neue
        Versuch scheitert, und (bis zu den Korrekturen von heute) zeigte die
        Oberflaeche trotzdem gruene Haken. Ein sauberes Beenden ist die
        Voraussetzung fuer einen sauberen Neustart.
        """
        for p in self.prozesse:
            try:
                p.terminate()
            except Exception:
                pass
        frist = time.time() + 5
        for p in self.prozesse:
            try:
                p.wait(timeout=max(0.1, frist - time.time()))
            except Exception:
                try:
                    p.kill()          # hoert nicht auf terminate → hart
                except Exception:
                    pass
        self.root.destroy()


if __name__ == "__main__":
    if not CONFIG_FILE.exists():
        setup = Path(__file__).parent / "SETUP.py"
        if setup.exists():
            import subprocess
            subprocess.Popen([sys.executable, str(setup)])
        else:
            import tkinter.messagebox as mb
            mb.showerror("Keine Konfiguration", "Bitte zuerst SETUP.py ausführen.")
        sys.exit(0)
    StarterGUI()
