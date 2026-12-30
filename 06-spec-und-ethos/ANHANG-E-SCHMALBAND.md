# OWLP — Nachtrag E: Schmalband-Modus und Binärformat

## Zwei Betriebsmodi für zwei Welten

*Zusatzdokument zur OWLP-v2-Spezifikation.*

*Version 1.0 — August 2026*
*Lizenz: AGPL-3.0-or-later — Quellcode muss bei Weitergabe und Netzbetrieb offen bleiben*

---

## Vorbemerkung

OWLP kennt zwei Betriebsmodi. Der Wechsel ist keine Konfiguration — er
ergibt sich aus dem Übertragungsweg.

Wer im selben WLAN sitzt oder über einen Server erreichbar ist, nutzt
automatisch den **Breitband-Modus**: Signaturen, Ketten, verschlüsselte
Direktkanäle, alle Merkmale aus Nachtrag D.

Wer über LoRa, Amateurfunk, Richtfunk oder Licht-Morsecode kommuniziert,
nutzt den **Schmalband-Modus**: nur Text, minimaler Overhead, keine
Signatur. Ein LoRa-Paket fasst 228 Byte; eine signierte OWLP-Nachricht im
Breitband-Format belegt allein durch Signaturbytes und Hex-Schreibweise
rund 430 Byte — mehr als doppelt so viel, wie der Kanal trägt.

Beide Modi koexistieren im selben Netz. Eine **Brücke** übersetzt zwischen
ihnen. Schmalband-Nachrichten erscheinen im Breitband-Chat mit einem
`[LoRa]`-Kennzeichen — sichtbar anders, aber nicht ausgeschlossen.

---

## E.1 Breitband-Modus

Übertragungswege: WiFi, Ethernet, Internet, WebRTC.

Alle Merkmale aus Nachtrag D sind aktiv:

- Ed25519-Signatur auf jeder Nachricht
- Schlüsselbasierte Knoten-ID (unveränderlich, ableitbar)
- Kettennummern (`seq`, `prev`) zur Lückenerkennung
- Postfach für Offline-Empfänger
- Mesh-Flooding mit `ttl = 8`
- Verschlüsselter Direktkanal via ECDH + AES-256-GCM

Nachrichtenformat: JSON, Felder in Hex, typischer Umfang 300–450 Byte.

---

## E.2 Schmalband-Modus

Übertragungswege: LoRa (Meshtastic), Amateurfunk, Richtfunk, Licht.

### E.2.1 Was entfällt

| Merkmal | Grund |
|---|---|
| Signatur (64 Byte raw, 128 Hex) | passt nicht in 228-Byte-Paket |
| Öffentlicher Schlüssel (32 Byte) | würde weiteren Platz kosten |
| Kettennummern `seq`, `prev` | kein Platz; keine Verifikation möglich |
| Hex-Schreibweise | zu viel Overhead gegenüber Rohbytes |

### E.2.2 Was bleibt

| Merkmal | Form |
|---|---|
| Absender-ID | 8 Rohbytes (entspricht 16 Hex-Zeichen aus Nachtrag D) |
| Zeitstempel | 4 Byte (Unix-Sekunden) |
| Nachrichtenkennung | 3 Byte (für Duplikat-Erkennung im Netz) |
| Sprungbegrenzung | TTL im Flags-Byte, max 7 |
| Kanal | 1 Byte Index |
| Text | UTF-8, Rest des Pakets |

### E.2.3 Binärformat OWLP-SB-v1

```
Offset  Größe  Feld
──────  ─────  ──────────────────────────────────────────────────
     0      1  Magic: 0x4F ('O')
     1      1  Flags: [7..4] Version (0001 = v1)
               [3]    E — Encrypted (1 = PSK aktiv, → E.8)
               [2..0] TTL (0–7)
  2–9      8  Absender-ID (8 Rohbytes)
10–13      4  Zeitstempel (Unix-Sekunden, uint32 big-endian)
14–16      3  Nachrichtenkennung (uint24 big-endian, zufällig)
    17      1  Kanal-Index (→ E.2.4)
  18+    ≤210  Text (UTF-8, kein Nullterminator) — oder Ciphertext wenn E=1
──────  ─────
Overhead: 18 Byte  |  Nutzlast: maximal 210 Byte (unverschlüsselt)
                                          208 Byte (verschlüsselt, 2 Byte Verifikations-Tag)
```

### E.2.4 Kanal-Index

| Index | Kanal         |
|-------|---------------|
|     0 | Allgemein     |
|     1 | Notfall       |
|     2 | Meshtastic    |
| 3–253 | reserviert    |
|   254 | Broadcast     |
|   255 | Direktnachricht (DM) |

### E.2.5 Absender-ID im Schmalband

Die Absender-ID im Schmalband-Paket sind die **vorderen 8 Rohbytes**
der Breitband-Knoten-ID (welche selbst 16 Byte ist, aus SHA-512 des
öffentlichen Schlüssels abgeleitet — Nachtrag D, §D.1.2).

Ein Knoten, der beide Modi kennt, verwendet dieselbe ID in beiden
Welten. Ein reines Meshtastic-Gerät ohne OWLP-Schlüssel bildet
seine Meshtastic-Node-ID (`!2b3c4d5e`) deterministisch auf eine
virtuelle OWLP-ID ab: `node-mt-2b3c4d5e`.

---

## E.3 Brücken-Protokoll

Eine Brücke verbindet das Schmalband-Netz mit dem Breitband-Netz.
Sie übersetzt in **beide** Richtungen:

```
[Meshtastic-Gerät] ──LoRa──> [Brücke] ──HTTP POST /bruecke──> [OWLP-Signaling-Server]
                                                                       │
                                                              verteilt an alle Peers via
                                                              relay_messages beim nächsten /poll
                                                                       │
                                                              [Browser-Knoten] zeigt [LoRa]-Badge
```

### E.3.1 Eingehend: Schmalband → Breitband

Die Brücke sendet einen HTTP-POST an `/bruecke` des lokalen
Signaling-Servers:

```
POST /bruecke
Content-Type: application/json

{
  "from":        "node-mt-2b3c4d5e",
  "sender_name": "!2b3c4d5e",
  "text":        "Nachrichtentext",
  "channel":     "general",
  "msg_id":      "ab12cd",
  "timestamp":   1700000000000,
  "schmalband":  true
}
```

Der Server verteilt die Nachricht als `relay_messages`-Eintrag an alle
aktiven Breitband-Peers. Beim nächsten Poll-Zyklus (alle 5 Sekunden)
erscheint sie im Browser-Chat.

Das Feld `schmalband: true` signalisiert dem Empfänger, dass keine
Signatur vorhanden ist und keine erwartet werden darf. Die Nachricht
wird **nicht** verworfen — sie bekommt stattdessen ein `[LoRa]`-Badge.

### E.3.2 Ausgehend: Breitband → Schmalband

Nachrichten vom Browser-Chat zum Schmalband-Netz folgen demselben
Brücken-Knoten in umgekehrter Richtung. Der Brücken-Knoten empfängt
sie als normaler OWLP-Peer und reicht sie an das Funkgerät weiter.

Beim Senden über LoRa wird der Text auf 210 Byte (UTF-8) beschränkt.
Längere Nachrichten werden **nicht** stumm abgeschnitten, sondern mit
einem Ellipsis (`…`) abgeschlossen. Das Verhalten ist für den Absender
sichtbar (Zeichenzähler im Widget).

---

## E.4 Darstellung im Breitband-Chat

Schmalband-Nachrichten sind erkennbar anders als Breitband-Nachrichten,
aber kein zweiter Kanal — sie erscheinen in demselben Kanal, auf dem
sie gesendet wurden.

Das Widget zeigt je nach Kanal-Status:

```
[LoRa]     !2b3c4d5e   14:32    — offener Kanal, keine Verschlüsselung
[LoRa 🔑]  !2b3c4d5e   14:32    — PSK-gesicherter Kanal (Meshtastic-Verschlüsselung bestätigt)
[LoRa ?]   !2b3c4d5e   14:32    — verschlüsselt, aber PSK fehlt oder falsch
```

Das `[LoRa]`-Badge ersetzt das `ungeprüft`-Badge: Beide bedeuten „keine
Signatur", aber aus unterschiedlichen Gründen. `ungeprüft` zeigt an,
dass ein Breitband-Knoten keinen Schlüssel hat. `[LoRa]` zeigt an, dass
der Weg gar keinen Platz für Signaturen hatte.

`[LoRa 🔑]` zeigt an, dass der Meshtastic-Kanal per PSK gesichert ist —
der Radio-Layer hat bereits entschlüsselt, die Mitgliedschaft im Kanal
ist damit bestätigt (→ E.8).

---

## E.5 Was bleibt gültig, was nicht

| Eigenschaft | Breitband | Schmalband |
|---|---|---|
| Absender-ID unfälschbar | ja (abgeleitet) | nein (nur behauptet) |
| Text unverändert | ja (signiert) | nein (nur zugestellt) |
| Kanal-Mitgliedschaft | n.a. | optional per PSK (→ E.8) |
| Lückenerkennung | ja (seq/prev) | nein |
| Duplikat-Unterdrückung | ja (msg_id) | ja (msg_id, 24 Bit) |
| Reichweite | ttl × Hop | ttl × Hop (max 7) |
| Offline-Zustellung | ja (Postfach) | nein |

**Im Krisenfall gilt:** Eine `[LoRa]`-Nachricht ist nicht weniger wert
als ein Zettel, der durch mehrere Hände gegangen ist. Sie ist nicht
beglaubigt — aber sie ist da.

---

## E.6 Prüfvektor

Zum Abgleich einer Neuimplementierung des Binärformats.

Eingabe:

```
from_id_bytes  BD DE 63 9D 58 B4 23 EE          (erste 8 Byte der Knoten-ID aus Nachtrag D)
timestamp      1000        (Sekunden)
msg_id         0xAB12CD
kanal          0           (Allgemein)
ttl            7
text           "Hallo"
```

Erwartete Bytefolge (hex, 23 Byte gesamt):

```
4F 17 BD DE 63 9D 58 B4 23 EE 00 00 03 E8 AB 12 CD 00 48 61 6C 6C 6F
│  │  ╰──────────────────────╯ ╰────────╯ ╰──────╯ │  ╰──────────────╯
│  │  Absender-ID (8 Byte)    Zeitstempel msg_id   Kanal Text
│  Flags: 0x17 = 0001 0111 → Version=1, TTL=7
Magic 0x4F
```

Wer dieselben Eingaben erhält und diese Bytefolge ausgibt, hat E.2.3
korrekt umgesetzt.

---

## E.7 Was dieser Nachtrag nicht löst

**Individuelle Signaturen über LoRa.** Eine signierte Nachricht im Rohformat
(Signatur 64 Byte + öffentlicher Schlüssel 32 Byte = 96 Byte Zusatz) passt
mit dem übrigen Overhead knapp nicht in 228 Byte, wenn der Text länger als
100 Byte ist. PSK (→ E.8) beweist Kanal-Mitgliedschaft, aber nicht wer
innerhalb der Gruppe gesendet hat. Individuelle Signaturen über LoRa bleiben
ein offenes Problem.

**Zweiseitige Brücke vollständig.** Die Richtung Breitband → Schmalband
funktioniert (Texte aus dem Browser-Chat landen im Meshtastic-Netz), aber
der Absender im Browser weiß nicht, ob die Nachricht das Funkgerät
erreicht hat. Eine Empfangsbestätigung aus dem Schmalband-Netz wäre
nötig, ist aber im aktuellen Binärformat nicht vorgesehen.

**Kanal-Index 3–253 unbelegt.** Benutzerdefinierte Kanalnamen brauchen
entweder ein erweitertes Format (Länge + Name statt Byte) oder eine
verteilte Namensliste. Beides ist ein separates Thema.

---

## E.8 Kanal-PSK (Pre-Shared Key)

### E.8.1 Modell

PSK beweist **Kanal-Mitgliedschaft**, nicht individuelle Identität: Wer
eine entschlüsselbare Nachricht auf einem gesicherten Kanal sendet, kennt
den Schlüssel. Das ist dasselbe Modell wie Meshtastic selbst.

Der PSK wird **außerhalb von OWLP** verteilt — per QR-Code, persönlichem
Kontakt, oder bei einer Übung. Er muss vor dem Ernstfall bekannt sein.
OWLP transportiert ihn nicht.

### E.8.2 Zwei Schichten

| Schicht | Mechanismus | Wann |
|---------|-------------|------|
| Meshtastic-Radio-PSK | AES-256-CTR, in Firmware | Meshtastic-Kanal mit PSK konfiguriert |
| OWLP-SB-v1-PSK | HMAC-SHA256-CTR, in Bridge | Direktes LoRa ohne Meshtastic-Firmware |

**Meshtastic-Radio-PSK:** Die Meshtastic-Firmware verschlüsselt selbst. Die
Brücke erhält bereits entschlüsselten Klartext und markiert die Nachricht
mit `psk_ok: true` (`--psk-channel KANAL`-Argument). Das Widget zeigt
`[LoRa 🔑]`. Kein OWLP-eigenes Krypto nötig.

**OWLP-SB-v1-PSK:** Für direktes LoRa ohne Meshtastic-Firmware. Das E-Bit
(Flags-Byte Bit 3) zeigt an, dass der Payload verschlüsselt ist. Format
→ E.8.3.

### E.8.3 Verschlüsselungsschema (OWLP-SB-v1-PSK)

```
PSK:       beliebige Bytes (z.B. 16 oder 32 Byte, aus Hex-Konfiguration)
Nonce:     7 Byte = Zeitstempel (4 Byte) || Nachrichten-ID (3 Byte)
           — bereits im Paket-Header vorhanden, kein Extra-Overhead
Keystream: HMAC-SHA256(PSK, Nonce || Zähler-Byte), je 32-Byte-Block
Verschlüsselung: Klartext XOR Keystream (CTR-Modus, kein Padding)

Klartextaufbau vor Verschlüsselung:
  [0..1]  0x4F 0x57  — Verifikations-Tag ('OW')
  [2..]   UTF-8-Text, maximal 208 Byte

Nach Entschlüsselung: wenn Byte 0–1 ≠ 0x4F 0x57 → falscher PSK.
```

Keine externe Abhängigkeit: HMAC-SHA256 ist in Python-Stdlib (hmac +
hashlib) und in Browser-`crypto.subtle` verfügbar.

### E.8.4 Verhalten je Badge

| Badge | Bedeutung |
|-------|-----------|
| `[LoRa]` | Offener Kanal — keine Verschlüsselung, keine Signatur |
| `[LoRa 🔑]` | PSK-gesicherter Kanal — Mitgliedschaft bestätigt |
| `[LoRa ?]` | Verschlüsselt, aber PSK fehlt oder ist falsch |

### E.8.5 Konfiguration (Brücke)

```bash
# Meshtastic-Radio-PSK (Firmware entschlüsselt):
python meshtastic_bridge.py --transport serial --mode http \
    --sig-url http://127.0.0.1:8080 \
    --psk-channel meshtastic \
    --psk-channel notfall

# OWLP-SB-v1-PSK (noch nicht für Produktiveinsatz — direktes LoRa):
# --channel-key meshtastic:A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4  (geplant)
```
