#!/usr/bin/env python3
"""
inject_test_message.py — simuliert EINE Meshtastic-Nachricht, ganz
ohne echtes Funkgerät oder Internet-Verbindung zu Meshtastic.

Zweck: die komplette Kette owlp2d.py -> v1<->v2-Gateway -> echte
Website testen, ohne dass ein echtes Meshtastic-Geraet noetig ist.

Braucht NUR Python-Standardbibliothek — kein pip install noetig.

Verwendung:
  python3 inject_test_message.py --owlp-port 4712
  python3 inject_test_message.py --owlp-port 4712 --text "Eigener Test" --sender "Testperson"
"""

import argparse
import asyncio
import json
import os


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--owlp-host", default="127.0.0.1")
    ap.add_argument("--owlp-port", type=int, default=4712)
    ap.add_argument("--text", default="Testnachricht — simuliert, kein echtes Funkgeraet noetig")
    ap.add_argument("--sender", default="!simuliert01")
    args = ap.parse_args()

    print(f"Verbinde mit owlp2d.py auf {args.owlp_host}:{args.owlp_port} ...")
    reader, writer = await asyncio.open_connection(args.owlp_host, args.owlp_port)

    node_id = f"node-injecttest-{os.urandom(3).hex()}"
    hello = {
        "v": 2, "type": "hello", "msg_id": os.urandom(4).hex(),
        "src": node_id, "dst": "*", "ttl": 1,
        "body": {"node_id": node_id, "capabilities": [], "models": [],
                 "encodings": ["json"], "tps": 0},
    }
    payload = json.dumps(hello).encode("utf-8")
    writer.write(len(payload).to_bytes(4, "big") + payload)
    await writer.drain()
    await asyncio.sleep(0.3)

    envelope = {
        "v": 2, "type": "chat_broadcast", "msg_id": os.urandom(4).hex(),
        "src": node_id, "dst": "*", "ttl": 8,
        "body": {"channel": "meshtastic", "sender_name": args.sender, "text": args.text},
    }
    payload = json.dumps(envelope).encode("utf-8")
    writer.write(len(payload).to_bytes(4, "big") + payload)
    await writer.drain()

    print(f"Gesendet: [{args.sender}] {args.text}")
    print("Schau jetzt im Mesh-Funk-Fenster deiner Website im Reiter"
          " 'Meshtastic' nach, ob die Nachricht ankommt.")

    await asyncio.sleep(0.5)
    writer.close()


if __name__ == "__main__":
    asyncio.run(main())
