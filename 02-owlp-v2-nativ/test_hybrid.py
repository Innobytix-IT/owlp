#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""Testet das Hybrid-Mesh: lokaler Echo-Knoten + 'Cloud'-Knoten (Mock-API)
mit Token-Schutz im selben Netz. Prueft Modellwahl und Abweisung."""
import asyncio, json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

PY = sys.executable
BASE = 15900

# Siehe test_mesh.py: owlp2d.py schreibt einen Gedankenstrich, unter Windows
# in cp1252 (Byte 0x97). Hier starb daran der Log-Mitschnitt in pump() —
# aber als Hintergrund-Task, also stumm ("Task exception was never
# retrieved"). Der Test meldete weiter BESTANDEN, obwohl die Knotenausgabe
# ab der ersten Zeile fehlte. Am 06.08.2026 gefunden.
KIND_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def text(roh: bytes) -> str:
    """Kindprozess-Ausgabe lesbar machen, ohne daran zu sterben."""
    return roh.decode("utf-8", errors="replace")

# ---- Mock einer OpenAI-kompatiblen API (spielt "gpt-4o") ----
class MockAPI(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n))
        prompt = req["messages"][-1]["content"]
        out = json.dumps({"choices": [{"message": {
            "content": f"[MOCK-GPT-4o] Antwort auf: {prompt}"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)
    def log_message(self, *a): pass

async def start_node(name, port, extra):
    cmd = [PY, "owlp2d.py", "run", "--name", name, "--tcp-port", str(port),
           "--no-udp"] + extra
    p = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env=KIND_ENV)
    async def pump():
        while True:
            line = await p.stdout.readline()
            if not line: break
            print("    " + text(line).rstrip())
    asyncio.create_task(pump())
    return p

async def ask(prompt, *extra):
    p = await asyncio.create_subprocess_exec(
        PY, "owlp2d.py", "ask", prompt, "--peer", f"127.0.0.1:{BASE}", *extra,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env=KIND_ENV)
    out, _ = await asyncio.wait_for(p.communicate(), timeout=45)
    return p.returncode, text(out)

async def main():
    print("=" * 62)
    print("Hybrid-Mesh-Test: lokales Modell + Cloud-Modell + Token-Schutz")
    print("=" * 62)
    srv = ThreadingHTTPServer(("127.0.0.1", 18080), MockAPI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("\nMock-Cloud-API laeuft auf :18080 (simuliert OpenAI)\n")

    a = await start_node("lokal", BASE, ["--backend", "echo"])
    await asyncio.sleep(0.5)
    b = await start_node("cloud", BASE + 1, [
        "--backend", "openai", "--api-url", "http://127.0.0.1:18080/v1",
        "--api-key", "test", "--model", "gpt-4o",
        "--require-token", "geheim123",
        "--peers", f"127.0.0.1:{BASE}"])
    await asyncio.sleep(1.5)

    results = []

    print("\n--- Test A: gezielt gpt-4o anfragen, MIT Token ---")
    rc, out = await ask("Was ist OWLP?", "--model", "gpt-4o",
                        "--token", "geheim123")
    print(out)
    results.append(("A: Cloud-Modell antwortet", rc == 0 and "MOCK-GPT-4o" in out))

    print("--- Test B: gezielt gpt-4o anfragen, OHNE Token (muss scheitern) ---")
    rc, out = await ask("Kostenlos rechnen bitte", "--model", "gpt-4o")
    print(out)
    results.append(("B: ohne Token abgewiesen", "MOCK-GPT-4o" not in out))

    print("--- Test C: ohne Modellwunsch (lokales Echo darf antworten) ---")
    rc, out = await ask("Irgendwer da?")
    print(out)
    results.append(("C: lokaler Knoten antwortet", rc == 0 and "ECHO:" in out))

    print("=" * 62)
    ok = all(r for _, r in results)
    for name, r in results:
        print(("  BESTANDEN  " if r else "  FEHLER     ") + name)
    print("=" * 62)
    for p in (a, b): p.terminate()
    await asyncio.gather(a.wait(), b.wait())
    await asyncio.sleep(0.2)
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    asyncio.run(main())
