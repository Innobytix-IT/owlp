#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
test_mesh.py — startet lokal ein kleines OWLP-v2-Mesh und prüft, ob alles geht.

Aufbau (Linien-Topologie, erzwingt Multi-Hop-Routing):

    [Alpha]  <-->  [Beta]  <-->  [Gamma]
    kein KI-       kein KI-      KI-Backend
    Backend        Backend       (Echo)

Der Test schickt eine Aufgabe bei Alpha hinein. Sie muss über Beta zu Gamma
wandern (2 Hops), dort berechnet werden und den Weg zurück finden.

Einfach starten:   python3 test_mesh.py
"""

import asyncio
import os
import sys
import time

PY = sys.executable
BASE = 15712  # test ports, away from defaults

# Kindprozesse zur UTF-8-Ausgabe zwingen.
#
# owlp2d.py schreibt einen Gedankenstrich in seine Startzeile. Unter Windows
# ist die Konsolen-Codierung cp1252 — daraus wird das Byte 0x97, und ein
# schlichtes decode() bricht mit UnicodeDecodeError ab. Am 06.08.2026 riss
# genau das diesen Test in Schritt 4 ab, ohne je ein Ergebnis zu drucken.
KIND_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def text(roh: bytes) -> str:
    """Ausgabe eines Kindprozesses lesbar machen, ohne daran zu sterben.

    Zweite Sicherung neben KIND_ENV: Ein Testlauf darf nicht an einem
    einzelnen unerwarteten Byte scheitern — sonst verliert man das
    Ergebnis der eigentlichen Pruefung.
    """
    return roh.decode("utf-8", errors="replace")


async def start_node(name, port, backend, peers=""):
    cmd = [PY, "owlp2d.py", "run", "--name", name,
           "--tcp-port", str(port), "--no-udp", "--backend", backend]
    if peers:
        cmd += ["--peers", peers]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, env=KIND_ENV)

    async def pump():
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            print(f"    {text(line).rstrip()}")
    asyncio.create_task(pump())
    return proc


async def main():
    print("=" * 62)
    print("OWLP v2 — Mesh-Test: 3 Knoten, Linien-Topologie, Multi-Hop")
    print("=" * 62)

    # Die gestarteten Knoten muessen auch dann beendet werden, wenn der Test
    # unterwegs abbricht. Bis 06.08.2026 stand `p.terminate()` nur am Ende
    # des Erfolgspfads: Ein Absturz in Schritt 4 liess drei owlp2d-Prozesse
    # zurueck, und der naechste Lauf scheiterte an [Errno 10048] — belegte
    # Ports. Die Fehlermeldung zeigte dann auf das Falsche, und man sucht
    # den Fehler im Netz statt im vorigen Lauf.
    gestartet = []
    ok = False
    try:
        print("\n[1/4] Starte Knoten Alpha (kein Backend) ...")
        gestartet.append(await start_node("alpha", BASE, "none"))
        await asyncio.sleep(0.5)

        print("\n[2/4] Starte Knoten Beta (kein Backend), verbindet zu Alpha ...")
        gestartet.append(await start_node("beta", BASE + 1, "none",
                                          peers=f"127.0.0.1:{BASE}"))
        await asyncio.sleep(0.5)

        print("\n[3/4] Starte Knoten Gamma (Echo-Backend), verbindet zu Beta ...")
        gestartet.append(await start_node("gamma", BASE + 2, "echo",
                                          peers=f"127.0.0.1:{BASE + 1}"))
        await asyncio.sleep(1.5)

        print("\n[4/4] Sende Aufgabe bei Alpha ins Mesh "
              "(muss 2 Hops bis Gamma reisen) ...\n")
        t0 = time.monotonic()
        ask = await asyncio.create_subprocess_exec(
            PY, "owlp2d.py", "ask", "Hallo Mesh, wer rechnet fuer mich?",
            "--peer", f"127.0.0.1:{BASE}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env=KIND_ENV)
        out, _ = await asyncio.wait_for(ask.communicate(), timeout=45)
        dt = time.monotonic() - t0
        print(text(out))

        ok = ask.returncode == 0 and b"ECHO:" in out
        print("=" * 62)
        if ok:
            print(f"ERGEBNIS: BESTANDEN  (Antwort nach {dt:.1f}s ueber 2 Hops)")
            print("Discovery, Routing, Rueckweg und Backend funktionieren.")
        else:
            print("ERGEBNIS: FEHLGESCHLAGEN — siehe Ausgabe oben.")
        print("=" * 62)
    finally:
        for p in gestartet:
            try:
                p.terminate()
            except ProcessLookupError:
                pass          # schon von selbst beendet
        await asyncio.sleep(0.3)

    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
