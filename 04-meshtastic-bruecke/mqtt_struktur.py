"""Hoert 90 s am oeffentlichen Meshtastic-MQTT-Server mit und protokolliert die
STRUKTUR der Nachrichten — nicht ihren Inhalt.

Zweck: Die Feld-Zuordnung in meshtastic_bridge.py (Zeile 755 ff.) steht laut
Kommentar "nach bester Dokumentationslage" und ist nie gegen echten Verkehr
geprueft worden. Genau das passiert hier.

Persoenliche Inhalte werden absichtlich nur gekuerzt und gezaehlt ausgegeben.
"""
import collections, json, time
import paho.mqtt.client as mqtt

REGION = "EU_868"
TOPIC  = f"msh/{REGION}/2/json/#"
DAUER  = 90

typen      = collections.Counter()
felder     = collections.Counter()
kanaele    = collections.Counter()
sender_art = collections.Counter()
beispiel_text = None
beispiel_roh  = None
gesamt = 0


def art_der_id(wert):
    s = str(wert)
    if s.startswith("!"):                      return "!-Praefix"
    if s.isdigit():                            return "Dezimalzahl"
    if all(c in "0123456789abcdefABCDEF" for c in s): return "Hex ohne Praefix"
    return "anderes"


def on_connect(c, u, f, rc, props=None):
    print(f"[mit] verbunden, abonniere {TOPIC}", flush=True)
    c.subscribe(TOPIC)


def on_message(c, u, msg):
    global gesamt, beispiel_text, beispiel_roh
    gesamt += 1
    try:
        d = json.loads(msg.payload.decode("utf-8", errors="ignore"))
    except Exception:
        typen["<kein JSON>"] += 1
        return
    typen[d.get("type", "<ohne type>")] += 1
    for k in d:
        felder[k] += 1
    if "sender" in d:
        sender_art["sender: " + art_der_id(d["sender"])] += 1
    if "from" in d:
        sender_art["from: " + art_der_id(d["from"])] += 1

    teile = msg.topic.split("/")
    kanaele[teile[4] if len(teile) >= 5 else "<kein Kanal im Topic>"] += 1

    if d.get("type") == "text" and beispiel_text is None:
        beispiel_roh = {k: (v if k != "payload" else "<gekuerzt>") for k, v in d.items()}
        p = d.get("payload")
        t = p.get("text") if isinstance(p, dict) else p
        beispiel_text = (str(t)[:40] + "…") if t else None
        print(f"[mit] erste Textnachricht: topic={msg.topic}", flush=True)


cl = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
cl.username_pw_set("meshdev", "large4cats")
cl.on_connect, cl.on_message = on_connect, on_message
cl.connect("mqtt.meshtastic.org", 1883, keepalive=60)
cl.loop_start()
time.sleep(DAUER)
cl.loop_stop()

print("\n" + "=" * 60)
print(f"{gesamt} Nachrichten in {DAUER} s  ({gesamt/DAUER*60:.0f}/min)")
print("\nTypen:")
for k, v in typen.most_common():
    print(f"   {v:5d}  {k}")
print("\nFelder im JSON:")
for k, v in felder.most_common():
    print(f"   {v:5d}  {k}")
print("\nKanaele aus dem Topic:")
for k, v in kanaele.most_common(12):
    print(f"   {v:5d}  {k}")
print("\nForm der Absender-IDs  (die offene Frage aus CLAUDE.md Paragraph 7):")
for k, v in sender_art.most_common():
    print(f"   {v:5d}  {k}")
print("\nBeispiel einer Textnachricht (Inhalt gekuerzt):")
print("   ", json.dumps(beispiel_roh, ensure_ascii=False) if beispiel_roh else "keine empfangen")
print("    Text:", beispiel_text)
