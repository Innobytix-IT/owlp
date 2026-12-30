#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
B3 — Diagnose beim ersten Kontakt mit echter Meshtastic-Hardware.

Beantwortet die Annahmen, auf denen `meshtastic_bridge.py` steht und die
bisher niemand am Geraet nachgesehen hat. Aendert NICHTS am Geraet und sendet
NICHTS ueber Funk — nur zuhoeren und beschreiben.

    python 04-meshtastic-bruecke/serial_struktur.py
    python 04-meshtastic-bruecke/serial_struktur.py --port COM5 --dauer 120

VORHER, in dieser Reihenfolge:

    1. ANTENNE ANSCHRAUBEN. Erst danach USB einstecken. Der SX1262 sendet
       sonst gegen einen offenen Ausgang und kann durchbrennen.
    2. Firmware `heltec-v3`, Region `EU_868` — auf beiden Boards gleich.
    3. pip install meshtastic pypubsub

Die Fragen, um die es geht
--------------------------
1. Traegt `packet['fromId']` das '!'-Praefix?
   Steht seit Monaten als offene Annahme in CLAUDE.md, Paragraph 7. Ueber
   MQTT ist sie am 05.08.2026 beantwortet (ja, 123 von 126) — die serielle
   Verbindung kommt aber aus einer anderen Codebahn der Bibliothek.

   Warum es zaehlt: `absender_zu_virtueller_id()` faellt ohne verwertbare ID
   auf die ID DER BRUECKE zurueck. Dann erscheinen alle Funkteilnehmer als
   ein einziger Knoten — ohne Fehlermeldung.

2. Wo steht der Kanal, und in welcher Form?
   Die Bruecke liest `packet['channel']`, sonst `decoded['channel']`, und
   uebersetzt eine Zahl ueber `interface.localNode.channels[i].settings.name`.
   Ob dieser Weg am echten Geraet traegt, ist ungeprueft — und er ist die
   Voraussetzung fuer B4 (Antworten auf einem bestimmten Unterkanal).

Ausgegeben wird STRUKTUR, nicht Inhalt: Feldnamen, Typen, die Form der IDs.
Von Nachrichtentexten nur die ersten 40 Zeichen — es koennen fremde Leute
mitfunken.
"""

import argparse
import collections
import json
import re
import sys
import time


# ── Hilfsdarstellung ────────────────────────────────────────────────────────

def form_der_id(wert):
    """Beschreibt, in welcher Form eine Knoten-ID vorliegt."""
    if wert is None:
        return "fehlt"
    s = str(wert)
    if s.startswith("!"):
        rest = s[1:]
        return ("!-Praefix + 8 Hex" if re.fullmatch(r"[0-9a-fA-F]{8}", rest)
                else f"!-Praefix, aber {len(rest)} Zeichen")
    if re.fullmatch(r"\d+", s):
        return f"Dezimalzahl ({len(s)} Stellen)"
    if re.fullmatch(r"[0-9a-fA-F]+", s):
        return f"Hex ohne Praefix ({len(s)} Zeichen)"
    return f"anderes ({s[:12]!r})"


def kurz(text, n=40):
    text = str(text)
    return text[:n] + ("…" if len(text) > n else "")


def zeile(schluessel, wert):
    print(f"   {schluessel:<26} {wert}")


# ── Geraet ──────────────────────────────────────────────────────────────────

def zeige_ports():
    try:
        import serial.tools.list_ports
        ports = list(serial.tools.list_ports.comports())
    except Exception:
        return []
    if ports:
        print("Gefundene serielle Ports:")
        for p in ports:
            print(f"   {p.device:<10} {p.description}")
        print()
    return ports


def zeige_eigenen_knoten(iface):
    """Die eigene Knoten-ID — beantwortet Frage 1 schon ohne fremden Verkehr."""
    print("── Eigener Knoten " + "─" * 55)
    try:
        info = iface.getMyNodeInfo()
    except Exception as e:
        print(f"   getMyNodeInfo() nicht verfuegbar: {e}\n")
        return

    num = info.get("num")
    zeile("num (roh)", f"{num!r}   → {form_der_id(num)}")
    if isinstance(num, int):
        zeile("dasselbe als Hex", f"!{num:08x}")

    for feld in ("user", "id"):
        if feld in info:
            wert = info[feld]
            if isinstance(wert, dict):
                for k in ("id", "longName", "shortName", "hwModel"):
                    if k in wert:
                        zeile(f"{feld}.{k}", f"{wert[k]!r}"
                              + (f"   → {form_der_id(wert[k])}" if k == "id" else ""))
            else:
                zeile(feld, f"{wert!r}   → {form_der_id(wert)}")

    # Der Schluessel im nodes-Verzeichnis ist die kanonische Darstellung.
    try:
        schluessel = list(iface.nodes.keys())[:3]
        zeile("iface.nodes-Schluessel", f"{schluessel}")
        if schluessel:
            zeile("davon die Form", form_der_id(schluessel[0]))
    except Exception:
        pass
    print()


def zeige_kanaele(iface):
    """Die Kanaltabelle — Voraussetzung fuer B4."""
    print("── Kanaele des Geraets " + "─" * 50)
    print("   (Index → Name; genau diese Abbildung braucht die Bruecke, um")
    print("    eine Antwort auf dem richtigen Kanal zu senden — B4)")
    try:
        kanaele = iface.localNode.channels
    except Exception as e:
        print(f"   localNode.channels nicht lesbar: {e}")
        print("   → Die Bruecke kann Kanalnamen dann nicht aufloesen.\n")
        return {}

    tabelle = {}
    for i, ch in enumerate(kanaele):
        try:
            name = ch.settings.name
            rolle = getattr(ch, "role", "?")
            if str(rolle) in ("0", "Channel.Role.DISABLED", "DISABLED"):
                continue
            tabelle[i] = name
            zeile(f"Index {i}", f"name={name!r}  rolle={rolle}")
        except Exception as e:
            zeile(f"Index {i}", f"nicht lesbar: {e}")
    if not tabelle:
        print("   (keine aktiven Kanaele gefunden)")
    print()
    return tabelle


def zeige_sendemoeglichkeit(iface):
    """Kann sendText auf einen bestimmten Kanal? Direkt B4."""
    print("── Senden auf einen bestimmten Kanal (B4) " + "─" * 31)
    import inspect
    try:
        sig = inspect.signature(iface.sendText)
        namen = list(sig.parameters)
        zeile("sendText-Parameter", ", ".join(namen))
        kann = any("channel" in n.lower() for n in namen)
        zeile("Kanalwahl moeglich?", "JA" if kann else "NEIN")
        if kann:
            print("   → B4 ist damit machbar: Name aus der Tabelle oben in den")
            print("     Index uebersetzen und hier uebergeben.")
    except Exception as e:
        zeile("Signatur nicht lesbar", str(e))
    print()


# ── Mitschnitt ──────────────────────────────────────────────────────────────

class Mitschnitt:
    def __init__(self, eigene_id=None):
        # Die eigene ID MUSS bekannt sein. Die Firmware stellt auch selbst
        # erzeugte Pakete lokal zu (handleReceived(LOCAL) im Boot-Log), und
        # die sehen hier genauso aus wie empfangene. Am 05.08.2026 hat genau
        # das zu einer Fehlaussage gefuehrt: vier "empfangene" Pakete waren
        # die eigene Telemetrie, und der Bericht las sich wie ein Beleg fuer
        # eine funktionierende Funkstrecke.
        #
        # Ein Diagnosewerkzeug, das Selbstgespraeche fuer Empfang haelt, ist
        # schlimmer als keines.
        self.eigene_id = eigene_id
        self.von_selbst = 0
        self.absender = collections.Counter()
        self.gesamt = 0
        self.typen = collections.Counter()
        self.wurzelfelder = collections.Counter()
        self.decoded_felder = collections.Counter()
        self.fromid_form = collections.Counter()
        self.from_form = collections.Counter()
        self.kanal_ort = collections.Counter()
        self.kanal_typ = collections.Counter()
        self.beispiel = None

    def __call__(self, packet, interface=None):
        self.gesamt += 1
        if not isinstance(packet, dict):
            self.typen["<kein dict>"] += 1
            return
        for k in packet:
            self.wurzelfelder[k] += 1

        decoded = packet.get("decoded") or {}
        if isinstance(decoded, dict):
            for k in decoded:
                self.decoded_felder[k] += 1
            self.typen[decoded.get("portnum", "<ohne portnum>")] += 1

        self.fromid_form[form_der_id(packet.get("fromId"))] += 1
        self.from_form[form_der_id(packet.get("from"))] += 1

        absender = packet.get("fromId") or str(packet.get("from", "?"))
        self.absender[absender] += 1
        if self.eigene_id and absender == self.eigene_id:
            self.von_selbst += 1

        if "channel" in packet:
            self.kanal_ort["packet['channel']"] += 1
            self.kanal_typ[type(packet["channel"]).__name__] += 1
        elif isinstance(decoded, dict) and "channel" in decoded:
            self.kanal_ort["decoded['channel']"] += 1
            self.kanal_typ[type(decoded["channel"]).__name__] += 1
        else:
            self.kanal_ort["nirgends"] += 1

        if isinstance(decoded, dict) and decoded.get("text") and not self.beispiel:
            gekuerzt = dict(packet)
            gekuerzt["decoded"] = {k: (kurz(v) if k == "text" else v)
                                   for k, v in decoded.items()}
            self.beispiel = gekuerzt
            print(f"   … erste Textnachricht empfangen "
                  f"({kurz(decoded['text'], 30)})")


def bericht(m, kanaltabelle):
    print()
    print("=" * 72)
    fremd = m.gesamt - m.von_selbst
    print(f"{m.gesamt} Pakete gesehen — davon {m.von_selbst} vom Geraet SELBST "
          f"und {fremd} ueber Funk")

    if m.absender:
        print("\nAbsender:")
        for k, v in m.absender.most_common():
            hinweis = "  ← DIESES Geraet (lokal zugestellt, KEIN Funkempfang)" \
                      if k == m.eigene_id else "  ← ueber Funk gehoert"
            print(f"   {v:5d}  {k}{hinweis}")

    if fremd == 0 and m.gesamt:
        print("\n" + "!" * 72)
        print("IN DIESEM DURCHLAUF KEIN PAKET UeBER FUNK.")
        print("Alles, was hier ankam, hat das Geraet selbst erzeugt — die")
        print("Firmware stellt eigene Pakete auch lokal zu.")
        print()
        print("Das heisst NICHT zwangslaeufig, dass die Funkstrecke fehlt:")
        print("Meshtastic sendet absichtlich selten. Nach dem Schwall beim")
        print("Start geht nodeinfo nur noch etwa alle drei Stunden raus,")
        print("Telemetrie halbstuendlich. Minutenlange Stille ist normal.")
        print()
        print("Wer wissen will, ob je etwas ankam, sieht in die")
        print("Knotendatenbank: Steht dort ein fremder Knoten MIT Langname")
        print("und Schluessel, kam ein NodeInfo-Paket ueber die Luft — anders")
        print("gelangen diese Angaben nicht dorthin.")
        print("!" * 72)
        return

    if not m.gesamt:
        print()
        print("Nichts empfangen. Moegliche Gruende:")
        print("  • Das zweite Board sendet nicht (oder ist noch nicht geflasht)")
        print("  • Unterschiedliche Region/Kanal auf den beiden Geraeten")
        print("  • Zu kurz gewartet — Meshtastic ist langsam, --dauer erhoehen")
        return

    print("\nPakettypen:")
    for k, v in m.typen.most_common():
        print(f"   {v:5d}  {k}")

    print("\nFelder im Paket-Wurzelobjekt:")
    for k, v in m.wurzelfelder.most_common():
        print(f"   {v:5d}  {k}")

    print("\nFelder in decoded:")
    for k, v in m.decoded_felder.most_common():
        print(f"   {v:5d}  {k}")

    print("\n" + "─" * 72)
    print("FRAGE 1 — Form der Absender-ID  (CLAUDE.md Paragraph 7)")
    print("\n  packet['fromId']:")
    for k, v in m.fromid_form.most_common():
        print(f"   {v:5d}  {k}")
    print("\n  packet['from']:")
    for k, v in m.from_form.most_common():
        print(f"   {v:5d}  {k}")

    mit_praefix = sum(v for k, v in m.fromid_form.items() if k.startswith("!-Praefix"))
    fehlt = m.fromid_form.get("fehlt", 0)
    print("\n  ANTWORT:")
    if fehlt == m.gesamt:
        print("   'fromId' fehlt vollstaendig. Die Bruecke faellt auf")
        print("   str(packet['from']) zurueck — die Dezimalform. Das ist")
        print("   abgedeckt, ABER: Achtstellige Dezimalzahlen sind zugleich")
        print("   gueltiges Hex, und absender_zu_virtueller_id() liest sie")
        print("   dann als Hex. Betroffen: Knotennummern 10.000.000-99.999.999.")
        print("   → In diesem Fall muss die Funktion beide Felder bekommen,")
        print("     statt nur eines Strings.")
    elif mit_praefix == m.gesamt - fehlt and fehlt == 0:
        print("   'fromId' ist immer vorhanden und traegt das '!'-Praefix.")
        print("   → Die Annahme aus CLAUDE.md Paragraph 7 ist BESTAETIGT.")
        print("     Die Hex/Dezimal-Mehrdeutigkeit tritt nicht auf.")
    else:
        print(f"   Uneinheitlich: {mit_praefix} mit Praefix, {fehlt} ohne Feld,")
        print(f"   {m.gesamt - mit_praefix - fehlt} in anderer Form.")
        print("   → Genau hinsehen; die Bruecke braucht dann eine Sonderregel.")

    print("\n" + "─" * 72)
    print("FRAGE 2 — Wo steht der Kanal, und in welcher Form?")
    print("\n  Fundort:")
    for k, v in m.kanal_ort.most_common():
        print(f"   {v:5d}  {k}")
    print("\n  Typ:")
    for k, v in m.kanal_typ.most_common():
        print(f"   {v:5d}  {k}")

    print("\n  ANTWORT:")
    if m.kanal_ort.get("nirgends", 0) == m.gesamt:
        print("   Kein Kanalfeld im Paket. Die Bruecke nimmt dann 'LongFast'")
        print("   an — richtig fuer den Primaerkanal, falsch fuer jeden anderen.")
    elif m.kanal_typ.get("int", 0):
        print("   Der Kanal ist ein INDEX (Zahl), kein Name — wie ueber MQTT.")
        if kanaltabelle:
            print("   Die Uebersetzung ueber localNode.channels funktioniert:")
            for i, name in kanaltabelle.items():
                print(f"      {i} → {name!r}")
            print("   → Der Weg in der Bruecke traegt.")
        else:
            print("   ABER die Kanaltabelle war nicht lesbar (siehe oben).")
            print("   → Dann landet alles auf 'LongFast' bzw. 'KanalN'.")
    else:
        print("   Der Kanal kommt als Name an — keine Uebersetzung noetig.")

    if m.beispiel:
        print("\n" + "─" * 72)
        print("Beispielpaket (Text gekuerzt):")
        try:
            print(json.dumps(m.beispiel, indent=1, default=str)[:1400])
        except Exception:
            print(f"   {m.beispiel}")


# ── Hauptprogramm ───────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--port", default=None,
                    help="Serieller Port (z.B. COM5 oder /dev/ttyUSB0). "
                         "Leer = automatisch suchen.")
    ap.add_argument("--dauer", type=int, default=90,
                    help="Sekunden zuhoeren (Vorgabe 90)")
    args = ap.parse_args()

    print()
    print("=" * 72)
    print("B3 — Diagnose der Meshtastic-Hardware.  Sendet nichts, aendert nichts.")
    print("=" * 72)
    print()

    try:
        import meshtastic
        import meshtastic.serial_interface
        from pubsub import pub
    except ImportError as e:
        print(f"Fehlt: {e.name}")
        print("   pip install meshtastic pypubsub")
        return 1

    zeige_ports()

    print("Verbinde…")
    try:
        iface = meshtastic.serial_interface.SerialInterface(devPath=args.port)
    except Exception as e:
        print(f"\nVerbindung fehlgeschlagen: {e}\n")
        print("Pruefen:")
        print("  • Ist die Antenne angeschraubt und das Board per USB verbunden?")
        print("  • Richtiger Port? (--port COM5)")
        print("  • Belegt ein anderes Programm den Port (Meshtastic-App, "
              "serieller Monitor)?")
        return 1
    print("verbunden.\n")

    try:
        zeige_eigenen_knoten(iface)
        kanaltabelle = zeige_kanaele(iface)
        zeige_sendemoeglichkeit(iface)

        # Eigene ID mitgeben, damit Selbstgespraeche erkannt werden.
        try:
            eigene = (iface.getMyNodeInfo().get("user") or {}).get("id")
        except Exception:
            eigene = None
        m = Mitschnitt(eigene_id=eigene)
        pub.subscribe(m, "meshtastic.receive")

        print("── Mitschnitt " + "─" * 59)
        print(f"   Hoere {args.dauer} s zu. Jetzt vom ZWEITEN Board eine")
        print("   Nachricht senden — am besten auf verschiedenen Kanaelen.")
        print("   (Position und Telemetrie kommen von selbst.)\n")
        ende = time.time() + args.dauer
        while time.time() < ende:
            time.sleep(1)

        bericht(m, kanaltabelle)
    finally:
        try:
            iface.close()
        except Exception:
            pass

    print("\nFertig. Diese Ausgabe beantwortet B3 — bitte in den Projektplan")
    print("uebernehmen und B1 anschliessen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
