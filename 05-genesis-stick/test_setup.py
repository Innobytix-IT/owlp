"""Prueft die Befunde vom 05.08.2026 an SETUP.py und admin_server.py.

Kein Netzwerk, kein tkinter-Fenster — nur die Funktionen darunter.

Aufruf:  python 05-genesis-stick/test_setup.py
"""
import builtins
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

HIER = Path(__file__).resolve().parent
_ECHTER_IMPORT = builtins.__import__

ok = fail = 0


def pruefe(name, bedingung, info=""):
    global ok, fail
    if bedingung:
        print(f"  OK  {name}")
        ok += 1
    else:
        print(f"FAIL  {name}\n      {info}")
        fail += 1


def _laden(name, datei):
    spec = importlib.util.spec_from_file_location(name, HIER / datei)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def ohne_modul(modulname):
    """Kontextmanager-Ersatz: taeuscht ein fehlendes Modul vor."""
    def ersatz(name, *a, **k):
        if name == modulname:
            raise ImportError(f"No module named '{modulname}'")
        return _ECHTER_IMPORT(name, *a, **k)
    return ersatz


S = _laden("setup_modul", "SETUP.py")
A = _laden("admin_modul", "admin_server.py")


# ---------------------------------------------------------------------------
print("--- Passwort: der Stick darf nicht am Rechner kleben ---")
# Ein an Rechner X eingerichteter Stick muss an Rechner Y aufgehen. bcrypt ist
# nicht in der Standardbibliothek; ein bcrypt-Hash macht den Stick unbrauchbar,
# sobald das Modul fehlt — und das RICHTIGE Passwort wird dann abgelehnt.

for name, modul, hashfn in (("SETUP.py", S, S.passwort_hashen),
                            ("admin_server.py", A, A.passwort_hash_erzeugen)):
    h = hashfn("Krise2026")
    pruefe(f"{name}: neues Passwort wird als pbkdf2 abgelegt",
           h["typ"] == "pbkdf2", f"typ war {h['typ']!r}")

tmp_dir = Path(tempfile.mkdtemp())
hashdatei = tmp_dir / "admin.hash"
S.HASH_FILE = hashdatei
A.HASH_FILE = hashdatei

hashdatei.write_text(json.dumps(S.passwort_hashen("Krise2026")))
pruefe("richtiges Passwort wird angenommen", S.passwort_pruefen("Krise2026") is True)
pruefe("falsches Passwort wird abgelehnt", S.passwort_pruefen("falsch") is False)

builtins.__import__ = ohne_modul("bcrypt")
try:
    pruefe("und beides gilt auch OHNE bcrypt",
           S.passwort_pruefen("Krise2026") is True and
           S.passwort_pruefen("falsch") is False)
finally:
    builtins.__import__ = _ECHTER_IMPORT


print("\n--- Alter bcrypt-Stick: laut scheitern, nicht stumm ---")
hashdatei.write_text(json.dumps({"typ": "bcrypt", "hash": "$2b$12$" + "x" * 22}))
builtins.__import__ = ohne_modul("bcrypt")
puffer, echt_err = io.StringIO(), sys.stderr
sys.stderr = puffer
try:
    ergebnis = S.passwort_pruefen("Krise2026")
finally:
    sys.stderr = echt_err
    builtins.__import__ = _ECHTER_IMPORT
pruefe("gibt False zurueck", ergebnis is False)
pruefe("nennt bcrypt als Ursache und sagt, dass das Passwort stimmt",
       "bcrypt" in puffer.getvalue() and "NICHT falsch" in puffer.getvalue(),
       f"Ausgabe war: {puffer.getvalue()!r}")


print("\n--- Beschaedigte admin.hash kippt die Oberflaeche nicht ---")
hashdatei.write_text(json.dumps({"typ": "pbkdf2", "hash": "ohne-doppelpunkt"}))
try:
    pruefe("liefert False statt ValueError", S.passwort_pruefen("x") is False)
except Exception as e:
    pruefe("liefert False statt ValueError", False, f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
print("\n--- Hardware-Erkennung ohne psutil (der dokumentierte Normalfall) ---")
# Der Stick soll ohne pip laufen. Dann ist psutil NICHT da — und genau dieser
# Weg lieferte auf Windows und macOS pauschal 4 GB, wodurch ein starker
# Rechner nur die kleinen Modelle angeboten bekam.
builtins.__import__ = ohne_modul("psutil")
try:
    ram = S._ram_gb()
    klasse = S._leistungsklasse()
finally:
    builtins.__import__ = _ECHTER_IMPORT

pruefe("ermittelt eine plausible RAM-Groesse", ram > 0.5, f"{ram} GB")
pruefe("faellt nicht auf den 4.0-Platzhalter zurueck", abs(ram - 4.0) > 0.001,
       "genau 4.0 GB — das ist der Rueckfallwert, die Erkennung greift nicht")
pruefe("Leistungsklasse ist bekannt",
       klasse in ("micro", "standard", "leistung", "desktop", "maximal"), klasse)
print(f"      ermittelt: {ram:.1f} GB -> '{klasse}'")


# ---------------------------------------------------------------------------
print("\n--- Adresse: lieber keine als eine falsche ---")
# _get_local_ip() speist `server_ip` in der Konfiguration, und start.py glaubt
# diesen Wert als Rueckfall. 127.0.0.1 dort einzutragen heisst: Statuszeile
# und QR-Code nennen eine Adresse, unter der niemand den Stick erreicht.
ip = S._get_local_ip()
pruefe("liefert entweder eine echte Adresse oder None",
       ip is None or not str(ip).startswith("127."), f"lieferte {ip!r}")
print(f"      hier: {ip!r}")


# ---------------------------------------------------------------------------
print("\n--- Geheimnisse liegen nicht offen ---")
# config/ilija.json enthaelt `wlan_passwort` im Klartext, admin.hash den
# Passwort-Hash. Beide wurden mit Standardrechten angelegt (0644 auf Linux).
probe = tmp_dir / "geheim.json"
probe.write_text('{"wlan_passwort": "test"}')
S._nur_fuer_mich(probe)
if os.name == "posix":
    modus = stat.S_IMODE(probe.stat().st_mode)
    pruefe("Datei ist nur fuer den Besitzer lesbar (0600)", modus == 0o600,
           f"Rechte sind {oct(modus)}")
else:
    pruefe("_nur_fuer_mich laeuft auf Windows ohne Ausnahme", True)
    print("      (Rechtepruefung nur unter POSIX aussagekraeftig)")

quelle = (HIER / "SETUP.py").read_text(encoding="utf-8").splitlines()
ungeschuetzt = [
    i + 1 for i, z in enumerate(quelle)
    if ("CONFIG_FILE.write_text" in z or "json.dump(passwort_hashen" in z)
    and "_nur_fuer_mich" not in quelle[i + 1]
]
pruefe("jede Schreibstelle setzt danach die Rechte",
       not ungeschuetzt, f"ohne Schutz in Zeile(n): {ungeschuetzt}")



# ---------------------------------------------------------------------------
print("\n--- Hotspot: WLAN-Schnittstelle nicht raten ---")
# `wlan0` stand fest verdrahtet in nmcli-Aufruf und dnsmasq-Konfiguration.
# Auf einem Linux-Laptop heisst die Karte `wlp2s0` o.ae. — nmcli scheiterte
# dann an einem Geraet, das es nicht gibt, und die dnsmasq-Datei wurde fuer
# `wlan0` geschrieben.
iface = S.SetupGUI._wlan_schnittstelle()
pruefe("liefert immer einen Namen", bool(iface), f"lieferte {iface!r}")
pruefe("faellt auf wlan0 zurueck, wenn nichts zu finden ist",
       iface == "wlan0" or iface.startswith(("wl", "wlan")), f"{iface!r}")
print(f"      hier: {iface!r}  (unter Windows erwartungsgemaess der Rueckfall)")

print("\n--- Hotspot: DHCP-Bereich ---")
for praefix, erwartet_min in ((24, 250), (22, 1000), (16, 65000)):
    start, ende, maske = S.SetupGUI._dhcp_bereich("192.168.44.1", praefix)
    import ipaddress
    anzahl = int(ipaddress.IPv4Address(ende)) - int(ipaddress.IPv4Address(start)) + 1
    pruefe(f"/{praefix} ergibt einen brauchbaren Bereich ({anzahl} Adressen)",
           anzahl >= erwartet_min, f"{start}–{ende} / {maske}")

print("\n--- Hotspot: kein Haken ohne Erfolg ---")
# _schreibe_dnsmasq_config darf nur True liefern, wenn Datei UND Dienst
# geklappt haben. Wir prüfen die Struktur, weil der echte Lauf root braucht.
quelle_h = (HIER / "SETUP.py").read_text(encoding="utf-8")
rumpf = quelle_h[quelle_h.index("def _schreibe_dnsmasq_config"):]
rumpf = rumpf[:rumpf.index("\n    def ", 10)]
pruefe("prueft den Rueckgabewert von systemctl", "returncode != 0" in rumpf,
       "systemctl-Ergebnis wird nicht ausgewertet")
pruefe("nennt bei Fehlschlag einen Grund",
       "_letzter_hotspot_fehler" in rumpf)

rumpf_l = quelle_h[quelle_h.index("def _hotspot_linux"):]
rumpf_l = rumpf_l[:rumpf_l.index("\n    def ", 10)]
pruefe("dpkg-Ergebnis wird ausgewertet", "returncode == 0" in rumpf_l,
       "dpkg -i laeuft weiterhin ins Blaue")
pruefe("kein Haken mehr direkt nach dpkg",
       "✅ hostapd/dnsmasq installiert — dnsmasq-Config" not in rumpf_l,
       "die alte Erfolgsmeldung ohne Erfolg steht noch da")
pruefe("nmcli benutzt die ermittelte Schnittstelle",
       '"ifname", schnittstelle' in rumpf_l, "ifname ist wieder fest verdrahtet")


# ---------------------------------------------------------------------------
print("\n--- Hotspot: Windows verweigert ohne Uplink ---")
# Gemessen 05.08.2026: Windows 11 laesst den mobilen Hotspot nicht zu,
# wenn kein Adapter Verbindung hat. Ohne Vorpruefung schickte die
# Einrichtung den Betreiber durch UAC und Einstellungsdialog in eine
# Sackgasse, die Windows von vornherein ablehnt.
import subprocess as _sp

_echte_run = _sp.run


class _Fake:
    def __init__(self, text):
        self.stdout, self.stderr, self.returncode = text, "", 0


def _mit_ausgabe(text):
    """Laesst _uplink_vorhanden() gegen eine feste netsh-Ausgabe laufen."""
    _sp.run = lambda *a, **k: _Fake(text)
    try:
        return S.SetupGUI._uplink_vorhanden()
    finally:
        _sp.run = _echte_run


KOPF = ("Admin State    State          Type             Interface Name\n"
        "-------------------------------------------------------------\n")

pruefe("erkennt eine bestehende Verbindung (deutsch)",
       _mit_ausgabe(KOPF + "Aktiviert      Verbunden      Dediziert   WLAN\n"))
pruefe("erkennt eine bestehende Verbindung (englisch)",
       _mit_ausgabe(KOPF + "Enabled        Connected      Dedicated   Wi-Fi\n"))

# Der eigentliche Grund fuer diesen Test: "Disconnected" enthaelt
# "connected". Wer hier mit `in` statt mit exaktem Vergleich arbeitet,
# haelt jeden toten Adapter fuer eine Verbindung.
pruefe("faellt nicht auf 'Disconnected' herein",
       not _mit_ausgabe(
           KOPF +
           "Enabled        Disconnected   Dedicated   Ethernet\n"
           "Enabled        Disconnected   Dedicated   Bluetooth\n"),
       "Teilstring-Falle: 'Disconnected' enthaelt 'connected'")
pruefe("erkennt den getrennten Zustand (deutsch)",
       not _mit_ausgabe(KOPF + "Aktiviert      Getrennt       Dediziert   Ethernet\n"))
pruefe("findet die eine lebende Leitung zwischen toten",
       _mit_ausgabe(KOPF +
                    "Enabled        Disconnected   Dedicated   Ethernet\n"
                    "Enabled        Connected      Dedicated   Wi-Fi\n"
                    "Enabled        Disconnected   Dedicated   Bluetooth\n"))
pruefe("wagt den Versuch, wenn netsh nicht antwortet",
       _mit_ausgabe(""),
       "bei unbekannter Ausgabe lieber probieren als faelschlich verweigern")

rumpf_w = quelle_h[quelle_h.index("def _hotspot_windows"):]
rumpf_w = rumpf_w[:rumpf_w.index("\n    def ", 10)]
pruefe("Windows-Pfad prueft den Uplink vor allem anderen",
       "_uplink_vorhanden()" in rumpf_w,
       "die Vorpruefung fehlt — der Betreiber laeuft wieder in die Sackgasse")
pruefe("empfiehlt kein Handy als Ersatz",
       "Handy als Hotspot" not in rumpf_w,
       "Android verlangt dafuer meist eine Mobilfunkverbindung (05.08.2026)")


print(f"\n{ok} bestanden, {fail} fehlgeschlagen")
sys.exit(1 if fail else 0)
