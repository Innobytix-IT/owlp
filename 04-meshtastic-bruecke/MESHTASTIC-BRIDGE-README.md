# OWLP v2 ↔ Meshtastic Brücke

## Was das ist

`meshtastic_bridge.py` verbindet dein OWLP-v2-Mesh mit dem Meshtastic-
LoRa-Netz — genau dem System, das z. B. die Gemeinde Am Mellensee
(Brandenburg) bereits für Krisenkommunikation ohne Internet einsetzt.

Zwei unabhängige Wege dorthin, wähl mit `--transport`:

| Transport | Braucht Internet? | Braucht eigene Hardware? | Wofür |
|---|---|---|---|
| `serial` | **Nein** | Ja, ein Meshtastic-Funkgerät per USB | Der echte Ernstfall-Weg |
| `mqtt` | Ja | Nein | Testen ohne Hardware, heute |

Beide speisen in denselben laufenden `owlp2d.py`-Knoten ein — auf
einem eigenen Kanal `meshtastic`, getrennt von `general`/`notfall`,
damit nichts vermischt wird.

## Was wirklich getestet wurde

- Das Paket-Format für empfangene Meshtastic-Textnachrichten wurde
  **im echten Bibliothekscode nachgeschlagen**, nicht geraten:
  `packet['decoded']['text']` für den Inhalt, `packet['fromId']` für
  den Absender — bestätigt in `meshtastic/__init__.py` der offiziellen
  Bibliothek.
- Die komplette Kette **Meshtastic-Nachricht → Brücke → echter
  `owlp2d.py`-Knoten → sichtbares Log** wurde tatsächlich durchgespielt
  (mit einer simulierten Nachricht, da mir kein echtes Funkgerät und
  keine Live-Verbindung zum öffentlichen Server zur Verfügung stehen).
- `owlp2d.py` protokolliert jetzt eingehende Chat-Nachrichten sichtbar
  (`[chat/meshtastic] Absender: Text`) — das fehlte vorher, ein
  Knoten ohne Browser-Oberfläche hätte Chat-Verkehr sonst unsichtbar
  nur weitergeleitet, nie angezeigt.

## Was NICHT getestet werden konnte

1. **Die echte serielle Verbindung zu einem physischen Meshtastic-
   Gerät.** Das geht nur mit echter Hardware bei dir vor Ort.
2. **Die echte Verbindung zum öffentlichen `mqtt.meshtastic.org`.**
   Der Server liegt außerhalb der Netzwerk-Erlaubnisliste meiner
   Sandbox.
3. **Das genaue JSON-Feldformat der MQTT-Nachrichten.** Die
   Dokumentation beschreibt die Grundstruktur, aber ich konnte keine
   echte Beispielnachricht einsehen. Der Code parst defensiv (mehrere
   plausible Feldnamen), aber das solltest du beim ersten echten Test
   mit `mosquitto_sub` oder ähnlichem gegenprüfen — die Stelle dafür
   ist klar markiert in `MqttTransport.on_message`.

## Verwendung

**Mit echtem Meshtastic-Gerät (der Weg für den Ernstfall):**
```
python3 meshtastic_bridge.py --transport serial --owlp-port 4712
```
Ohne `--device` sucht die Bibliothek automatisch nach einem
angeschlossenen Gerät. Sende- UND Empfangsrichtung sind aktiv — es ist
deine eigene Hardware, niemand sonst ist betroffen.

**Mit dem öffentlichen Server (auch zum Testen ohne eigene Hardware nutzbar):**
```
python3 meshtastic_bridge.py --transport mqtt --owlp-port 4712 --allow-send
```
Ohne `--allow-send` läuft die MQTT-Brücke nur lesend. Mit `--allow-send`
sendet sie auch — dann gilt: mindestens 30 Sekunden Abstand zwischen
gesendeten Nachrichten (fest im Code, schützt sowohl das geteilte
öffentliche Netz als auch dich selbst vor versehentlichem Fluten).
Ob eine gesendete Nachricht tatsächlich ein echtes Funkgerät erreicht,
hängt zusätzlich davon ab, ob irgendwo ein Meshtastic-Gerät mit einem
Kanal namens "mqtt" und aktiviertem Downlink existiert — das ist keine
Garantie, nur eine Möglichkeit. Für zuverlässiges beidseitiges Senden
und Empfangen ist der `serial`-Transport (echtes Gerät per USB) der
richtige Weg — der ist von Haus aus voll zweiseitig, ohne Einschränkung.

## Die v1↔v2-Brücke (echtes WebRTC, kein Platzhalter mehr)

`v1_webrtc_gateway.js` ersetzt den früheren Platzhalter aus `gateway.js`
durch eine echte WebRTC-Verbindung — via `node-datachannel`s
Browser-kompatiblem Polyfill, sodass fast derselbe Code wie in deiner
echten `network.js` läuft, nur als eigenständiger Node.js-Prozess statt
im Browser.

**Was tatsächlich getestet wurde, mit echtem WebRTC (nicht simuliert):**
- Zwei echte `RTCPeerConnection`-Objekte, echte Angebots-/Antwort-
  Aushandlung, echter Kontakt zu Googles STUN-Server, ein wirklich
  geöffneter Datenkanal, eine Nachricht, die tatsächlich ankam.
- Der komplette Weg: simulierte Meshtastic-Nachricht → `owlp2d.py` →
  Übersetzer → **echte WebRTC-Verbindung** → simulierter
  Website-Besucher — lief tatsächlich durch, mit dem exakten
  Absendernamen erhalten.
- Ein echter WebRTC-"Glare"-Fehler (beide Seiten verbinden sich
  gleichzeitig) wurde dabei gefunden und behoben — dieselbe
  "höflich/unhöflich"-Regel wie in deiner echten `network.js`, die beim
  ersten Portieren vergessen wurde.
- Gegengetestet gegen `mock_signaling.js`, das den JSON-Vertrag deiner
  echten `signaling.php` exakt nachbildet (gleiche Aktionen, gleiche
  Feldnamen, gleiche Antwortstruktur).

**Was NICHT getestet werden konnte:**
- Die Verbindung zu deiner **echten** `signaling.php` — die liegt
  außerhalb der Netzwerk-Erlaubnisliste meiner Sandbox. Der Vertrag ist
  exakt nachgebildet, aber der letzte Schritt („funktioniert es wirklich
  mit deinem echten Server“) bräuchte einen Test bei dir.
- Eine Verbindung zu einem echten Browser-Tab (nur simulierte
  Gegenstellen getestet, wenn auch mit echtem WebRTC-Protokoll).

**Starten (auf einem Rechner, auf dem `owlp2d.py` bereits läuft):**
```
npm install node-datachannel
python3 owlp2d.py run --name gwbase --tcp-port 4712 --backend echo
node run_v1_v2_gateway.js --signaling https://innobytix-it.de/eulennetzwerk/signaling.php --owlp-port 4712
```
Läuft NICHT auf deinem PHP-Webserver — braucht Node.js, läuft auf
deinem PC, einem Pi, oder einem separaten kleinen Server, meldet sich
bei deiner echten `signaling.php` einfach wie ein normaler
Website-Besucher an.



OWLP komplett unabhängig von Meshtastic-Firmware, direkt auf LoRa-
Funkchips — das ist bewusst NICHT Teil dieser Datei. Das wäre ein
eigenes, deutlich größeres Projekt: im Kern Meshtastics eigene,
jahrelange Funk-Arbeit nachbauen. Der speicherfeste Kern aus Anhang A
der Spezifikation (für 8-Bit-Hardware ohne `malloc`) wäre die richtige
Grundlage dafür, sobald es so weit ist.
