# Audio-FSK-Brücke

Verbindet zwei OWLP-Netze über Walkie-Talkie oder Soundkarte.

## Funktionsprinzip

```
[Stick A]  OWLP → /bruecke_raus → FSK-Ton → 🔊 ~~Funk~~ 🎤 → FSK-Dekoder → /bruecke → OWLP  [Stick B]
```

**FSK Bell-202:**
- 1200 Hz = logisch 0 (Space)
- 2200 Hz = logisch 1 (Mark)
- 1200 Baud, phasenkontinuierlich
- Beide Töne liegen innerhalb der Walkie-Talkie-Bandbreite (300–3000 Hz)

## Starten

```bash
# Vollbetrieb (TX + RX)
python audio_bridge.py --owlp http://localhost:8088

# Nur senden (kein Mikrofon nötig)
python audio_bridge.py --owlp http://localhost:8088 --tx-only

# Testton (Soundkarte prüfen)
python audio_bridge.py --test-ton
```

## Voraussetzungen (kein pip!)

| Plattform | Wiedergabe     | Aufnahme                     |
|-----------|----------------|------------------------------|
| Linux     | `aplay`        | `arecord` (alsa-utils)       |
| macOS     | `afplay`       | `sox` (`brew install sox`)   |
| Windows   | PowerShell     | `ffmpeg` oder `sox`          |

## Automatischer Start mit dem Genesis-Stick

In `config/ilija.json` eintragen:

```json
{
  "audio_bruecke": true,
  "audio_kanal": "audio",
  "audio_geraet": null
}
```

- `audio_bruecke`: `true` aktiviert die Brücke beim Start
- `audio_kanal`: OWLP-Kanalname (Standard: `"audio"`)
- `audio_geraet`: ALSA-Gerät (`"hw:1,0"`) oder `null` für Standard-Soundkarte

## Frame-Format

```
[20× 0x55 Preamble] [3× 0x7E Flag] [2B Länge] [N B JSON-Payload] [2B CRC16] [0x7E]
```

Maximale Payload: 512 Byte (ca. 2–3 Sekunden Sendezeit)

## OWLP-Kanal im Browser

Nachrichten erscheinen im Chat-Widget im Kanal **"audio"** — analog zum
Kanal "meshtastic" bei der Meshtastic-Brücke.
