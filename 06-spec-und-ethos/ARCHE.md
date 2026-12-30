# Die Hardware-Arche
## Praktischer Leitfaden zur Bewahrung von Rechenleistung

*Begleiter zu OWLP v2 und dem Genesis-Archiv.*
*Dieser Text ist für Menschen gedacht, die Rechenleistung langfristig*
*erhalten wollen — für Jahrzehnte, nicht für Quartale.*

---

## Das Grundprinzip

Die Welt ist bereits mit Rechenleistung geflutet.

Milliarden Smartphones, Laptops, Einplatinencomputer und Grafikkarten existieren
schon — und die meisten werden weggeworfen, bevor sie wirklich defekt sind.
Silizium selbst altert kaum. Was Geräte tötet, sind fast immer dieselben
drei Dinge: **Elektrolytkondensatoren**, **Akkus** und **Netzteile**.
Alle drei sind reparierbar. Alle drei kann eine gut ausgerüstete Werkstatt
selbst ersetzen.

Das bedeutet: Ein sorgfältig eingelagerter Karton mit zehn Raspberry Pis
enthält mehr KI-Rechenleistung, als eine Dorfwerkstatt in Jahrzehnten selbst
fertigen könnte. Die Aufgabe ist nicht Produktion, sondern **Bewahrung**.

---

## Die Sache mit der Lebensdauer — zwei verschiedene Uhren

Es ist wichtig, hier ehrlich zu sein: **Die Arche ist eine Brücke, keine
Endstation.** Alles hier gesagte über "Jahrzehnte Haltbarkeit" bezieht
sich auf zwei völlig unterschiedliche Dinge mit völlig unterschiedlichen
Uhren.

**Uhr 1 — das nackte Silizium:** Ein Prozessor- oder Speicherchip selbst,
trocken und temperaturstabil gelagert, hält sehr wahrscheinlich viele
Jahrzehnte, vielleicht ein Jahrhundert. Das ist die gute Nachricht, und
sie stimmt.

**Uhr 2 — alles drumherum:** Elektrolytkondensatoren trocknen nach etwa
10–20 Jahren aus, auch ungenutzt. Lötstellen werden nach ähnlicher Zeit
brüchig. Flash-Speicher (SD-Karten, SSDs) verliert seine gespeicherte
Ladung ohne Auffrischung nach etwa 10 Jahren. **Diese Uhr tickt viel
schneller als die erste.**

Das bedeutet: Ohne aktive Pflege beginnt ein eingelagerter Bestand nach
einem **Jahrzehnt** zu bröckeln, nicht nach einem Jahrhundert. Und jede
Reparatur (Kondensator tauschen, SD-Karte neu beschreiben) verbraucht
Ersatzteile aus demselben endlichen, nicht nachwachsenden Vorrat. Nach
grob **zwei bis vier Jahrzehnten** aktiver, sorgfältiger Pflege ist der
Vorrat an intakten Ersatzteilen aufgebraucht — selbst wenn die
Silizium-Chips selbst noch funktionsfähig wären.

**Die Arche kauft Zeit. Keine Ewigkeit.**

## Der Übergang zur Eigenfertigung

Genau dieses Zeitfenster — zwanzig bis vierzig Jahre — ist die Frist, in
der eine eigene, dorftaugliche Chipfertigung reifen muss, um den
schwindenden geernteten Bestand irgendwann abzulösen. Das ist heute
noch Grundlagenarbeit einzelner Enthusiasten (Sam Zeloof / Atomic Semi,
das "Hacker Fab"-Projekt der Carnegie-Mellon-Universität) — Garagen-Chips
im Bereich von tausend bis wenigen tausend Transistoren, vergleichbar
mit frühen 1970er/80er-Prozessoren. Das reicht heute noch nicht für
KI-taugliche Rechenleistung, aber es reicht für **Steuerchips, Sensoren,
einfache Logik** — und Technologie, die einmal im Studenten-Labor
funktioniert, wird erfahrungsgemäß über ein bis zwei Jahrzehnte
zuverlässiger und besser dokumentiert.

Das ergibt einen realistischen Dreiklang statt eines Entweder-Oder:

| Phase | Zeitraum | Rechenleistung kommt aus |
|---|---|---|
| **Jetzt** | Sofort | Vollständig geerntete Hardware (Pis, Office-PCs, GPUs) |
| **Übergang** | ~10–30 Jahre | Geerntete Hardware, gepflegt und repariert; parallel: Dorf-Fab-Fähigkeiten wachsen für Steuer- und Analogtechnik |
| **Langfristig** | ~30+ Jahre | Eigene Fertigung übernimmt zunehmend mehr — zuerst Peripherie, irgendwann vielleicht einfache Rechenkerne |

**Praktische Konsequenz:** Eine Gemeinschaft, die die Arche aufbaut,
sollte von Tag eins an auch die Grundlagen der Chipfertigung als
Fertigkeit pflegen — nicht weil sie sie sofort braucht, sondern weil
diese Fertigkeit selbst zwanzig Jahre Reifezeit benötigt, genau wie ein
Baum, den man pflanzt, bevor man seinen Schatten braucht. Wer erst
anfängt, wenn der geerntete Bestand zur Neige geht, hat zu spät
angefangen.

---

## Was sich zu horten lohnt

### Erste Priorität: Einplatinencomputer

**Raspberry Pi 4 und 5** sind die beste Wahl. Gründe:
- 4–8 GB RAM: genug für kleine Sprachmodelle (1B–3B Parameter)
- kein bewegliches Lager (keine Festplatte, kein Lüfter)
- extrem niedriger Stromverbrauch (3–7 Watt)
- OWLP v2 läuft nativ darauf
- weit verbreitet, Schaltpläne öffentlich, reparierbar

Ebenfalls gut: Orange Pi, Rock Pi, BeagleBone, alte Arduino-Mega-Boards
(für Sensoren und Steuerung, nicht für KI-Inferenz).

**Ohne Akku einlagern.** MicroSD-Karte separat, trocken lagern.

### Zweite Priorität: Ausgemusterte Office-PCs (2015–2022)

Ein typischer Büro-PC dieser Ära hat 8–16 GB RAM und einen i5/i7-Prozessor.
Das reicht für Modelle bis 7B Parameter, langsam aber funktionierend.
Vorteile: kostenlos oder nahezu kostenlos zu bekommen, robust, reparierbar.

Beim Einlagern: **Kondensatoren auf dem Mainboard prüfen** (aufgeblähte
Köpfe sind das Zeichen). Netzteil ausbauen und separat lagern oder durch
ein stabiles Qualitätsnetzteil ersetzen. Festplatte gegen SSD tauschen,
wenn möglich — mechanische Festplatten haben Lager, die austrocknen.

### Dritte Priorität: Ältere Grafikkarten

GPUs beschleunigen KI-Inferenz erheblich. Eine NVIDIA GTX 1080 (2016)
oder RTX 2070 (2018) kann ein 7B-Modell in Echtzeit betreiben.

Einschränkung: Grafikkarten brauchen Strom (150–250 Watt), also eine
stabile Stromversorgung. In einem Dorf-Mesh gehören sie in die Knoten,
die an der stabilsten Stromquelle hängen — nicht in mobile Einheiten.

**Lüfter sind das Schwachglied** bei Grafikkarten. Ersatzlüfter mitlagern
oder auf passive Kühlung umrüsten, wenn die Karte im Dauerbetrieb läuft.

### Vierte Priorität: Netzwerktechnik

Ethernet-Switches (unmanaged, ohne Lüfter, passiv gekühlt) sind extrem
langlebig. LoRa-Module (z.B. SX1276, ebenfalls weit verbreitet) für
Funkverbindungen. Antennen und Koaxialkabel.

**Wichtig:** Mindestens zwei Switches pro Standort — Redundanz.

---

## Wie man richtig lagert

### Feuchte ist der Hauptfeind

Ziel: unter 50 % relative Luftfeuchtigkeit, konstant.

- Geräte in luftdichte Behälter (Vakuumbeutel oder gute Zip-Bags mit
  Silica-Gel-Päckchen)
- Silica-Gel nach 6–12 Monaten im Ofen regenerieren (120°C, 2 Stunden)
  und wiederverwenden
- Kühler, dunkler Ort bevorzugt — kein Keller mit Wasserrohrbruch-Risiko

### Was separat lagern

- **Akkus niemals** gemeinsam mit Elektronik lagern. Lithium-Akkus
  können nach Jahren auslaufen oder in seltenen Fällen brennen.
  Akkus bei ca. 40–60 % Ladung, trocken, kühl, im eigenen Behälter.
- **Netzteile** können Kondensatoren enthalten, die austrocknen.
  Qualitätsnetzteile (z.B. Mean Well) sind deutlich langlebiger als
  Billigware.
- **MicroSD-Karten** halten bei richtiger Lagerung Jahrzehnte. Sie
  müssen aber alle 3–5 Jahre *überprüft und überschrieben* werden, da
  Flash-Speicher seine Ladung ohne Strom langsam verliert.

### Inventur

Führe eine einfache Liste (auf Papier, nicht nur digital):
- Was ist wo gelagert?
- Datum der Einlagerung
- Letzter Funktionstest
- Zustand der Kondensatoren (Sichtkontrolle)

---

## Was die Dorfwerkstatt selbst herstellen kann

### Ja — das ist möglich:

- **Kondensatoren tauschen** (Löten, günstiges Werkzeug, Teile weltweit
  standardisiert und millionenfach verfügbar)
- **Netzteile reparieren** (dieselbe Fähigkeit)
- **Lüfter ersetzen** (mechanisch einfachstes Bauteil)
- **Einfache Antennen bauen** (Yagi, Dipol — aus Kupferdraht und
  Holz/Alu, nach gedruckten Anleitungen)
- **LoRa-Funkknoten aufbauen** (Arduino + LoRa-Modul, Schaltplan
  passt auf eine Seite)
- **Gehäuse und Kühlung** (Holz, Metall, alles geht)
- **Kabel konfektionieren** (RJ45, SMA, Koax)

### Nein — das übersteigt Dorfkapazitäten:

- Neue Prozessoren oder Speicherchips fertigen
- Neue Grafikkarten bauen
- Betriebssystem-Kernel entwickeln

Diese Grenze ist keine Niederlage — sie definiert nur, was **bewahrt**
werden muss, statt neu gemacht zu werden.

---

## Das Genesis-Paket: Was ein Standort braucht

Ein vollständiges, handlungsfähiges Paket für eine Gemeinschaft:

| Komponente | Inhalt | Zweck |
|---|---|---|
| **Rechenknoten** | 4× Raspberry Pi 5 (8GB), eingelagert | KI-Inferenz |
| **Backbone-Knoten** | 2× ausgemusterter Office-PC | Mesh-Backbone, größere Modelle |
| **Netzwerk** | 2× passiver Switch, Kabel | Verbindung |
| **Funk** | 4× LoRa-Modul + Antenne | Verbindung ohne Infrastruktur |
| **Strom** | 2× stabiles Netzteil, Solarladeregler | Unabhängigkeit |
| **Speicher** | 4× externe SSD 2TB | Modellgewichte + Wissensarchiv |
| **Wissen digital** | Kiwix-Festplatte (Wikipedia, Med, Technik) | Nachschlagewerk |
| **Wissen gedruckt** | OWLP-Spec, ETHOS, ARCHE, Schaltpläne | Wiederaufbau-Anleitung |
| **Werkzeug** | Lötstation, Multimeter, Ersatzkondensatoren | Reparatur |

Gesamtgewicht: unter 20 kg. Passt in zwei Rucksäcke.

---

## Warum keine eigene Chipfertigung — jedenfalls noch nicht

Garagen-Chipfertigung auf dem Niveau des Commodore 64 (ca. 3–5 Mikrometer
Strukturgröße) ist technisch möglich — Projekte wie Atomic Semi und das
"Hacker Fab" der Carnegie-Mellon-Universität beweisen das. Sam Zeloof hat
als Student in einer Garage funktionsfähige Chips mit über 1.000 Transistoren
belichtet und geätzt.

**Aber:** Ein Prozessor auf diesem Niveau (vergleichbar dem 6502 im C64,
ca. 3.500 Transistoren, 1 MHz) braucht für eine einzige KI-Antwort
**mehrere Stunden pro Wort**. Das liegt nicht an schlechtem Design —
es liegt an Physik. KI-Inferenz ist Matrizenmultiplikation in industrieller
Menge, und dafür braucht man Milliarden von Transistoren, nicht Tausende.

Das ist heute so. Es muss nicht für immer so bleiben (siehe oben, "Der
Übergang zur Eigenfertigung") — aber niemand sollte planen, dass es sich
schnell ändert. Die realistische Arbeitsteilung für die nächsten ein bis
zwei Jahrzehnte:

- Dorfwerkstatt fertigt **Steuerchips, Sensoren, Analogtechnik** — alles,
  wofür einfache Chips reichen, und übt dabei genau die Fertigkeiten,
  die später für komplexere Fertigung gebraucht werden
- **Rechenleistung für KI** kommt aus geretteter und gepflegter
  Industrieware — die bereits in der Welt ist und mit Pflege ein bis
  zwei bis vier Jahrzehnte überbrücken kann, während die eigene
  Fertigung reift

Das ist kein Scheitern der Unabhängigkeit. Es ist ihr realistischer
Zeitplan.

---

## Die Genesis-Koffer — Drei Varianten für drei Situationen

Das ist der konkreteste Baustein des ganzen Projekts: Ein einziger
vorbereiteter Koffer, der einem Dorf ohne jede Vorkenntnis sofortige
Kommunikation gibt — intern über WLAN, regional über Funk.

**Was jeder Koffer leistet — zwei Ebenen:**

*Ebene 1 (sofort, immer):* Alle Dorfbewohner kommunizieren
miteinander über ihre Browser, und über das Meshtastic-Gerät
auch mit der weiteren Region. Kein Modell nötig.

*Ebene 2 (wenn ein geeignetes Gerät dazukommt):* Wer einen
Laptop mit geladenem Sprachmodell ins WLAN hängt und den
Helfer-Schalter aktiviert, gibt dem ganzen Dorf Zugang zu
medizinischem, technischem und landwirtschaftlichem Wissen —
ohne Internet, ohne Meshtastic, ohne Vorkenntnisse beim Fragenden.

Der Koffer selbst enthält keine KI — er schafft die Infrastruktur,
in die KI jederzeit eingebracht werden kann.

**Was kein Dorfbewohner braucht:**
Kein eigenes Meshtastic-Gerät, keine installierten Apps, keine
Vorkenntnisse, kein Internet, kein eigenes Konto.

**Was einer im Dorf wissen muss:**
Den Koffer aufzumachen, den Pi einzustecken, und die Adresse
anzusagen. Das ist alles.

---

### Koffer 1 — Grundausstattung (~150 €)

*Sofort einsatzbereit. Läuft 8–12 Stunden ohne Strom.
Passt in einen kleinen Rucksack.*

| Gerät | Preis | Zweck |
|---|---|---|
| Raspberry Pi 4 (4GB) | ~55 € | Server + WLAN-Access-Point + Brücke |
| MicroSD 32GB (vorinstalliert) | ~10 € | Betriebssystem + Ilija-Software |
| Meshtastic-Gerät (z.B. Heltec V3) | ~25 € | Schnittstelle zur Funk-Welt |
| USB-Kabel (Pi → Meshtastic) | ~5 € | Verbindung Brücke–Gerät |
| Powerstation 100–150 Wh (USB-C Ausgang) | ~55 € | Strom für Pi + Meshtastic |
| **Gesamt** | **~150 €** | |

**Stromrechnung:** Pi + Meshtastic = ca. 8 Watt.
150 Wh ÷ 8 W = ~18 Stunden. Realistisch mit Verlusten: 12–14 Stunden.

**Wie es läuft:** Der Pi spannt selbst das WLAN auf (kein Router nötig).
Alle Smartphones im Umkreis verbinden sich mit "Dorf-Netz",
öffnen den Browser, geben `192.168.4.1` ein — fertig.

**Grenze:** Begrenzte Laufzeit. Für einen Einsatz von einem Tag
ausreichend, für Dauerbetrieb nicht.

---

### Koffer 2 — Autarke Variante (~430 €)

*Dauerbetrieb durch Sonnenenergie. Kein Router, Pi als Access Point.
Passt in einen großen Rucksack oder kleinen Koffer.*

| Gerät | Preis | Zweck |
|---|---|---|
| Raspberry Pi 4 (4GB) | ~55 € | Server + WLAN-Access-Point + Brücke |
| MicroSD 32GB (vorinstalliert) | ~10 € | Betriebssystem + Ilija-Software |
| Meshtastic-Gerät | ~25 € | Schnittstelle zur Funk-Welt |
| USB-Kabel | ~5 € | Pi → Meshtastic |
| Powerstation 500 Wh, LiFePo4, reiner Sinus | ~200 € | Pufferspeicher Tag/Nacht |
| Solarpanel 100 W (faltbar) | ~80 € | Tagesladung |
| Kurzes Verbindungskabel Solar → Station | ~5 € | |
| **Gesamt** | **~380 €** | |

**Stromrechnung:**
- Verbrauch Pi + Meshtastic: ~8 Watt × 24 h = ~192 Wh/Tag
- Solarertrag Sommer (5 h effektiv): 100 W × 5 h = 500 Wh/Tag
- **Überschuss im Sommer: ~300 Wh/Tag** → Dauerbetrieb problemlos
- Solarertrag Winter (1,5 h effektiv): 100 W × 1,5 h = 150 Wh/Tag
- **Im Winter reicht es für ca. 8–10 Stunden Betrieb pro Tag**

**Wichtig bei der Auswahl der Powerstation:**
Nur Geräte mit **reiner Sinuswelle** (kein modifizierter Sinus) und
**LiFePo4-Zellchemie** kaufen. Modifizierter Sinus beschädigt auf
Dauer Pi-Netzteile und Router. LiFePo4 hält ~3500 Ladezyklen
(~10 Jahre bei täglicher Nutzung) statt ~500 bei normalen
Lithium-Ionen-Akkus.

**Grenze:** WLAN-Reichweite auf den eingebauten Pi-Chip begrenzt
(~30–50 m im Freien). Für ein kleines Dorf oder einen Hof ausreichend,
für ein weitläufiges Gebiet nicht ohne externe Antenne.

**Sofort-Upgrade zu Koffer 3 — kostenlos:**
Wer noch einen alten WLAN-Router zuhause hat (Fritzbox, Speedport,
TP-Link — egal welcher), schließt ihn einfach per Ethernet-Kabel
an den Pi an und steckt ihn an die 230V-Steckdose der Powerstation.
Das war's. Koffer 2 wird sofort zu Koffer 3 — mehr Reichweite,
mehr Geräte, kein Cent mehr Kosten. Die meisten Menschen haben
genau dieses Gerät bereits im Keller.

---

### Koffer 3 — Vollausstattung (~480 €)

*Maximale Reichweite, maximale Laufzeit, maximale Robustheit.
Für einen permanenten Standort — Gemeindehaus, Feuerwehr, Schule.*

| Gerät | Preis | Zweck |
|---|---|---|
| Raspberry Pi 4 (4GB) | ~55 € | Server + Brücke |
| MicroSD 32GB (vorinstalliert) | ~10 € | Betriebssystem + Ilija-Software |
| Meshtastic-Gerät | ~25 € | Schnittstelle zur Funk-Welt |
| USB-Kabel | ~5 € | Pi → Meshtastic |
| Powerstation 500 Wh, LiFePo4, reiner Sinus | ~200 € | Pufferspeicher |
| Solarpanel 100 W (faltbar) | ~80 € | Tagesladung |
| WLAN-Router (z.B. alte Fritzbox, PoE) | ~0–30 € | Höhere Reichweite + mehr Geräte |
| Kurzschluss-Sicherungskabel | ~5 € | Router an Powerstation |
| **Gesamt** | **~380–410 €** | |

**Was der Router zusätzlich bringt:**
- Reichweite 100–200 m statt 30–50 m
- Bis zu 254 Geräte gleichzeitig (statt ~20 beim Pi-AP)
- Zuverlässigeres Signal durch externe Antennen
- Pi bleibt kühl, weil er keinen WLAN-AP betreiben muss

**Stromrechnung mit Router:**
- Fritzbox 7590: ~12 Watt zusätzlich
- Gesamt: ~20 Watt × 24 h = 480 Wh/Tag
- Im Sommer: Dauerbetrieb durch Solar knapp möglich
- Im Winter: 6–8 Stunden Betrieb pro Tag

**Aufbau Koffer 3:**
1. Powerstation aufstellen, Solarpanel nach Süden ausrichten
2. Router an Powerstation (230V-Ausgang), Pi per USB-C
3. Pi per Ethernet an Router (kein Internet, nur lokales Netz)
4. Meshtastic per USB an Pi
5. WLAN-Name und Adresse (`192.168.1.1`) ansagen

---

### Welchen Koffer wählen?

| Situation | Koffer |
|---|---|
| Spontaner Einsatz, wenige Stunden, Budget knapp | **Koffer 1** |
| Mehrtägiger Einsatz, outdoor, kein Strom verfügbar | **Koffer 2** |
| Koffer 2 + alter Router aus dem Keller | **= Koffer 3, kostenlos** |
| Fester Standort, ganzes Dorf, Dauerbetrieb | **Koffer 3** |

**Die strukturelle Stärke aller drei Varianten:**
Meshtastic setzt voraus, dass jede Person ein eigenes Gerät besitzt —
Einstiegshürde 25–100 Euro pro Person. Das Koffer-Modell setzt voraus,
dass *einer* einmal einen Koffer vorbereitet hat. Die Einstiegshürde
sinkt von "jeder muss sich vorbereitet haben" auf
**"es reicht, wenn einer es getan hat."**

---

### Koffer 3 im Ernstfall — ohne Vorbereitung zusammenstellen

Die meisten Menschen werden keinen vorbereiteten Koffer haben.
Das ist kein Problem. Koffer 3 lässt sich aus dem zusammenstellen,
was in fast jedem Haushalt ohnehin vorhanden ist — wenn man weiß,
wonach man suchen muss.

**Was du brauchst und wo du es findest:**

**1. Einen Raspberry Pi oder kleinen PC**
*Wo suchen:* Schubladen, Keller, Dachboden. Viele Menschen haben
einen ungenutzten Pi, einen alten Minirechner (Intel NUC, Mac Mini),
oder einen ausgemusterten Laptop. Notfalls tut es auch ein alter
Desktop-PC — er braucht mehr Strom, aber er funktioniert.
*Was darauf sein muss:* Die Software (Ilija + Betriebssystem)
auf einer MicroSD-Karte oder einem USB-Stick. Deshalb solltest du
diese Karte vorher vorbereiten und irgendwo aufbewahren.

**2. Einen WLAN-Router**
*Wo suchen:* Eigener Keller/Schrank, Nachbarn fragen,
Elektroschrottsammlung, lokales Fundbüro. Fast jeder hat einen
alten Router, der beim letzten Providerwechsel übrig blieb.
Fritzbox, Speedport, TP-Link, Netgear — egal welcher. Er braucht
kein Internet, nur Strom und ein Ethernetkabel zum Pi.

**3. Ein Meshtastic-Gerät**
*Wo suchen:* Das ist das einzige Gerät, das man kaum zufällig
zuhause hat. Hier gilt: Im Umfeld fragen. Amateurfunker,
IT-Enthusiasten, Outdoor-Sportler — diese Menschen haben
Meshtastic-Geräte. Findet sich keins, funktioniert Koffer 3
trotzdem vollständig für die dorfinterne Kommunikation —
nur ohne die Brücke nach draußen ins Funknetz.

**4. Strom**
*Option A — Normaler Strom vorhanden:*
Pi und Router einfach ans Netz. Kein Problem.

*Option B — Kein Strom, aber Autos vorhanden:*
Die meisten modernen Autos haben einen 12V-Zigarettenanzünder
oder sogar eine 230V-Steckdose. Ein 12V-auf-USB-Adapter versorgt
den Pi (USB-C, 5V/3A). Den Router kann man über einen kleinen
Wechselrichter (12V → 230V, ~20 Euro, im Kfz-Zubehör) betreiben.
Ein Auto mit halbvollem Tank liefert für diesen Zweck
rechnerisch mehrere Wochen Strom.

*Option C — Kein Strom, keine Autos:*
Powerbanks aus allen Smartphones und Laptops im Dorf zusammentragen.
Eine durchschnittliche Laptop-Batterie (50 Wh) versorgt den Pi
allein für ~7 Stunden. Zehn Laptops = 70 Stunden Betrieb,
reihum umgesteckt während die anderen sich erholen.

*Option D — Solarpanel vorhanden:*
Jedes handelsübliche Solarpanel mit USB-C-Ausgang (mittlerweile
weit verbreitet für Camping) versorgt den Pi tagsüber direkt,
sofern es mindestens 30 Watt leistet.

**5. Ethernet-Kabel**
*Wo suchen:* Jeder Haushalt hat irgendwo alte gelbe oder graue
Netzwerkkabel. Länge egal. Einfach Pi und Router verbinden.

---

**Die Minimalversion, wenn fast nichts da ist:**

Laptop + Hotspot des Laptops + Meshtastic = funktionierendes System.
Ein normaler Laptop kann die Ilija-Website über einen lokalen Server
ausliefern (Python reicht: `python3 -m http.server 80`) und
gleichzeitig als WLAN-Hotspot für andere Geräte dienen. Das ist
nicht elegant, aber es funktioniert für einige Stunden.

---

**Was du trotzdem heute tun solltest:**

Du musst keinen vollständigen Koffer kaufen. Aber tue **eines**:
Bereite die MicroSD-Karte vor. Sie kostet 10 Euro, passt in
eine Brieftasche, und ist das einzige Teil des Systems, das
sich nicht am Straßenrand oder im Nachbarhauskeller findet.
Wenn die Karte da ist und ein Raspberry Pi oder ähnlicher
Kleinrechner aufgetrieben wird, läuft das System in Minuten.

**Die Karte vorbestellen heißt:** Einmal downloaden, einmal
flashen, einmal beschriften, in die Schublade legen.
Das ist die minimale Vorbereitung, die den Unterschied macht.

---



## Verbreitung im Ernstfall — Kopien vorbereiten und weitergeben

Die Software allein hilft niemandem, der sie nicht hat. Im Ernstfall
wird der Entwickler versuchen, Kopien zu verteilen. Aber jeder, der
dieses Archiv kennt, kann und sollte dasselbe tun.

**Was eine Kopie ist:**

Eine vorbereitete MicroSD-Karte (32 GB) mit dem vollständigen
Betriebssystem, der Ilija-Software, der OWLP-Brücke und dieser
Dokumentation. Wer eine solche Karte in den Pi steckt, hat in
wenigen Minuten ein laufendes System — ohne Download, ohne
Internetverbindung, ohne Anleitung suchen zu müssen.

**Wie man Kopien vorbereitet:**

1. Eine MicroSD-Karte mit dem vollständigen System-Image beschreiben
   (Raspberry Pi Imager oder `dd` unter Linux)
2. Karte beschriften: "OWLP Ilija — in Pi stecken, WLAN 'Dorf-Netz'
   wählen, Browser öffnen, 192.168.4.1 eingeben"
3. Karte in einer kleinen Tüte mit einem gedruckten Einseiter
   (Kurzanleitung) aufbewahren

**Wo man Kopien hingibt:**

- Gemeindehaus, Feuerwehr, THW, DRK — jede lokale Organisation
  die im Ernstfall aktiv wird
- Nachbarn, die einen Raspberry Pi oder ähnlichen Kleinrechner besitzen
- Schulen, Bibliotheken, Kirchengemeinden — Orte, die im Ernstfall
  zu Anlaufpunkten werden
- Amateurfunkclubs — diese Menschen haben oft bereits die nötige
  Hardware und das technische Verständnis

**Was auf dem gedruckten Einseiter stehen sollte:**

```
OWLP Ilija — Notfall-Kommunikationssystem

1. MicroSD in Raspberry Pi stecken
2. Pi mit Strom versorgen (USB-C, 5V/3A)
3. 60 Sekunden warten
4. Mit WLAN "Dorf-Netz" verbinden (kein Passwort)
5. Browser öffnen → 192.168.4.1
6. Fertig — alle im WLAN können miteinander kommunizieren

Optional: Alten WLAN-Router per Ethernet an Pi anschließen
          → mehr Reichweite, mehr Geräte

Optional: Meshtastic-Gerät per USB an Pi anschließen
          → Verbindung zur Außenwelt über Funk

Fragen? Alles weitere steht auf der SD-Karte unter /doku/
```

**Die wichtigste Vorbereitung, die du heute tun kannst:**

Bereite mindestens zwei Karten vor. Eine für dich, eine zum
Weitergeben. Zehn Minuten Arbeit, 10 Euro Material, möglicherweise
der wichtigste Beitrag, den du je geleistet hast.

---

## Abschließender Gedanke

Die teuerste und seltenste Ressource in diesem Szenario ist nicht Hardware.
Es ist **das Wissen, wie man sie am Leben erhält**.

Wer löten kann, ein Multimeter lesen kann und weiß, wie man einen
Kondensator identifiziert und tauscht — der kann Dutzende von Geräten
reanimieren, die andere weggeworfen hätten. Dieses Wissen ist genauso
ein Teil des Genesis-Archivs wie die Modellgewichte.

Drucke auch das aus.

---

*Version 1.0 — 2025*
*Bestandteil des OWLP Genesis-Archivs*
*Lizenz: AGPL-3.0-or-later — Quellcode muss bei Weitergabe und Netzbetrieb offen bleiben*
