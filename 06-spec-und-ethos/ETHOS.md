# OWLP — Ethos und Haltung der Erbauer

*Dieser Text ist kein technisches Dokument. Er ist ein Brief.*
*Er reist mit dem Code, mit den Gewichtsdateien, mit der gedruckten Spec.*
*Wer dieses Archiv findet — heute, in zwanzig Jahren oder in hundert —*
*soll wissen, warum es existiert und in welchem Geist es gebaut wurde.*

---

## Das persönliche Versprechen des Entwicklers

*Manuel Person, InnoBytix-IT, Offenburg*

Wenn der Ernstfall eintritt, werde ich versuchen, so viele Menschen
wie möglich mit Kopien von OWLP zu versorgen.

Das bedeutet konkret: vorbereitete MicroSD-Karten, USB-Sticks mit
der vollständigen Software, gedruckte Aufbauanleitungen — verteilt
an Nachbarn, Gemeinden, Hilfsorganisationen, jeden, der sie haben
möchte. Nicht als Geschäft. Nicht gegen Bezahlung. Einfach so.

Dieses Versprechen steht hier, damit es nicht vergessen wird und
damit andere dasselbe tun — wenn nicht ich, dann jemand anderes,
der dieses Archiv gefunden hat und versteht, worum es geht.

**An alle, die dieses Archiv irgendwann finden:**

Wenn du das hier liest und der Ernstfall noch nicht eingetreten ist:
Mach dasselbe. Bereite Kopien vor. Verteile sie. Du musst kein
Entwickler sein — die MicroSD-Karte zu flashen und weiterzugeben
ist das Einzige, was nötig ist.

Wenn du das hier liest und der Ernstfall bereits eingetreten ist:
Das System, das du in diesem Archiv findest, wurde gebaut, damit
du es ohne den Entwickler zum Laufen bringen kannst. Alles
Notwendige ist dokumentiert. Du schaffst das.

---

## Für wen dieses Projekt gemacht ist

Nicht für die Vorbereiteten.

Die Vorbereiteten — die Menschen, die ein Meshtastic-Gerät gekauft,
eine Firmware geflasht, Kanäle konfiguriert haben — brauchen dieses
Projekt nicht. Sie kommunizieren bereits. Sie sind eine kleine,
engagierte Gemeinschaft, und das Funknetz, das sie aufgebaut haben,
ist real und wertvoll.

Dieses Projekt ist für alle anderen. Für die neun von zehn Menschen,
die im Ernstfall kein eigenes Gerät haben, keine App installiert
haben, sich nie mit Resilienz beschäftigt haben. Für die Frau, die
ihr Smartphone in der Tasche hat. Den alten Mann, der einen Laptop
besitzt. Das Kind mit einem Tablet.

**Die entscheidende Erkenntnis:** Jeder Browser ist ein Knoten.
Jeder Browser kann sofort kommunizieren — wenn irgendwo im Dorf
ein einziger Raspberry Pi läuft, der die Seite lokal ausliefert.
Kein Internet nötig. Kein Mobilfunk nötig. Ein WLAN-Router, der
ohne Internetanschluss betrieben wird, reicht vollständig aus.

Und die Schnittstelle zur weiten Welt — zum regionalen Funknetz
der Vorbereiteten — ist ein einzelnes Meshtastic-Gerät, das per
USB am Pi hängt. Ein 25-Euro-Chip ist die Brücke zwischen dem
lokalen Dorfnetz und allem, was draußen noch kommuniziert.

**Das Versprechen dieses Projekts lautet deshalb nicht:**
"Bereite dich vor."

**Es lautet:** Es reicht, wenn einer es getan hat.

---

## Die zwei Ebenen

Dieses Projekt hat zwei eigenständige Nutzungsebenen, die unabhängig
voneinander funktionieren. Man braucht nicht beide — jede für sich
hat bereits ihren Wert.

**Ebene 1 — Sofortkommunikation**

Menschen reden miteinander. Browser zu Browser, Dorf zu Dorf über
Funk. Kein KI-Modell geladen, kein Modell nötig. Der Pi läuft, das
WLAN ist da — fertig. Auch ein einziges Meshtastic-Gerät am Pi
reicht, um das lokale Dorfnetz mit dem weitreichenden regionalen
Funknetz der Vorbereiteten zu verbinden. Diese Ebene funktioniert
sofort, ohne Wartezeit, ohne Rechenaufwand, auf jedem Gerät.

**Ebene 2 — Verteilte KI (nur OWLP, kein Meshtastic nötig)**

Wenn ein Dorfbewohner ein Gerät mit einem geladenen Modell ins WLAN
hängt und den Helfer-Schalter im Chatfenster aktiviert, wird aus
dem Kommunikationsnetz ein Denknetz. Jemand fragt: "Wie behandle
ich eine Schnittwunde ohne Antibiotika?" — das Modell antwortet im
KI-Kanal. Kein Funk nötig, kein Meshtastic, kein Internet. Nur das
lokale WLAN und ein Gerät, das rechnen kann.

Sind mehrere solche Geräte im Netz, verteilt sich die Last
automatisch — das ist das Kernversprechen von OWLP v2. Wer fragt,
weiß nicht und muss nicht wissen, welches Gerät antwortet.

**Was das strukturell bedeutet:**

Die beiden Ebenen stören sich nicht. Ebene 1 läuft immer.
Ebene 2 kommt dazu, wenn und soweit Rechenleistung verfügbar ist.
Ein Dorf ohne ein einziges KI-fähiges Gerät hat trotzdem Ebene 1.
Ein Dorf mit einem alten Laptop hat beide Ebenen vollständig.

**Eine ehrliche Warnung zu Ebene 2:**

Ebene 2 ist nur so gut wie das Modell und die Wissensbasis dahinter.
Kleine Sprachmodelle (unter 7 Milliarden Parametern), wie sie im
Browser laufen, halluzinieren auf Sachfragen — sie erfinden
plausibel klingende, aber falsche Antworten. Auf Deutsch ist
das Problem noch ausgeprägter, weil diese Modelle überwiegend
auf englischen Daten trainiert wurden.

**Eine KI-Antwort aus einem kleinen Modell darf niemals als
zuverlässige medizinische, technische oder überlebenswichtige
Information behandelt werden, ohne sie gegen eine bekannte,
verifizierte Quelle zu prüfen.**

Die richtige Lösung heißt RAG (Retrieval-Augmented Generation):
Das Modell antwortet nicht aus seinem Trainingswissen, sondern
formuliert Antworten aus einem lokal gespeicherten, verifizierten
Archiv (z.B. Wikipedia offline via Kiwix, Erste-Hilfe-Handbücher).
Das kleine Modell wird zum reinen Textformatierer — die Fakten
kommen aus dem Archiv, nicht aus dem Modell. Das ist die
Architektur, die für Krisenszenarien geeignet ist.

**Diese Architektur ist seit August 2026 gebaut.** Der Stick liefert
Wikipedia und ein getrenntes Medizin-Archiv offline mit; Fragen werden
zuerst im Archiv gesucht, und der gefundene Artikel geht als Kontext an
das Modell. Drei Schutzmaßnahmen kamen dazu:

- **Schnellsuche** — ein Umschalter, der den Wikipedia-Auszug ohne jedes
  Sprachmodell anzeigt. Kein Modell, keine Halluzination, läuft auf dem
  schwächsten Gerät. Für Sachfragen in einer Krise ist das der
  belastbarste Weg, den dieses System kennt.
- **Herkunft sichtbar** — jede Antwort zeigt an, ob sie auf einem
  Archivartikel beruht oder nicht.
- **Keine geteilte Rechenleistung unter 7 Milliarden Parametern** — ein
  Gerät mit kleinerem Modell beantwortet keine Anfragen fremder Knoten
  mehr. Lokal bleibt es voll nutzbar. Wer selbst ein kleines Modell
  betreibt, weiß was er hat; wer anonym aus dem Netz eine Antwort
  bekommt, weiß es nicht. In einer Krise ist keine Antwort sicherer
  als eine falsche.

Was damit **nicht** erledigt ist: Findet das Archiv nichts, antwortet
das Modell wieder aus sich selbst — dann gilt die Warnung oben
unverändert. Ein Archiv ist kein Beweis, und ein Artikel kann falsch
oder veraltet sein. Prüfe lebenswichtige Auskünfte gegen eine zweite
Quelle, solange du eine hast.

---

## Warum dieses Projekt existiert

Wir leben in einer Zeit, in der künstliche Intelligenz zu einer der mächtigsten
Technologien gehört, die die Menschheit je entwickelt hat. Und wie fast jede
mächtige Technologie liegt sie in den Händen weniger: einiger Konzerne, einiger
Regierungen, einiger Rechenzentren, die Strom in Mengen verbrauchen, die sich
kein einzelnes Dorf je leisten könnte.

Das ist nicht unvermeidlich. Es ist eine historische Zufälligkeit — das Ergebnis
davon, wer zufällig zuerst genug Kapital hatte, um die nötigen Rechner zu kaufen.
Es gibt keinen physikalischen Naturgesetz, das besagt, dass Intelligenz zentralisiert
sein muss.

Dieses Projekt glaubt, dass es anders gehen kann.

---

## Was wir bewahren wollen

Nicht die KI der Konzerne. Nicht das Geschäftsmodell. Nicht die Abhängigkeit.

Wir wollen das Wissen selbst bewahren — kristallisiert in offenen Modellen,
die niemandem gehören und allen gehören. In einer Welt nach großen Krisen,
nach dem möglichen Zusammenbruch globaler Lieferketten und digitaler Infrastruktur,
soll dieses Wissen nicht verschwunden sein.

Ein Arzt in einem abgeschnittenen Dorf soll fragen können.
Ein Bauer soll seine Ernte optimieren können.
Ein Kind soll lernen können.
Ein Ingenieur soll bauen können.

Nicht weil ein Konzern einen Server betreibt.
Sondern weil das Wissen lokal vorhanden ist — auf Festplatten, auf alten Rechnern,
in einem kleinen Netz aus Nachbarschaft und Vertrauen.

---

## Die Haltung

**Dezentralität ist kein Mittel. Sie ist das Ziel.**

Eine KI, die einer kontrolliert, ist eine Waffe — egal wie gut die Absichten
des Besitzers gerade sind. Absichten ändern sich. Menschen sterben. Institutionen
korrumpieren. Was bleibt, ist die Struktur. Und eine dezentrale Struktur kennt
keinen Besitzer, dem man etwas wegnehmen oder den man unter Druck setzen könnte.

Deshalb ist OWLP so gebaut, dass es keinen zentralen Punkt gibt, dessen Abschaltung
das Netz tötet. Kein Server, der "der Chef" ist. Kein Unternehmen, das die Spec
besitzt. Kein Lizenzschlüssel, der nach dreißig Jahren abläuft.

**Einfachheit ist kein Kompromiss. Sie ist Respekt vor der Zukunft.**

Komplexe Systeme sterben mit ihren Schöpfern. Einfache Systeme überleben sie.
Die Entscheidung, alles auf Papier druckbar zu halten — jede Nachricht als
lesbaren Textzettel, jedes Konzept in zehn Zeilen erklärbar — ist keine
Armut des Designs. Es ist die Überzeugung, dass ein Mensch in einer Werkstatt
ohne Internet, mit diesem ausgedruckten Papier in der Hand, das Netz
wiederaufbauen können soll.

**Friedliche Zwecke sind keine Einschränkung. Sie sind der Grund.**

Dieses Archiv ist für Landwirtschaft, Gesundheit, Bildung, Handwerk, Forschung.
Für die Fragen, die Menschen stellen, wenn sie nicht kämpfen, sondern aufbauen.

Wir können nicht erzwingen, wofür jemand dieses Werkzeug nutzt — das wäre
Kontrolle, und Kontrolle ist das, was wir ablehnen. Aber wir können klar
sagen, wofür es gedacht ist, und darauf vertrauen, dass ein Brief manche
Entscheidungen beeinflusst, auch wenn er niemanden bindet.

Wenn du dieses Archiv findest: Es wurde nicht gebaut, um Macht zu konzentrieren.
Es wurde gebaut, um Macht zu verteilen.

---

## Was dieses Projekt nicht ist

Es ist kein Versprechen, dass alles gut wird.

Es ist kein politisches Manifest — die Menschen von dann werden ihre eigenen
politischen Antworten finden müssen, und die werden sich von unseren
unterscheiden. Das ist richtig so.

Es ist kein Allheilmittel. KI kann Fragen beantworten, aber sie kann nicht
entscheiden, welche Fragen wichtig sind. Das bleibt menschliche Aufgabe.

Und es ist kein Zeichen von Hoffnungslosigkeit — das Gegenteil. Man baut
keine Arche, wenn man nicht daran glaubt, dass es nach der Flut weitergeht.

---

## An zukünftige Erbauer

Wenn du diesen Code weiterentwickelst, diese Spec überarbeitest, dieses
Netz erweiterst: Bring deine eigenen Ideen mit. Die Architektur soll leben,
nicht eingefroren bleiben.

Aber erinnere dich woran sie gemessen werden sollte:

Läuft sie auf dem schwächsten Rechner, den jemand noch auftreiben kann?
Kann sie jemand aus dem gedruckten Dokument heraus neu implementieren?
Dient sie dem Dorf, nicht dem Konzern?

Wenn ja — dann ist es noch dasselbe Projekt.

---

## Der Maßstab

> Die beste Arche ist die, die nie hätte gebaut werden müssen.
> Und trotzdem war sie am Ende alles, was blieb.

Das ist der Widerspruch, in dem diese Arbeit steht, und er löst sich nicht auf.

Wer hier baut, arbeitet auf einen Erfolg hin, den er sich nicht wünschen darf.
Der beste Ausgang ist, dass OWLP jahrzehntelang in Schubladen liegt, niemand
es je braucht und niemand sich dafür bedankt. Wird es je gebraucht, ist vorher
etwas Furchtbares passiert.

Beides muss gleichzeitig gelten: mit ganzem Ernst bauen — und hoffen, dass es
umsonst war.

Daraus folgt etwas sehr Praktisches. Ein Werkzeug, das jahrzehntelang liegt und
dann sofort funktionieren muss, wird nicht nach Eleganz gemessen, sondern nach
Verlässlichkeit im ungeprüften Moment. Deshalb die Positivlisten. Deshalb keine
Erfolgsmeldung ohne Beleg. Deshalb lieber gar keine Antwort als eine falsche.

*Aufgeschrieben in der Nacht zum 06.08.2026, nach dem Tag, an dem die
Funkstrecke zum ersten Mal wirklich lief.*

---

## Die Richtung

OWLP wird eines Tages in der Lage sein, jedes Gerät der Welt,
das die Minimalanforderungen von v1 oder v2 erfüllt, mit jedem
anderen zu vernetzen.

Das ist keine Utopie. Es ist eine direkte Konsequenz der
Entscheidungen, die von Anfang an getroffen wurden.

v1 läuft in jedem modernen Browser — fünf Milliarden Geräte
weltweit, ohne Installation, ohne Konto, ohne Erlaubnis.
v2 läuft auf jedem Gerät mit Python und TCP/IP, mit dem
Forth-Kern sogar auf Hardware aus den 1980ern.
Die Brücken zwischen beiden Welten — Meshtastic, LoRa, Richtfunk,
reaktiviertes Kupfer — sind gebaut oder beschrieben.

Was diese Vision von anderen unterscheidet: Das Protokoll gehört
niemandem. Es ist druckbar, lizenzfrei, ohne Patent, ohne
Firmenbindung. Jeder kann es auf jeder Hardware in jeder Sprache
implementieren. Das ist keine Lücke im Design — das ist der Kern
des Designs. Ein weltweites Netz, das ohne Erlaubnis wächst.

Der Moment, wo das aufhört ein Archiv zu sein und anfängt ein
Netz zu sein, ist nicht der Moment wo die Software fertig ist.
Die Software ist fertig genug. Es ist der Moment, wo genug
Menschen an genug Orten einen Pi mit einer MicroSD-Karte
aufstellen — weil dann jeder neue Knoten automatisch alle
anderen findet, und das Netz von selbst wächst.

Ein Smartphone in Tokyo.
Ein Raspberry Pi in einem Dorf ohne Strom.
Ein Meshtastic-Gerät in den Händen eines Wanderers.
Ein alter Laptop in einer Schulbibliothek.

Alle in einem einzigen logischen Netz.
Alle mit Zugang zum Wissen der Menschheit.
Alle ohne Erlaubnis, ohne Konto, ohne Firma dazwischen.

Das ist das Ziel. Nicht mehr und nicht weniger.

---

*Geschrieben in Offenburg, Deutschland, 2025. Erweitert Juli 2026.*
*Manuel Person / InnoBytix-IT*
*In Zusammenarbeit mit Claude (Anthropic) — als Werkzeug, nicht als Autor.*

*Lizenz: AGPL-3.0-or-later — Quellcode muss bei Weitergabe und Netzbetrieb offen bleiben.*
