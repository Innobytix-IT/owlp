import importlib.util, re
PFAD = r"D:\OWLP\TEST_FRISCH\OWLP_komplett\04-meshtastic-bruecke\meshtastic_bridge.py"
spec = importlib.util.spec_from_file_location("mb", PFAD)
mb = importlib.util.module_from_spec(spec); spec.loader.exec_module(mb)

quelle = open(PFAD, encoding="utf-8").read()
i = quelle.index("class SerialTransport")
q = quelle[i:quelle.index("\nclass ", i+10)]

ok=fail=0
def p(n,b,i=""):
    global ok,fail
    if b: print(f"  OK  {n}"); ok+=1
    else: print(f"FAIL  {n}  {i}"); fail+=1

print("--- Starke Referenzen auf alle pubsub-Empfaenger ---")
p("handler wird festgehalten", "self._handler = handler" in q)
p("connection.lost wird abonniert", '"meshtastic.connection.lost"' in q)
p("connection.established wird abonniert", '"meshtastic.connection.established"' in q)
p("auch deren Empfaenger werden festgehalten",
  "self._verbindung_verloren = verbindung_verloren" in q and
  "self._verbindung_steht = verbindung_steht" in q)

print("\n--- Verbindungsverlust: melden und beheben ---")
p("Waechter-Schleife vorhanden", "_ueberwachen" in q)
p("Waechter wird gestartet", "self._wachthund.start()" in q)
p("Verlust wird laut gemeldet", "VERBINDUNG ZUM FUNKGERAET VERLOREN" in q)
p("Wiederverbindung mit wachsender Wartezeit", "min(wartezeit * 2, 60)" in q)
p("stop() beendet den Waechter", "self._beenden = True" in q)

print("\n--- Senden ohne Verbindung meldet Fehlschlag ---")
t = mb.SerialTransport.__new__(mb.SerialTransport)
t.iface = None; t._verbunden = False; t.letzter_fehler = ""
p("send_text liefert False", t.send_text("x") is False)
p("und nennt den Grund", "Waechter" in t.letzter_fehler, t.letzter_fehler)

print("\n--- Ausnahme im Weitergabepfad wird gemeldet ---")
p("try/except um on_receive", "Weitergabe fehlgeschlagen" in q)

print("\n--- Der MQTT-Zweig bleibt unberuehrt ---")
mq = quelle[quelle.index("class MqttTransport"):]
p("MQTT nutzt weiterhin client.on_message", "self.client.on_message = on_message" in mq)

print("\n--- Adressierung vom Funk: [OWLP:kennung] ---")
f = mb.empfaenger_aus_text
p("erkennt die Kennung und trennt sie ab",
  f("[OWLP:6c73191e] Tomaten gegen Eier?") == ("6c73191e", "Tomaten gegen Eier?"))
p("Kleinschreibung des Schluesselworts (Autokorrektur)",
  f("[owlp:6c73191e] Text")[0] == "6c73191e")
p("Grossbuchstaben in der Kennung werden normalisiert",
  f("[OWLP:6C73191E] Text")[0] == "6c73191e")
p("fuehrende Leerzeichen stoeren nicht", f("  [OWLP:6c73] Text")[0] == "6c73")
p("ohne Leerzeichen dahinter", f("[OWLP:6c73191e]Text") == ("6c73191e", "Text"))
# Ohne Praefix MUSS es ein Rundruf bleiben — sonst wuerde eine gewoehnliche
# Funknachricht plotzlich privat zugestellt und die uebrigen saehen sie nie.
p("ohne Praefix bleibt es ein Rundruf", f("Hallo an alle") == (None, "Hallo an alle"))
p("Praefix mitten im Text zaehlt nicht",
  f("Frage an [OWLP:6c73191e] wer hat Wasser")[0] is None)
p("ungueltige Zeichen ergeben keine Adresse", f("[OWLP:xyz!] Text")[0] is None)
p("leerer Text stuerzt nicht ab", f("") == (None, ""))
p("None stuerzt nicht ab", f(None)[0] is None)

print("\n--- Das Praefix ist eine Adresse, kein Ausweis ---")
# Die Kennzeichnung als Schmalband darf NIE davon abhaengen, ob adressiert
# wurde. Eine Direktnachricht aus dem Funk ist genauso unsigniert wie ein
# Rundruf von dort — sie landet nur in einem privaten Verlauf, wo die
# Erwartung an Echtheit hoeher ist.
h = quelle[quelle.index("class OwlpHttpUplink"):]
p("'to' wird nur gesetzt, wenn ein Empfaenger erkannt wurde",
  'if empfaenger:\n            nutzlast["msg"]["to"] = empfaenger' in h)
p("schmalband bleibt unbedingt gesetzt", '"schmalband":  True,' in h)
p("link narrowband bleibt unbedingt gesetzt", '"link":        "narrowband",' in h)
p("Fehladressierung wird zurueckgemeldet, nicht verschwiegen",
  'nicht erreichbar' in h and 'zustellung") == "kanal"' in h)

print("\n--- Beide Uplinks haben dieselbe Form ---")
# Sie haengen am selben Aufrufer (on_mesh_receive). Ein Unterschied in der
# Signatur kostete am 04.08.2026 den ganzen Weg Funk -> Browser.
import inspect
a = inspect.signature(mb.OwlpUplink.send_chat).parameters.keys()
b = inspect.signature(mb.OwlpHttpUplink.send_chat).parameters.keys()
p("gleiche Parameternamen", list(a) == list(b), f"{list(a)} vs {list(b)}")

print(f"\n{ok} bestanden, {fail} fehlgeschlagen")
