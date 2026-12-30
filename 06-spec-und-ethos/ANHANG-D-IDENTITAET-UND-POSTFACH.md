# OWLP — Nachtrag D: Schlüsselidentität, Signaturkette und Postfach

## Technische Spezifikation zur Überprüfbarkeit von Herkunft und Vollständigkeit

*Zusatzdokument zur OWLP-v2-Spezifikation. Ergänzt und präzisiert §13.3.*

*Version 1.0 — August 2026*
*Lizenz: AGPL-3.0-or-later — Quellcode muss bei Weitergabe und Netzbetrieb offen bleiben*

---

## Vorbemerkung an den Erbauer

Dieser Text ist so geschrieben, dass er allein genügt. Wer ihn auf Papier
in der Hand hält, eine beliebige Programmiersprache beherrscht und Zugang
zu einer Ed25519-Bibliothek hat, kann OWLP von Grund auf neu bauen und mit
bestehenden Knoten reden.

Kryptografie ist hier **nicht abzutippen**. Ed25519 ist ein weltweiter
Standard (RFC 8032). Go bringt es in der Standardbibliothek mit, PHP über
libsodium, Python über das Paket `cryptography`, C über libsodium oder
TweetNaCl. Es genügt zu wissen, dass Ed25519 gemeint ist — die Rechnung
selbst übernimmt die jeweilige Bibliothek.

Die einzige Ausnahme ist der Browser: Er gibt seine eingebaute Kryptografie
nur über HTTPS frei, OWLP läuft aber meist über `http://192.168.x.x`. Dort
liegt eine mitgelieferte JavaScript-Bibliothek bei (`nacl-fast.js`). Sie ist
**austauschbar** — jede Ed25519-Implementierung tut es. Wer OWLP auf einem
Server, einem Mikrocontroller oder in einer anderen Sprache neu baut,
braucht diese Datei nicht.

Alle Werte in diesem Dokument sind **hexadezimal**, in Kleinbuchstaben,
ohne Trennzeichen. Das ist Absicht: Hex kennt nur `0`–`9` und `a`–`f`,
lässt sich vorlesen, in Vierergruppen prüfen und vom Papier abschreiben,
ohne dass große und kleine Buchstaben verwechselt werden können.

---

## D.1 Knotenidentität

### D.1.1 Schlüsselpaar

Jeder Knoten erzeugt **einmalig** ein Ed25519-Schlüsselpaar und bewahrt den
32 Byte langen Seed dauerhaft auf. Aus dem Seed wird das Schlüsselpaar bei
jedem Start neu abgeleitet.

Der Seed ist das Geheimnis des Knotens. Er verlässt das Gerät nie und
gehört auf keinen Ausdruck.

### D.1.2 Ableitung der Knoten-ID

```
knoten_id = hex( SHA-512( öffentlicher_schlüssel )[0..15] )
```

Also: SHA-512 über die 32 Rohbytes des öffentlichen Schlüssels, davon die
**vorderen 16 Byte**, hexadezimal geschrieben — **32 Hex-Zeichen**.

Die ID ist damit keine Zuteilung, sondern eine Berechnung. Sie lässt sich
nicht aussuchen und nicht beanspruchen: Wer eine bestimmte ID führen will,
müsste einen Schlüssel finden, der genau diesen Fingerabdruck ergibt.

Frühere Fassungen ließen den Knoten seine ID wünschen und den Server sie
abnicken. Das war angreifbar — wer wusste, welche ID jemand benutzt, konnte
sie nach dessen Abmeldung übernehmen und trat für alle anderen als diese
Person auf.

**Warum 16 Byte und nicht 8:** Bei 8 Byte könnte ein Angreifer so lange
Schlüssel erzeugen, bis einer denselben Fingerabdruck ergibt wie sein Opfer
— rund vier Milliarden Versuche, auf heutiger Hardware erreichbar. Bei 16
Byte liegt das außer Reichweite.

### D.1.3 Übertragungsformate

| Feld | Länge | Inhalt |
|---|---|---|
| `from`, `to` | 32 Hex-Zeichen | Knoten-ID |
| `pubkey` | 64 Hex-Zeichen | öffentlicher Schlüssel, 32 Byte |
| `sig` | 128 Hex-Zeichen | Ed25519-Signatur, 64 Byte |
| `prev` | 32 Hex-Zeichen | Fingerabdruck der Vorgängernachricht |

---

## D.2 Signaturbasis

### D.2.1 Feldkodierung

Jedes Feld wird als **Byte-Länge, Doppelpunkt, Inhalt** geschrieben:

```
feld(wert) = dezimale_byte_länge(wert) + ":" + wert
```

Die Länge zählt **Bytes in UTF-8**, nicht Zeichen. Ein „ü" ist zwei Byte,
ein Emoji vier. Wer hier Zeichen zählt, erzeugt Signaturen, die auf anderen
Systemen fälschlich als ungültig gelten.

Fehlende Felder gelten als leerer Text: `0:`

**Warum Längenpräfixe:** Ohne sie wäre die Zerlegung mehrdeutig. Die Felder
`from="ab"`, `to="cd"` und `from="abc"`, `to="d"` ergäben beide `abcd` —
zwei verschiedene Nachrichten mit derselben Signatur. Mit Längen wird daraus
`2:ab2:cd` gegenüber `3:abc1:d`. Ein unsichtbares Trennzeichen wäre
ebenfalls denkbar gewesen, aber auf Papier nicht darstellbar und beim
Übertragen leicht zu verlieren.

### D.2.2 Basis einer Chat-Nachricht

```
basis = "owlp-msg-v1"
      + feld(type)
      + feld(from)
      + feld(to)
      + feld(channel)
      + feld(text)
      + feld(timestamp)
      + feld(msg_id)
      + feld(seq)
      + feld(prev)
```

Die Reihenfolge ist bindend.

Nicht enthalten sind `sender_name` (nur ein Anzeigename, ohne Bedeutung für
die Herkunft) und `ttl` (ändert sich unterwegs, siehe D.4.2).

Dies erweitert §13.3, der nur `text` und `timestamp` signierte. Damit blieben
Kanal, Absender und Kennung ungeschützt: Eine echte Nachricht ließ sich aus
dem allgemeinen in den Notfallkanal umhängen, ohne dass die Signatur brach.

### D.2.3 Basis des Anmeldenachweises

```
basis = "owlp-reg-v1" + feld(pubkey) + feld(zeitstempel_ms)
```

Das abweichende Präfix trennt die Anwendungsfälle: Eine Signatur aus der
Anmeldung kann nicht als Chat-Nachricht durchgehen und umgekehrt.

### D.2.4 Prüfung einer empfangenen Nachricht

Drei Schritte, alle nötig:

1. Fehlen `sig` oder `pubkey`, gilt die Nachricht als **unsigniert**. Sie
   darf angezeigt werden, ist aber als ungeprüft zu kennzeichnen.
2. Ergibt `SHA-512(pubkey)[0..15]` **nicht** den Wert von `from`, ist die
   Nachricht **ungültig** und zu verwerfen. Ohne diesen Schritt könnte
   jeder mit einem beliebigen eigenen Schlüssel unter fremdem Namen
   schreiben.
3. Prüft die Ed25519-Signatur über die Basis aus D.2.2 nicht, ist die
   Nachricht **ungültig** und zu verwerfen.

Diese Prüfung findet **beim Empfänger** statt, nicht auf einem Server. Das
ist der Kern: Die Nachricht trägt ihre Echtheit selbst, unabhängig davon,
welchen Weg sie genommen hat — über einen Signaling-Server, über einen
Nachbarknoten, über Funk oder auf einem Datenträger.

---

## D.3 Signaturkette

### D.3.1 Zweck

Signaturen verhindern Fälschung, aber nicht **Unterschlagung**. Ein
Zwischenknoten könnte eine Nachricht spurlos verschwinden lassen. Die Kette
macht das sichtbar.

Jeder Absender führt seine **eigene** Kette. Es gibt bewusst keine
gemeinsame Kette über alle Teilnehmer: Eine solche müsste laufend
abgestimmt werden — der aufwendige Teil einer Blockchain — wäre auf
Akkugeräten unbezahlbar und setzte gleichzeitig erreichbare Knoten voraus.
Im Krisenfall ist beides nicht gegeben. Zwei Nachrichten verschiedener
Absender widersprechen sich ohnehin nie; es gibt nichts zu einigen.

### D.3.2 Felder

- `seq` — laufende Nummer des Absenders, beginnt bei 1, lückenlos steigend
- `prev` — Fingerabdruck der vorherigen eigenen Nachricht, bei `seq = 1` leer

```
fingerabdruck(nachricht) = hex( SHA-512( basis(nachricht) )[0..15] )
```

Der Kettenstand (`seq` und letzter Fingerabdruck) wird dauerhaft gespeichert.
Er ist **nach** dem Signieren fortzuschreiben: Bricht etwas dazwischen ab,
bleibt lieber eine Nummer ungenutzt, als dass zwei Nachrichten dieselbe
tragen — das sähe für Empfänger wie ein Fälschungsversuch aus.

### D.3.3 Auswertung beim Empfänger

| Lage | Bedeutung |
|---|---|
| `seq` = höchste + 1 | schließt lückenlos an |
| `seq` > höchste + 1 | Lücke — die dazwischen fehlen |
| `seq` ≤ höchste, unbekannt | Nachzügler, schließt eine Lücke |
| `seq` bekannt, gleicher Fingerabdruck | Doppelte Zustellung |
| `seq` bekannt, **anderer** Fingerabdruck | **Kettenbruch** |
| `prev` passt nicht zum Vorgänger | **Kettenbruch** |

Ein Kettenbruch ist nicht durch Übertragungsfehler erklärbar. Er bedeutet,
dass ein Absender zwei verschiedene Nachrichten unter derselben Nummer
verbreitet hat. Solche Nachrichten sind zu verwerfen.

### D.3.4 Speichergrenzen

Ohne Grenzen wüchse der Speicher mit jeder je empfangenen Nachricht.

- **64** Fingerabdrücke je Absender (Fenster für die Lückenerkennung)
- **500** verfolgte Absender, danach fällt der älteste heraus
- Lücken außerhalb des Fensters werden nicht mehr gemeldet

Gemessen: 600 Absender mit je 20 Nachrichten belegen rund 1,8 MB.

---

## D.4 Verbreitung im Netz

### D.4.1 Weiterreichen statt Einzelversand

Eine Rundnachricht geht an die **direkten Nachbarn**. Jeder Empfänger reicht
sie an seine eigenen Nachbarn weiter — außer an den, von dem sie kam.

Der Aufwand jedes Geräts hängt damit an der Zahl seiner Nachbarn, nicht an
der Zahl der Teilnehmer. Simuliert über verschieden große Netze: bei 200
wie bei 5000 Knoten rund **acht Sendungen je Gerät**, und alle Knoten werden
erreicht. Vorher sprach der Absender jeden Teilnehmer einzeln an — bei 5000
Teilnehmern 5000 Sendungen von einem Gerät.

Weitergereicht wird **nur, was geprüft ist**. So trägt niemand
unwissentlich Fälschungen weiter.

**Für Funkstrecken gilt das nicht unverändert.** Über LoRa teilen sich alle
dieselbe Frequenz; dort ist nicht die Last des einzelnen Geräts knapp,
sondern die gesamte Sendezeit. Funkbrücken brauchen engere Grenzen.

### D.4.2 Sprungbegrenzung

Das Feld `ttl` (§13.4) beginnt bei **8** und wird bei jedem Weiterreichen
um eins verringert. Bei 0 endet die Weitergabe.

`ttl` steht **außerhalb** der Signatur, weil es sich unterwegs ändert. Der
Schutz gegen Manipulation daran ist nicht die Signatur, sondern die
Wiedererkennung: Eine bereits gesehene `msg_id` wird nicht erneut
weitergereicht, unabhängig vom Zählerstand. Das verhindert auch Kreisläufe.

Empfänger merken sich mindestens **5000** zuletzt gesehene Kennungen. Zu
wenige wären gefährlich: Fällt eine Kennung heraus, während noch Kopien
unterwegs sind, gilt die Nachricht als neu und läuft erneut durchs Netz.

---

## D.5 Postfach

### D.5.1 Zweck

Eine Nachricht an einen gerade nicht erreichbaren Empfänger wird verwahrt
statt verworfen und beim nächsten Erscheinen zugestellt.

Zuvor verlor jeder, der länger als eine Minute weg war — Akku leer, kurz
außer Reichweite, Gerät neu gestartet — alles, was in der Zeit ankam. Der
Absender erfuhr davon nichts.

Dass eine Ablage entsteht, ist eine Abweichung vom Grundsatz, dass das Netz
nur auf den Geräten der Menschen lebt. Sie ist vertretbar, **weil** die
Nachrichten signiert sind: Der Verwahrer kann nichts verändern und nichts
erfinden. Zurückhalten könnte er sie — und genau das fällt durch D.3 auf.

Auf Dauer sollten auch Endgeräte Postfächer für andere tragen. Dann ist der
Server nur noch eine Ablage unter vielen.

### D.5.2 Grenzen

| Größe | Wert | Begründung |
|---|---|---|
| Aufbewahrung | 24 Stunden | deckt Nacht und Arbeitstag ab |
| je Empfänger | 100 Nachrichten | |
| gesamt je Server | 5000 Nachrichten | ein Raspberry Pi soll nicht volllaufen |

Ist das Postfach voll, weicht die **älteste Nachricht im größten Fach**. So
trifft die Verdrängung den Vielschreiber und nicht den, der eine einzelne
wichtige Nachricht erwartet.

Nachrichten mit gleicher `msg_id` werden nur einmal abgelegt.

### D.5.3 Antwort an den Absender

Die Ablage meldet zurück, was geschehen ist:

- `"zustellung": "direkt"` — Empfänger war erreichbar
- `"zustellung": "postfach"` — eingelagert
- `"zustellung": "verworfen"` — kein Platz

Beim Abholen nennt das Feld `nachgereicht` die Anzahl der zugestellten
wartenden Nachrichten.

### D.5.4 Vervielfältigung

Der **Absender** legt jede Nachricht bei mehreren Servern ab (höchstens
drei). Server gleichen ihre Postfächer **nicht** untereinander ab.

Das ist Absicht: Im Krisenfall sind Server oft gegenseitig nicht erreichbar
— getrennte Netze, verschiedene Inseln. Ein Abgleich zwischen ihnen käme
nie zustande. Ein Mensch, der von einer Insel zur anderen geht, verbindet
sie trotzdem: Sein Gerät liefert unterwegs ab, was es dabei hat.

Nebenbei bleiben die Server dadurch einfach. Sie kennen einander nicht,
brauchen keine Vertrauensbeziehung, und ein übernommener Server kann keine
anderen anstecken.

---

## D.6 Anmeldung am Signaling-Server

Der Knoten sendet:

| Feld | Inhalt |
|---|---|
| `pubkey` | öffentlicher Schlüssel, 64 Hex-Zeichen |
| `reg_ts` | aktuelle Zeit in Millisekunden |
| `reg_sig` | Signatur über die Basis aus D.2.3 |

Der Server:

1. berechnet die ID selbst aus `pubkey` (D.1.2) — er übernimmt **keine**
   vom Knoten gewünschte ID
2. weist ab, wenn `reg_ts` mehr als zwei Minuten abweicht (ein
   mitgeschnittener Nachweis soll später nicht mehr gelten)
3. weist ab, wenn die Signatur nicht prüft
4. bewahrt `pubkey` auf und gibt ihn in der Teilnehmerliste weiter, damit
   Empfänger Signaturen prüfen können

Kann ein Server Ed25519 nicht prüfen, **darf** er Schritt 2 und 3
überspringen. Das ist vertretbar: Die Sicherheit liegt bei den Empfängern.
Eine ID ohne den passenden privaten Schlüssel nützt niemandem — man könnte
sie besetzen, aber unter ihr keine gültige Nachricht verschicken.

Weicht die vom Server vergebene ID vom eigenen Fingerabdruck ab, ist dieser
Server **unbrauchbar** und zu meiden: Was dort für uns ankäme, träfe eine
andere Identität als die, unter der wir signieren.

---

## D.7 Prüfvektor

Zum Abgleich einer Neuimplementierung. Seed: 32 Byte, jedes Byte `0x07`.

```
seed        07070707070707070707070707070707
            07070707070707070707070707070707

pubkey      ea4a6c63e29c520abef5507b132ec5f9
            954776aebebe7b92421eea691446d22c

knoten_id   bdde639d58b423eed69b2244e6e93cbf
```

Wer denselben Seed einsetzt und diesen öffentlichen Schlüssel und diese
Knoten-ID erhält, hat D.1 korrekt umgesetzt.

Beispiel einer Signaturbasis — Nachricht `chat_broadcast` vom obigen Knoten,
Kanal `general`, Text `Hallo`, Zeitstempel `1000`, Kennung `m1`, `seq` 1,
`prev` leer:

```
owlp-msg-v114:chat_broadcast32:bdde639d58b423eed69b2244e6e93cbf0:7:general5:Hallo4:10002:m11:10:
```

Man erkennt die Struktur: `14:chat_broadcast` (14 Byte), `32:bdde…` (32
Byte ID), `0:` (leeres `to`), `7:general`, `5:Hallo`, `4:1000`, `2:m1`,
`1:1` (seq), `0:` (leeres prev).

---

## D.8 Was dieser Nachtrag nicht löst

**Reichweite über acht Sprünge hinaus.** Das Fluten endet bei `ttl` 0.
Entfernte Netze erreicht eine Nachricht nur über das Postfach und über
Menschen, die zwischen ihnen wandern. Für Verbindungen über Kontinente —
Erdkabel, Richtfunk, Satellit — braucht es Wegewahl statt Fluten: Jeder
Knoten kennt dann nicht mehr alle Teilnehmer, sondern nur Nachbarn und
Wegweiser. Der Aufwand wächst damit logarithmisch statt linear; vierzig
Wegweiser reichen für eine Million Teilnehmer.

**Ungleiche Wege.** Zwischen Glasfaser und Kurzwelle liegt der Faktor eine
Million in der Übertragungsrate. Eine Wegewahl muss diese Kosten kennen,
sonst blockiert eine einzelne große Nachricht eine Funkstrecke für Stunden.

**Signaturen über Funk.** Eine signierte Nachricht ist als JSON rund 430
Byte groß, ein LoRa-Paket fasst 228. Für Meshtastic braucht es eine
kompakte Binärform: Signatur und Kennungen in Rohbytes statt Hex, der
öffentliche Schlüssel entfällt, weil der Empfänger ihn kennt oder einmalig
nachholt. Damit läge der Zusatzaufwand bei rund 100 statt 200 Byte.

Bis dahin gilt: Nachrichten aus dem Funknetz kommen **unsigniert** an und
sind als ungeprüft zu kennzeichnen. Das ist ehrlicher, als eine Sicherheit
vorzutäuschen, die über Funk nicht besteht.
