# OWLP v1 ↔ v2 Kompatibilität — Stand und nächste Schritte

## Was hier ist

| Datei | Status | Was sie tut |
|---|---|---|
| `network.js` | **Getestet (Syntax + Logik-Review)** | Deine bestehende v1-Datei, additiv um Chat (§13) erweitert. WebRTC-Kern **unangetastet**. |
| `translate.js` | **Getestet — 12/12 Tests bestanden** | Reine Übersetzungslogik v1-Nachricht ↔ v2-Umschlag. Kein Netzwerk. |
| `gateway.js` | **v2-Seite getestet (echte TCP-Verbindung zu owlp2d.py), v1-Seite Stub** | Der Brückenknoten aus Spec §9. |
| `test_translate.js` | läuft mit `node test_translate.js` | 12 Fälle, inkl. der Datenschutzregel. |
| `test_gateway_integration.js` | läuft mit `node test_gateway_integration.js` (owlp2d.py muss vorher laufen) | Ende-zu-Ende-Beweis: simulierter Browser-Peer → Gateway → echtes v2-Mesh → zurück. **Tatsächlich ausgeführt, nicht nur behauptet.** |
| `USAGE-SNIPPET.md` | — | Wie die Website `network.js`s neue Chat-Funktionen aufruft. |

## Was WIRKLICH getestet wurde

- Alle Formatübersetzungen (hello, compute_request/result, chat_direct/broadcast) in beide Richtungen
- Die Datenschutzregel: `privacy:'private'`-Anfragen verlassen das v1-Netz **nachweislich nie**
- Die komplette Kette v1-Nachrichtenform → Gateway → echte TCP-Verbindung → `owlp2d.py` → echte KI-Antwort (Echo-Backend) → zurück zum richtigen v1-Peer

## Was NICHT getestet werden konnte — und warum

Der **v1-seitige WebRTC-Transport** (`V1Transport` in `gateway.js`) ist ein Stub. Um ihn echt zu machen, fehlt:

1. **Eine Node.js-WebRTC-Bibliothek** (empfohlen: `node-datachannel`, aktiv gepflegt,
   `npm install node-datachannel`). Damit verbindet sich der Gateway als
   *headless* Browser-Peer bei deinem `signaling.php` — technisch macht er
   dann exakt das, was `network.js` im Browser tut (Offer/Answer/ICE), nur
   ohne echten Browser drumherum.
2. **Eine echte Gegenstelle.** WebRTC-Verbindungsaufbau braucht STUN/ICE
   gegen einen echten zweiten Teilnehmer — das lässt sich in meiner
   Sandbox (kein Browser, kein offener Port zu deinem Server) nicht
   nachstellen. Das ist der Teil, den nur ein Test auf deinem eigenen
   Server/Entwicklungsrechner zeigen kann.

**Konkret fehlt in `V1Transport`:** die zwei Methoden `sendToV1Peer` und
`broadcastToV1` müssen echte DataChannel-Sends werden, und `onV1Message`
muss von echten `channel.onmessage`-Events gespeist werden — dieselbe
Logik, die in `network.js`s `setupChannel()` schon existiert, nur eben
serverseitig in Node statt im Browser.

## Chatfenster (neu)

`owlp-chat-widget.js` ist das eigentliche Chatfenster für die Website —
selbständig, ohne Build-Schritt, dockt an `network.js`s neue
`onChat()`/`sendChatDirect()`/`broadcastChat()`-Funktionen an.

**Vorschau ohne echtes Mesh:** Zwei Varianten:
- `demo-standalone.html` — **die empfohlene für dich**: alles in einer
  Datei, kein `import`/`export`, funktioniert per Doppelklick direkt
  aus dem Downloads-Ordner.
- `demo.html` — nutzt `<script type="module">` und lädt
  `owlp-chat-widget.js` separat nach. Das funktioniert **nur**, wenn
  die Seite über einen echten Webserver (`http://...`) läuft, nicht
  per Doppelklick (`file://...`). Browser blockieren `import` zwischen
  Modulen aus Sicherheitsgründen, sobald keine echte Serveradresse im
  Spiel ist — das Skript bricht dann lautlos ab, bevor es das
  Chatfenster einbaut, und nur der statische Hinweistext bleibt
  sichtbar. Genau das ist beim ersten Testversuch passiert. Für die
  echte, spätere Integration auf deiner Website ist das kein Problem,
  weil die Seite ohnehin über einen echten Server ausgeliefert wird —
  nur für die lokale Vorschau per Doppelklick war es die falsche Wahl.

**Echte Einbindung:**
```html
<div id="owlp-chat"></div>
<script type="module">
  import IlijaNetwork from './network.js';
  import { mountChatWidget } from './owlp-chat-widget.js';

  await IlijaNetwork.join(['compute']);   // wie bisher
  mountChatWidget('#owlp-chat', IlijaNetwork);
</script>
```

**Design-Entscheidung:** Kanalwahl als Drehknopf-Metapher (Allgemein /
Notfall) statt generischer Tabs — passend zum Funk-/Mesh-Charakter des
Projekts, nicht zum Standard-Chat-App-Look. Bernstein für aktive
Signale, Rot ausschließlich für den Notfall-Kanal reserviert, nie
dekorativ eingesetzt.

**Zwei echte Fehler beim Selbst-Review gefunden und behoben, bevor die
Datei hier ankam:** (1) Direktnachrichten landeten zunächst im selben
Log wie öffentliche Kanal-Nachrichten — das widerspräche der
Datenschutzregel, die der Gateway extra durchsetzt. Jetzt haben DMs
einen eigenen Thread pro Peer. (2) Peer-IDs und Absendernamen aus dem
Netz sind nicht vertrauenswürdig (§10) und wurden ungeprüft ins HTML
eingesetzt — jetzt konsequent escaped.

**Nicht testbar in dieser Sandbox:** ein echter Browser-Rendertest
(Puppeteer-Installation scheiterte an der Netzwerk-Erlaubnisliste der
Sandbox). Syntax und Zustandslogik sind geprüft, das visuelle Ergebnis
solltest du dir in `demo.html` selbst ansehen, bevor es auf die
eigentliche Website kommt.

1. `npm install node-datachannel` auf deinem Server
2. `V1Transport` durch eine echte Klasse ersetzen, die sich exakt wie
   ein v1-Browser-Peer bei `signaling.php` registriert (`connectToPeer`-
   Logik aus `network.js`, nur mit `node-datachannel` statt
   `RTCPeerConnection`)
3. `gateway.js` neben `owlp2d.py` auf demselben Server laufen lassen
4. Erst dann: ein echter Browser-Tab (die Website) verbindet sich normal
   per WebRTC — der Gateway ist für ihn nur ein weiterer, unauffälliger
   Peer im Netz

Die Übersetzungslogik selbst (der fehleranfälligste Teil, siehe die
BBS-Storage-Fehler von vorhin) ist bereits geprüft. Was fehlt, ist reine
Verkabelung — kein Design-Risiko mehr.
