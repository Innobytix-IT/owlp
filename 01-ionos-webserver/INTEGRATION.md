# Einbindung in die echte Website

## Voraussetzung

Diese Dateien müssen alle im selben Ordner auf deinem Webserver liegen
(dort, wo aktuell schon `network.js`, `signaling.php`, `registry.json`
liegen):

- `network.js` (ersetzt deine bisherige Version — nur Ergänzungen, siehe unten)
- `owlp-chat-widget.js` (neu)

`demo.html` / `demo-standalone.html` müssen NICHT auf den Server —
die waren nur zum lokalen Anschauen.

## Schritt 1: network.js ersetzen

Deine bisherige `network.js` auf dem Server durch die neue Version aus
diesem Paket ersetzen. Alle bisherigen Funktionen (`join`, `broadcast`,
`requestCompute`, …) verhalten sich exakt gleich wie vorher — nichts
Bestehendes wurde geändert, nur ergänzt. Der bestehende Code deiner
Website, der `IlijaNetwork` schon nutzt, funktioniert unverändert weiter.

## Schritt 2: Wo auf der Seite soll das Fenster erscheinen?

Irgendwo im HTML deiner Seite, an der Stelle, wo das Chatfenster
sichtbar sein soll:

```html
<div id="owlp-chat"></div>
```

Das kann z. B. eine Ecke der Seite sein, ein eigener Bereich, oder in
ein bestehendes Panel eingebettet — einfach ein leeres `<div>` mit
dieser `id` an der gewünschten Stelle im Layout platzieren.

## Schritt 3: Das Fenster andocken

Suche in deinem bestehenden Seiten-Code die Stelle, an der aktuell
schon `IlijaNetwork.join(...)` aufgerufen wird (das passiert vermutlich
beim Laden der Seite, um dem Netz beizutreten). Direkt danach:

```html
<script type="module">
  import IlijaNetwork from './network.js';
  import { mountChatWidget } from './owlp-chat-widget.js';

  // Falls hier schon ein join()-Aufruf existiert, NICHT doppelt
  // aufrufen — nur die Zeile mountChatWidget(...) ergänzen:
  await IlijaNetwork.join(['compute']);

  mountChatWidget('#owlp-chat', IlijaNetwork);
</script>
```

Wichtig: `mountChatWidget` muss **nach** `join()` aufgerufen werden
(oder zumindest, nachdem `network.js` geladen ist) — die Reihenfolge
im Beispiel oben ist bereits richtig.

## Schritt 4: Testen

1. Seite auf dem echten Server (nicht per Doppelklick!) öffnen
2. Zwei Browser-Tabs oder zwei Geräte gleichzeitig auf die Seite —
   nach ein paar Sekunden sollten sich beide im Chatfenster als
   "verbunden" zeigen (die Zahl oben rechts im Fenster steigt)
3. Eine Nachricht in "Allgemein" senden — sollte im anderen Tab
   erscheinen
4. Zu "Notfall" wechseln, testen, dass es rot wird und getrennt vom
   allgemeinen Verlauf bleibt

## Falls etwas nicht auf Anhieb klappt

- **Fenster erscheint gar nicht:** Browser-Konsole öffnen (F12) und
  nach roten Fehlermeldungen suchen. Meist entweder ein falscher
  Dateipfad in den beiden `import`-Zeilen, oder `network.js` und
  `owlp-chat-widget.js` liegen nicht im selben Ordner wie erwartet.
- **"0 verbunden" bleibt dauerhaft stehen:** das ist ein
  WebRTC-Verbindungsproblem, hat mit dem Chatfenster selbst nichts zu
  tun — dieselbe Fehlerklasse, die schon vor der Chat-Erweiterung
  bestand, falls Nutzer sich nicht finden.
- **Schriftart sieht anders aus als in der Vorschau:** die Google-Fonts-
  Zeilen (IBM Plex Mono/Sans) waren nur in den Demo-Dateien, nicht in
  `owlp-chat-widget.js` selbst. Für die echte Seite entweder dieselben
  `<link>`-Zeilen aus `demo.html` in den `<head>` deiner Seite
  übernehmen, oder das Fenster fällt automatisch auf eine
  System-Schriftart zurück (funktioniert, sieht nur weniger nach
  Funkgerät aus).
