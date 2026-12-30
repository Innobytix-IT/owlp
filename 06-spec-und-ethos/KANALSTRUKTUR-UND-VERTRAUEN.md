# OWLP — Kanalstruktur, Vertrauen & Desinformationsschutz

**Status:** Konzept, bestätigt durch Feldtest 2026-07-24  
**Gilt für:** owlp-chat-widget.js (v1-Browser), owlp2d.py (v2-nativ), meshtastic_bridge.py

---

## 1. Das Problem

In einer Krise sind Falschmeldungen genauso gefährlich wie das auslösende Ereignis selbst.  
Beispiele: „Der Deich ist gebrochen!", „Das Trinkwasser in Sektor 2 ist vergiftet!",  
eine veraltete Evakuierungswarnung, die Tage später erneut kursiert.

Da OWLP dezentral arbeitet und keine zentrale Instanz hat, die Nachrichten filtert,  
löst das Protokoll dieses Problem durch drei ineinandergreifende Schichten:

1. **Technisch** — kryptografische Signaturen + Zeitstempel-Schutz  
2. **Strukturell** — getrennte Kanäle mit unterschiedlichen Schreibrechten  
3. **Sozial** — lokale Nähe als natürlicher Faktencheck

---

## 2. Kanalstruktur

### 2.1 Die drei logischen Kanäle

| Kanal-ID     | Anzeigename       | Schreibrecht                    | Zweck |
|--------------|-------------------|--------------------------------|-------|
| `lagebericht`| Lagebericht       | Nur Einsatzleitung (signiert)  | Offizielle Durchsagen, Entwarnungen, Lageberichte |
| `general`    | Allgemein         | Alle Teilnehmer                | Freier Bürger-Chat, Nachbarschaftshilfe |
| `notfall`  | Notfall           | Alle Teilnehmer                | Direkte Hilferufe an die Wache |

**Grundregel:** Der `lagebericht`-Kanal ist für Bürger ein Nur-Lese-Kanal.  
Bürger können lesen, was offiziell gilt. Schreibversuche ohne gültige Signatur werden  
vom Widget ignoriert und vom Server abgewiesen.

### 2.2 Widget-Darstellung

Das Chat-Widget zeigt die drei Kanäle als Tabs. Reihenfolge: Lagebericht · Allgemein · Notfall.

- Nachrichten im `lagebericht`-Kanal **ohne** gültige Signatur der Einsatzleitung  
  werden mit einem Warnhinweis versehen: `[NICHT VERIFIZIERT]`
- Nachrichten **mit** gültiger Signatur erhalten ein Badge: `[✓ EINSATZLEITUNG]`
- Nachrichten älter als die konfigurierte Verfallszeit werden ausgegraut:  
  `[VERALTET — vor 14 Std.]`

---

## 3. Meshtastic-Kanal-Mapping (1:1)

### 3.1 Feste Zuordnung

Meshtastic unterstützt bis zu 8 Kanäle (Index 0–7).  
OWLP belegt **drei davon fest** — alle OWLP-Knoten und die Bridge müssen  
diese Zuordnung identisch kennen:

| Meshtastic-Kanal-Index | Empfohlener Kanalname (Meshtastic-Seite) | OWLP-Kanal-ID | Anzeigename im Widget |
|------------------------|------------------------------------------|----------------|-----------------------|
| **0**                  | `General` (Primärkanal, Pflicht)         | `general`      | Allgemein             |
| **1**                  | `Notfall`                                | `notfall`      | Notfall               |
| **2**                  | `Lagebericht`                            | `lagebericht`  | Lagebericht           |
| 3–7                    | frei / zukünftige Erweiterung            | —              | —                     |

> **Stand der Implementierung (2026-08-03) — zwei getrennte Nummernräume**
>
> Diese Tabelle beschreibt die **Meshtastic-Hardware-Kanäle 0–7**. Davon
> zu unterscheiden ist das **Kanal-Byte des Schmalbandformats**
> OWLP-SB-v1 (Nachtrag E, Offset 17). Beide sind Nummern, aber sie
> zählen Verschiedenes:
>
> | | Hardware-Kanäle 0–7 | SB-v1-Kanalbyte |
> |---|---|---|
> | Wo | Meshtastic-Funkgerät | OWLP-Paket auf der Luftschnittstelle |
> | Umsetzung | `mesh_channel_name()` — **namensbasiert**, alles wird zu `meshtastic` bzw. `meshtastic:<Kanalname>` | `KANAL_INDEX` / `KANAL_NAME` |
> | Belegung | diese Tabelle (Ziel) | `general` 0 · `notfall` 1 · `meshtastic` 2 · `lagebericht` 3 |
>
> Die feste Zuordnung dieser Tabelle ist **noch nicht umgesetzt**: Die
> Brücke bildet heute jeden Hardware-Kanal namensbasiert in den
> `meshtastic*`-Namensraum ab und kennt weder eine Slot-Bindung an
> `notfall` noch an `lagebericht`. Das SB-v1-Byte kennt seit 2026-08-03
> beide Kanäle mit eigenem Index — sie kollidieren dort also nicht mehr.
>
> **Regel für das SB-v1-Byte: nur anhängen, nie umnummerieren.** Ein
> Empfänger mit älterer Tabelle ordnet eine verschobene Nummer sonst dem
> falschen Kanal zu — bei `notfall` käme eine Notfallmeldung als
> Geplauder an.
>
> Offen bleibt die Schreibrechts-Prüfung für `lagebericht` (Signatur der
> Einsatzleitung) — der Kanal hat einen Platz, aber noch keine
> Durchsetzung. Als Aufgabe **A5** in `PROJEKTPLAN.md` §4 vorgemerkt.
> Bis dahin gilt: nicht bewerben. Ein Kanal, dem man Amtlichkeit ansehen
> soll, ohne dass etwas prüft, verleiht beliebigen Meldungen Autorität —
> das ist schlechter als gar kein Lagebericht-Kanal.

**Warum Index 0 für `general`?**  
Meshtastic-Geräte senden und empfangen auf Kanal 0 by default.  
Jedes frisch gestartete Gerät kann sofort am Allgemein-Chat teilnehmen,  
ohne Konfiguration.

### 3.2 Bridge-Verhalten (meshtastic_bridge.py)

Die Bridge liest den Kanal-Index aus dem eingehenden Paket:

```python
channel_index = packet.get('channel', 0)   # Meshtastic-Feld: 'channel' (int 0-7)
```

Mapping auf OWLP-Kanal-ID:

```python
CHANNEL_MAP = {
    0: 'general',
    1: 'notfall',
    2: 'lagebericht',
}
owlp_channel = CHANNEL_MAP.get(channel_index, 'general')  # Fallback: general
```

Die Bridge leitet die Nachricht mit dem Feld `"channel": owlp_channel` an `owlp2d.py` weiter.  
`owlp2d.py` gibt `channel` unverändert in die OWLP-Broadcast-Envelope weiter.  
Das Chat-Widget (v1) und owlp2d-Clients (v2) zeigen die Nachricht im richtigen Tab.

**Senderichtung (OWLP → Meshtastic):**  
Nachrichten aus dem `lagebericht`-Kanal werden von der Bridge **nicht** an Meshtastic  
weitergeleitet, es sei denn, die Signatur der Einsatzleitung ist vorhanden und gültig.  
`general` und `notfall` werden ohne Einschränkung weitergeleitet.

### 3.3 Dynamische Kanäle (Erweiterung)

Falls zukünftig weitere Meshtastic-Kanäle genutzt werden (z. B. Index 3 für  
einen Sanitäts-Kanal), zeigt das Widget automatisch einen neuen Tab mit  
dem Meshtastic-Kanalnamen als Anzeigenamen.  
Der Widget-Code darf keine feste Anzahl Tabs annehmen — er iteriert über  
die empfangenen Kanal-IDs und erzeugt Tabs dynamisch.

Implementierungsregel:
```javascript
// Gut: dynamisch
const knownChannels = new Set(messages.map(m => m.channel));
knownChannels.forEach(ch => renderTab(ch));

// Schlecht: hardcodiert
renderTab('general');
renderTab('notfall');
renderTab('lagebericht');
```

**Praxisbeispiel — privater Familienkanal:**  
Familie Müller konfiguriert auf ihren Meshtastic-Geräten Kanal 3 mit dem Namen `Familie`  
und einem gemeinsamen Schlüssel (reine Meshtastic-Funktion, OWLP muss nichts tun).  
Die Bridge empfängt Nachrichten auf Index 3, das Widget erzeugt automatisch  
einen Tab `Familie` — neben Lagebericht, Allgemein und Notfall.  
Die Familie chattet in ihrem Kanal, ohne dass die Einsatzleitung es sieht  
oder etwas konfigurieren muss. Das funktioniert ohne eine einzige Codeänderung,  
solange die Tab-Erzeugung dynamisch bleibt.

---

## 4. Kryptografische Signaturen (Einsatzleitung)

### 4.1 Verfahren

- Algorithmus: **Ed25519** (klein, schnell, kein Zufall zur Verifikation nötig)
- Der Kat-Leuchtturm (Pi oder Laptop der Einsatzleitung) generiert beim ersten Start  
  ein Schlüsselpaar: `ed25519_priv.key` / `ed25519_pub.key`
- Jede Nachricht im `lagebericht`-Kanal wird mit dem privaten Schlüssel signiert
- Das Signaturfeld im OWLP-Umschlag: `"sig": "<base64-Ed25519-Signatur>"`
- Verifikation: `pubkey` + `msg_id` + `timestamp` + `body.text` → Signatur prüfen

### 4.2 Der Papier-Anker

Wie wissen Bürger, welcher öffentliche Schlüssel echt ist?

**Beim Aufstellen des Kat-Leuchtturms** druckt oder schreibt die Einsatzleitung  
einen Zettel aus und klebt ihn an die Eingangstür der Notunterkunft / Turnhalle:

```
OWLP Krisennetz — Lageberichte erkennt ihr an der Schlüssel-ID:
  a1b2c3d4e5f6...  (erste 16 Zeichen des öffentlichen Schlüssels)
Zeigt diese ID im App dem [✓ EINSATZLEITUNG]-Badge.
```

Niemand ohne den privaten Schlüssel des Koffers kann diesen digitalen Stempel fälschen.

### 4.3 Status

Ed25519-Signaturen sind in §13.3 der OWLP v2 Spec vorgesehen.  
Implementierung im Widget und in owlp2d.py steht noch aus.  
**Priorität:** mittel — erst nach Pi-Image und Zero-Config-Mesh.

---

## 5. Zeitstempel-Schutz gegen veraltete Warnungen

Ein häufiges Phänomen: alte Warnungen („Evakuierung Sektor 2!") werden  
Tage später erneut von Hand weitergeleitet und lösen Panik aus.

**Lösung:**

- Jede OWLP-Nachricht trägt einen `timestamp` (Unix-Sekunden, Absenderzeit)
- Das Widget prüft: `now - timestamp > WARN_AGE_SECONDS`
- Standard: `WARN_AGE_SECONDS = 3 * 3600` (3 Stunden)
- Darstellung ausgegraut + Hinweis: `[VERALTET — vor 14 Std.]`
- Lagebericht-Nachrichten: Verfallszeit konfigurierbar durch Einsatzleitung (`6h` Standard)

---

## 6. Soziale Abwehr (Mensch)

Technik allein filtert keine Gerüchte im freien Bürger-Chat.  
In einem lokalen Mesh greifen jedoch soziale Mechanismen, die im globalen Internet  
nicht existieren:

**Das De-Anonymisierungs-Prinzip:**  
Die Reichweite ist physisch begrenzt (WLAN: ~100 m, LoRa: wenige km).  
Wenn jemand im Allgemein-Chat schreibt „Brunnen 3 ist verseucht!",  
antwortet 3 Minuten später ein Nachbar:  
„Ich stehe jetzt am Brunnen 3, das Wasser ist sauber."  
Die physische Nähe ermöglicht extrem schnellen lokalen Faktencheck.

**Das Papier schlägt das Gerücht:**  
Am Kat-Leuchtturm gilt: Was auf der Wandtafel/Tür steht, ist offiziell.  
Das OWLP-Netz verstärkt das Papier digital — es ersetzt es nicht.

---

## 7. Gerätewahl: Dediziertes Gerät empfohlen

OWLP öffnet einen Netzwerkport (Standard: 8080) für alle Geräte im selben WLAN.
Das ist gewollt — es ist der Zweck des Systems.

**Was das bedeutet:** Wer sich mit dem OWLP-Netz verbindet, ist im selben lokalen
Netzwerk wie das Gerät auf dem OWLP läuft. Das gilt unabhängig davon ob OWLP
auf einem Router-WLAN oder einem selbst aufgespannten Hotspot läuft.

OWLP selbst liefert nur den Inhalt des `web/`-Ordners aus — keine privaten Dateien,
kein Zugriff auf das Dateisystem. Aber ein Gerät im LAN kann grundsätzlich andere
offene Ports und Dienste auf demselben Gerät erreichen.

**Empfehlung:**

> Nutze für OWLP ein Gerät, das ausschließlich für OWLP bestimmt ist —
> einen alten Laptop, einen Raspberry Pi, ein ausgemustertes Tablet.
> Dieses Gerät hat keine privaten Daten und kann bedenkenlos für alle geöffnet werden.

Der persönliche Haupt-Laptop ist die Notlösung für den Ernstfall wenn nichts
anderes verfügbar ist — nicht das Zielgerät für den regulären Betrieb.

**Praktische Geräteempfehlungen (aufsteigend nach Idealfall):**

| Gerät | Eignung | Hinweis |
|---|---|---|
| Persönlicher Haupt-Laptop | ⚠️ Notlösung | Private Daten vorhanden, nur im Ernstfall |
| Alter/ausgemusterter Laptop | ✅ Gut | Neu aufsetzen, nur OWLP drauf |
| Raspberry Pi 4 / 5 | ✅ Ideal | Klein, lautlos, stromsparend, kein Display nötig |
| Raspberry Pi Zero 2W | ✅ Ideal für LoRa | Mit Meshtastic-HAT kombinierbar |

---

## 8. Zusammenfassung

OWLP verhindert Falschmeldungen nicht durch Zensur im Bürger-Chat,  
sondern durch klare Schichtentrennung:

| Schicht      | Mechanismus                                | Status |
|--------------|-------------------------------------------|--------|
| Kanal-Trennung | Lagebericht / Allgemein / Notfall (Tabs) | Geplant (Widget-Erweiterung) |
| Signatur     | Ed25519, Badge im Widget                  | Spec vorhanden, Code ausstehend |
| Zeitstempel  | Verfall + Grau-Darstellung               | Spec vorhanden, Code ausstehend |
| Meshtastic   | 1:1-Mapping Index → Kanal-ID             | Bridge-Code vorbereitet |
| Sozial       | Physische Nähe, Papier-Anker             | Operativ, kein Code nötig |

**Was Bürger im Ernstfall wissen:**  
„Was im Lagebericht steht, stimmt.  
Was im Allgemein-Chat steht, ist Nachbarschafts-Funk."
