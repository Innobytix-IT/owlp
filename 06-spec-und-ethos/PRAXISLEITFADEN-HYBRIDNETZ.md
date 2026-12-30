# Praxisleitfaden: Hybride Netzstrukturen und Infrastruktur-Reaktivierung

*Ergänzung zur Hardware-Arche und zur OWLP-v2-Spezifikation.*
*Dieses Dokument beschreibt die praktische Umsetzung von Behelfsnetzwerken unter Ausnutzung bestehender, passiver Infrastrukturen sowie stromsparender Abfragetechniken.*

---

## 0. Die zwei Betriebsebenen — Grundlage für alle weiteren Entscheidungen

Bevor man in Netzstrukturen und Hardware denkt, muss klar sein,
was das System leisten soll. Es gibt zwei eigenständige Ebenen,
die unabhängig voneinander betrieben werden können.

**Ebene 1 — Sofortkommunikation (immer verfügbar)**

Minimale Voraussetzung: ein Pi, ein WLAN-Router, Smartphones.
Optional: ein Meshtastic-Gerät als Brücke nach draußen.

Menschen kommunizieren miteinander — intern im Dorf über Browser,
regional über Funk. Kein Modell, kein Rechenaufwand, keine
Latenz. Diese Ebene ist der wichtigere Teil, weil sie für jeden
funktioniert, sofort und ohne Vorkenntnisse.

**Ebene 2 — Verteilte KI (wenn Rechenleistung verfügbar ist)**

Zusätzliche Voraussetzung: mindestens ein Gerät mit geladenem
Sprachmodell im lokalen Netz, Helfer-Schalter aktiviert.
Kein Meshtastic nötig, kein Internet nötig.

Jemand stellt eine Frage im Chatfenster — ein Gerät mit Modell
beantwortet sie automatisch im KI-Kanal. Medizin, Landwirtschaft,
Technik, Überlebensplanung: die kristallisierte Erfahrung der
Menschheit, abrufbar ohne Verbindung nach außen.

Sind mehrere geeignete Geräte im Netz, verteilt OWLP die Last
automatisch. Wer fragt, muss nicht wissen, wer oder was antwortet.

**Praktische Konsequenz:**

Plane zuerst Ebene 1. Sie kostet wenig, funktioniert sofort und
hilft sofort. Plane Ebene 2 als Erweiterung — ein einzelner
ausgemusterter Gaming-Laptop mit SSD und 16 GB RAM kann ein 7B-
Modell betreiben und reicht für ein ganzes Dorf.

---

## 1. Das hierarchische 3-Schichten-Netzwerk

Um die physikalischen Grenzen von Reichweite, Bandbreite und Energiebedarf in einem Krisenszenario zu bewältigen, wird das Kommunikationsnetzwerk in drei logische, ineinandergreifende Schichten unterteilt:

| Schicht | Technologie | Reichweite | Netto-Bandbreite | Primärer Verwendungszweck |
|---|---|---|---|---|
| **Schicht 1: Lokal** | Ethernet, lokales WLAN, verdrillte Kupferadern | < 500 m | 10 – 300 Mbit/s | Pipeline-Parallelismus (§12), lokaler Datenaustausch, Weitertragen von Speicher-Abbildern |
| **Schicht 2: Regional** | Richtfunk (Point-to-Point, 2,4 / 5 GHz) | 1 – 15 km | 10 – 100 Mbit/s | Verbindung von Dorf-Inseln, talschaftsweiter Pipeline-Parallelismus bei freier Sicht |
| **Schicht 3: Weitverkehr** | LoRa-Funk (Meshtastic-Standard) | 5 – 30 km | ~ 100 – 500 Byte/s | Ausfallsichere Textkoordination, Notfallkanäle, Übermittlung kompakter Abfragen |

---

## 2. Reaktivierung von "Dark Copper" (Stillgelegte Erdkabel)

Bestehende, passive Kupfer-Doppeladern der ehemaligen Telekommunikationsnetze (Hausanschluss-APL zu Straßenverteiler-KVz) bieten einen hervorragenden Schutz gegen Witterung und physische Einwirkungen. 

### 2.1 Identifikation unbeschrifteter Leitungen (9V-Zungentest)
In nicht dokumentierten Verteilerkästen müssen die Adernpaare den jeweiligen Häusern zugeordnet werden. Dies kann ohne elektronische Prüfgeräte mit einer analogen Methode geschehen:

1. **Einspeisung:** Im Keller des Zielhauses (APL) wird eine handelsübliche 9-Volt-Gleichstrom-Blockbatterie an das zu prüfende Adernpaar angeschlossen.
2. **Vorfilterung:** Am Straßenverteiler (KVz) streicht der Techniker mit einem leicht angefeuchteten Finger über die Kontakte der LSA-Leisten. Ein feines Kribbeln grenzt die Suche ein.
3. **Verifizierung:** Das verdächtige Adernpaar wird kurz an die Zungenspitze gehalten. Das durch die Elektrolyse des Speichels entstehende, charakteristische metallisch-saure Prickeln bestätigt den physischen Durchgang zum Haus.
4. **Sicherheits- und Staubschutz-Alternativen:** Falls der direkte Kontakt vermieden werden soll, können eine einfache Leuchtdiode (LED, Durchlassrichtung beachten) oder ein passiver 9V-Piezo-Summer als Indikator an die Kontakte gehalten werden.

### 2.2 Signalübertragung auf Kupfer
Für den Betrieb über das reaktivierte Kupfernetz eignen sich bereits vorhandene Altgeräte:
* **Point-to-Point-DSL:** Ausgemusterte VDSL2-Modems oder dedizierte VDSL-Extender, die im Master/Slave-Modus betrieben werden.
* **Powerline-Zweckentfremdung:** Standard-Powerline-Adapter (PLC) können auf stromlosen, passiven Kupferadern betrieben werden. Aufgrund der Abschirmung der Telefonkabel sind damit über mittlere Distanzen (bis ca. 400 m) hohe Datenraten erzielbar.

---

## 3. Richtfunk-Improvisation (Schicht 2)

Richtfunk dient als Bindeglied, um Schluchten, Flüsse oder unwegsameres Gelände ohne Erdarbeiten breitbandig zu überbrücken.

* **Hardware-Ernte:** Priorisiert einzulagern sind unauffällige Consumer-Richtfunkgeräte (z. B. Ubiquiti NanoStation, LiteBeam), die mit geringer Leistung (5–10 W) über 12V/24V-Batteriesysteme via PoE betrieben werden können.
* **Improvisierte Richtantennen:** Bei Fehlen von Spezialgeräten können herkömmliche 2,4-GHz-WLAN-Router mit selbstgebauten Yagi-Antennen oder Parabol-Reflektoren (z. B. Blechdosen-Antennen / "Cantennas") gekoppelt werden, um die Sendeleistung gerichtet zu bündeln.

---

## 4. Ressourcen- und Datenfluss-Optimierung

### 4.1 "Low-Tech" RAG (Retrieval-Augmented Generation)

**Warum RAG zwingend nötig ist — eine ehrliche Warnung:**

Kleine Sprachmodelle (1B–3B Parameter), wie sie im Browser über
WebAssembly laufen, halluzinieren auf Sachfragen stark. In einem
Test mit SmolLM2 1.7B auf die Frage "Wie mache ich Trinkwasser
im Notfall?" antwortete das Modell mit erfundenen, sinnlosen
Anweisungen über "in die Wäder gehen" und "Tränzen". Auf Deutsch
ist das Problem besonders ausgeprägt, weil diese Modelle
überwiegend auf englischen Daten trainiert wurden.

**Eine KI-Antwort aus einem kleinen Modell ohne RAG darf niemals
als zuverlässige Notfallinformation behandelt werden.**

RAG löst dieses Problem, indem das Modell nicht mehr aus seinem
Trainingswissen antwortet, sondern aus einem lokal gespeicherten,
verifizierten Archiv. Das Modell wird zum reinen Textformatierer —
die Fakten kommen aus dem Archiv, nicht aus dem Modell.

**Implementierungsplan (nächster Entwicklungsschritt):**

Um das Halluzinationsrisiko kleiner, krisentauglicher Modelle
zu minimieren, ohne den Arbeitsspeicher schwacher Einplatinencomputer
mit schweren Vektor-Datenbanken zu überlasten:

1. **Offline-Archiv vorbereiten:** Kiwix-ZIM-Dateien herunterladen
   (Wikipedia Deutsch kompakt: ~22 GB, oder thematische Teilmengen
   wie Erste Hilfe, Landwirtschaft, Technik: je ~1–5 GB).
   Diese Dateien auf dem Pi oder dem KI-Rechner speichern.

2. **Statische Volltextsuche:** Eine Suchanfrage wird zuerst über
   die ressourcenschonende Suchfunktion des Kiwix-Archivs verarbeitet.
   Kein Vektoren, keine Embeddings — einfache Schlüsselwortsuche
   reicht für diesen Zweck.

3. **Kontext-Extraktion:** Die relevantesten Textabschnitte (Fakten)
   werden isoliert — typisch 3–5 Absätze.

4. **Prompt-Injektion:** Die extrahierten Textteile werden dem
   Sprachmodell als direkter Kontext im Prompt übergeben:
   ```
   Beantworte die folgende Frage ausschließlich anhand des
   gegebenen Textes. Erfinde nichts. Maximal 180 Zeichen.
   
   Text: [Kiwix-Absatz über Wasserreinigung]
   
   Frage: Wie mache ich Trinkwasser im Notfall?
   ```

5. **Synthese:** Das Modell fasst die vorliegenden Fakten zusammen
   — es formuliert, nicht erfindet. Das verhindert Halluzinationen
   strukturell, nicht nur durch Hoffen.

**Umsetzungsstand (2026-08):** Dieser Ablauf ist gebaut — kiwix-serve
auf Port 8081 (Allgemeinwissen) und 8082 (Medizin), Kontextaufbau in
`web/index.html`. Details in Nachtrag F, §F.6.

**Was weiterhin gilt:** Findet das Archiv zur Frage nichts, antwortet
das Modell wieder aus seinem Trainingswissen. Für medizinische,
technische oder überlebenswichtige Fragen: Antwort gegen eine bekannte
Quelle prüfen, solange eine erreichbar ist. Wer ganz sichergehen will,
nutzt die **Schnellsuche** — sie zeigt den Archivauszug ohne
Sprachmodell dazwischen.

### 4.2 Abfrage-Delegation über Schichtgrenzen (Das Gateway-Prinzip)
Die Rechenleistung für komplexe Inferenz-Anfragen wird hierarchisch verteilt, um wertvolle Energie zu sparen:

1. **Schmalbandige Anfrage:** Ein weit entfernter Außenposten sendet eine kurze, prägnante Frage über das extrem stromsparende Schicht-3-Funknetz (LoRa/Meshtastic).
2. **Empfang & Brücke:** Ein Gateway-Knoten fängt das Paket auf und leitet es in das kabelgebundene Schicht-1-LAN des Hauptstützpunkts weiter.
3. **Breitbandige Verarbeitung:** Das lokale Pipeline-Netzwerk berechnet die Antwort unter Einbeziehung des Offline-Wissens (RAG). Die Rechenlast wird nur dort erzeugt, wo eine ausreichende Energieversorgung (z. B. stationäre Solaranlage) gegeben ist.
4. **Kompakte Antwort:** Die Antwort wird auf wesentliche Kernpunkte reduziert und als Textpaket wieder über die Schicht-3-Funkstrecke an den Absender zurückgesendet.