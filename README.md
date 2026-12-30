# OWLP — Open WebLLM Protocol

OWLP baut Resilienz für Kommunikation und Wissen.
Für den Fall dass die gewohnte Infrastruktur wegfällt.

Resilienz bedeutet: ein System das nach einem Schock nicht kollabiert,
sondern sich anpasst und weiterfunktioniert. Das ist kein Versprechen.
Das ist Ingenieursarbeit.

---

Ich habe einen USB-Stick gebaut der in einem Dorf ohne Internet
Chat, offline KI und Wikipedia zur Verfügung stellt.
Ohne Installation. Ohne Konto. Auf jedem Gerät.

Das ist keine Übertreibung. Das ist beweisbar. Das kann man anfassen.

Was daraus werden könnte — das entscheiden nicht wir.
Das entscheiden die Menschen die es benutzen.

Die Aufgabe war den Stick zu bauen. Nicht die Zukunft vorherzusagen.

---

## Was der Genesis-Stick ist

Der Genesis-Stick ist ein **normaler USB-Speicherstick** — kein spezielles Gerät,
kein eingebauter Computer, kein WLAN-Chip.

Er wird in einen **vorhandenen Computer** gesteckt: einen alten Laptop, einen
Raspberry Pi der schon im Schrank liegt, einen Desktop-PC, einen Mac.
Dieser Computer bringt seinen eigenen WLAN-Chip mit — oder hängt bereits
in einem Heimnetz per Kabel oder WLAN.

```
[USB-Stick]  →  einstecken in  →  [vorhandener Laptop / PC / Pi]
  Software                              bringt WLAN bereits mit
  KI-Modell                             ↓
  Wikipedia                        macht OWLP-Hotspot auf
                                   oder nutzt bestehendes Heimnetz
```

Der Stick kostet als leerer Speicherstick **5–10 €**.
Der Computer ist bereits vorhanden.

## Was auf dem Stick ist

- **Chat** — Browser-zu-Browser, kein Internet nötig
- **Offline-KI** — antwortet auf Fragen, läuft lokal
- **Wikipedia** — vollständig offline, auf Deutsch
- **Signaling-Server** — läuft lokal, kein Cloud-Dienst
- **Stick-Discovery** — findet andere Sticks im Netz automatisch

## Was der Stick braucht

- Einen vorhandenen Computer: Laptop, Desktop, Mac oder Raspberry Pi
- Python 3.8 oder neuer
- Beim ersten Start einmalig Internet (für Modell und Wikipedia) — oder einen vorbereiteten Stick
- Danach: nichts mehr

## Wie man anfängt

```
python 05-genesis-stick/SETUP.py
```

Das war es.

---

## Ordnerstruktur

```
01-ionos-webserver/     — Live-Version auf innobytix-it.de
02-owlp-v2-nativ/       — Nativer Python-Knoten (Pi, PC, Laptop)
03-v1-v2-bruecke/       — Verbindet Browser-Netz mit nativem Netz
04-meshtastic-bruecke/  — LoRa-Funk-Anbindung (wartet auf Hardware)
05-genesis-stick/       — SETUP, START, Admin, Signaling
06-spec-und-ethos/      — Spezifikation, Hintergrund, Dokumentation
web/                    — Browser-Frontend (index.html, network.js)
modelle/                — KI-Modelle (.gguf)
wissen/                 — Wikipedia-Archive (.zim)
tools/                  — llama.cpp und kiwix-tools (alle Plattformen)
```

## Was funktioniert

- Browser-Chat direkt (WebRTC) — getestet
- Verschlüsselte Rückfallebene (ECDH + AES-256-GCM) — getestet
- Plaintext-Relay für lokale Netze ohne HTTPS — implementiert
- Offline-KI mit llama.cpp — implementiert
- Wikipedia offline mit kiwix-serve — implementiert
- **RAG: Antworten aus dem Archiv statt aus dem Modell — implementiert**
- **Schnellsuche: Archivauszug ganz ohne Sprachmodell — implementiert**
- **Getrenntes Medizin-Archiv, bei medizinischen Fragen bevorzugt — implementiert**
- Automatische Plattformerkennung (Windows / macOS / Linux / ARM) — implementiert
- Hardware-adaptive Modellauswahl (RAM + GPU) — implementiert
- Stick-Discovery und Föderation über `registry.json` — implementiert
- Selbst-Installation auf Festplatte — implementiert

## Skalierung

**Faustregel: 1 Genesis Stick pro 200–500 Meter.**

Ein Stick versorgt einen Radius von 200–500m — nicht wegen der WLAN-Reichweite,
sondern als Planungsregel für Ausfallsicherheit und Netzqualität.

```
Dichtes Stadtgebiet:   1 Stick alle 200–300m
Wohngebiete:           1 Stick alle 300–500m
Ländlich / Randgebiet: 1 Stick alle 500m+
```

Sticks kennen sich gegenseitig über `registry.json` und federieren automatisch.
Fällt ein Stick aus, kommunizieren die Viertel über die verbleibenden Sticks weiter.

| Stadtgröße | Einwohner | Sticks (Richtwert) |
|---|---|---|
| Dorf | 1.000 | 2–5 |
| Kleinstadt | 10.000 | 20–35 |
| Mittelstadt | 60.000 | 80–120 |
| Großstadt | 500.000 | 600–900 |

Menschen verbinden ihre Router als Repeater mit dem nächsten Nachbar —
per LAN-Kabel oder WLAN-Brücke. Das Netz wächst organisch, Stick für Stick.

**Was das in Hardware bedeutet** — pro Planungszone (1 Stick, ~300m Radius):

```
1    Genesis-Stick-Computer   (USB-Stick in vorhandenem Laptop/PC/Pi —
                               Signaling-Server + WLAN des Hostgeräts)
~20  Router als Repeater      (normale Heimrouter im Bridge-Modus, bereits vorhanden)
```

Richtwert: **1 Stick-Computer pro 20 Router/Repeater**

Hochgerechnet auf die ganze Stadt:

| Stadtgröße | Einwohner | Sticks | Router als Repeater |
|---|---|---|---|
| Dorf | 1.000 | 2–5 | 40–100 |
| Kleinstadt | 10.000 | 20–35 | 400–700 |
| Mittelstadt | 60.000 | 80–120 | 1.600–2.400 |
| Großstadt | 500.000 | 600–900 | 12.000–18.000 |

**Das Entscheidende:** Die Router existieren bereits in jedem Haushalt.
Kein neues Gerät nötig — nur eine geänderte Einstellung.

Android-Smartphones können ebenfalls als Repeater dienen: WLAN mit dem Netz verbinden
und gleichzeitig den eigenen Hotspot aktivieren — kein App, nur Boardmittel.
(iPhone unterstützt das nicht — iOS erlaubt keine gleichzeitige WLAN-Verbindung und Hotspot.)

## Stromversorgung — vollständig autark

Zwei Komponenten des Netzes laufen ohne Steckdose:

**Meshtastic (LoRa-Funk-Brücken zwischen Vierteln)**

```
Stromverbrauch:  ~10 mA Durchschnitt (Sleep-Modus zwischen Sendungen)
18650-Akku:      3.000 mAh ÷ 10 mA = 300 Stunden ≈ 12 Tage ohne Sonne
Solarpanel 1W:   reicht dauerhaft — Monate, theoretisch unbegrenzt
```

Ein Meshtastic-Gerät (~25 €) mit einem winzigen Solarpanel (~5 €) und einem
handelsüblichen Akku läuft wartungsfrei solange die Sonne scheint.

**Raspberry Pi Zero 2W (als Stick-Computer)**

```
Stromverbrauch:  ~0,5 W Durchschnitt (Signaling-Server, kein Display)
Powerbank 10Ah:  37 Wh ÷ 0,5 W = 74 Stunden ≈ 3 Tage ohne Sonne
Solarpanel 5W:   reicht dauerhaft — Monate
```

**Was das bedeutet:**

Ein vollständiger OWLP-Knoten — Pi Zero als Signaling-Server, Meshtastic als
Funk-Brücke zum Nachbarviertel — läuft mit einem 5W-Solarpanel das kleiner
ist als ein DIN-A4-Blatt. Fensterbank reicht. Kein Elektriker. Kein Generator.

| Komponente | Gerät | Akku | Solar | Laufzeit (ohne Sonne) |
|---|---|---|---|---|
| Meshtastic-Brücke | ~25 € | 18650 (~5 €) | 1W (~5 €) | 12 Tage |
| Signaling-Server | Pi Zero 2W (~18 €) | Powerbank 10Ah (~20 €) | 5W (~10 €) | 3 Tage |

---

## Was noch aussteht

- Meshtastic / LoRa-Brücke (wartet auf Hardware, ~25 €)
- Peer Exchange (dezentrale Knotenliste ohne Single Point of Failure)
- Transport-Module im Browser (`transportBus` steht, trägt noch keinen Verkehr)
- Vereinheitlichung der Konstanten über alle Brücken hinweg
  (LoRa-Limit, Kanalnamen, TTL — siehe `ANHANG-F`, §F.10)

**Ehrliche Einschränkung zur KI:** Findet das Archiv zu einer Frage
nichts, antwortet das Modell wieder aus seinem Trainingswissen — dann
kann es irren. Geräte mit Modellen unter 7 Milliarden Parametern teilen
ihre Rechenleistung deshalb nicht mit dem Netz; lokal bleiben sie voll
nutzbar. In einer Krise ist keine Antwort sicherer als eine falsche.

---

## Lizenz

GNU Affero General Public License v3 — siehe `LICENSE`

Wer OWLP verändert und betreibt, muss den Quellcode offenlegen.
Kein proprietärer Fork. Kein zentraler Dienst ohne Quelltextzugang.
Das Netz bleibt offen — für jeden, für immer.

---

*Manuel Person, InnoBytix-IT, Offenburg, 2026*
