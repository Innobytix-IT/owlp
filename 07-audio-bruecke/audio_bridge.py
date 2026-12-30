#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
audio_bridge.py — OWLP v2 <-> Audio-FSK-Modem-Brücke

Verbindet zwei OWLP-Netze über Walkie-Talkie oder Soundkarte.
Kein pip nötig — nur Python-Stdlib + Systemtools für Audio I/O.

FSK Bell-202-Standard:
  1200 Hz = Space (logisch 0)
  2200 Hz = Mark  (logisch 1)
  1200 Baud, Phasen-kontinuierlich, HDLC-ähnliche Einrahmung

Framing:
  PREAMBLE  20 × 0x55 (Bit-Sync, 600 Hz Umschaltton)
  FLAG       3 × 0x7E (6 aufeinanderfolgende Marks = eindeutig erkennbar)
  LENGTH     2 Byte uint16 big-endian (Datenbytes)
  DATA       N Byte UTF-8-JSON (OWLP-Nachrichten-Payload)
  CRC16      2 Byte little-endian (CRC-16/IBM, AX.25-kompatibel)
  FLAG       1 × 0x7E

Audio-I/O per Subprocess (kein pip):
  Linux   — aplay / arecord  (alsa-utils, meist vorinstalliert)
  macOS   — afplay / sox oder ffmpeg
  Windows — PowerShell SoundPlayer / ffmpeg oder sox

OWLP-Anbindung via HTTP:
  POST /bruecke      — Audioempfang → ins OWLP-Netz einspeisen
  GET  /bruecke_raus — OWLP-Nachrichten → als Audio aussenden

Verwendung:
  python audio_bridge.py --owlp http://localhost:8088 --kanal audio
  python audio_bridge.py --owlp http://localhost:8088 --tx-only
  python audio_bridge.py --owlp http://localhost:8088 --rx-only --rx-dauer 5

Mit Soundkarte-Auswahl:
  python audio_bridge.py --owlp http://localhost:8088 --audio-geraet hw:1,0

Technische Details:
  Maximale Payload: ~480 Byte bei 4 Sek. Sendezeit (1200 Baud, 44100 Hz)
  Typische Chat-Nachricht (~200 Byte): 2 Sek. inkl. Preamble
"""

import argparse
import asyncio
import io
import json
import math
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

# ── Konstanten ────────────────────────────────────────────────────────────────

SAMPLE_RATE = 44100    # Hz — Standardauflösung, alsa/afplay ohne Resampling
BAUD_RATE   = 1200     # Symbole/Sek — Bell-202 Standard (APRS)
FREQ_SPACE  = 1200     # Hz — logisch 0
FREQ_MARK   = 2200     # Hz — logisch 1
AMPLITUDE   = 0.7      # Lautstärke 0..1 (lässt Headroom für Kompressoren)
MAX_PAYLOAD = 512      # Byte — Sicherheitsgrenze für die Payload

# Framing
SYNC_BYTE  = 0x55      # 01010101 — erzeugt 600 Hz Umschaltton als Bit-Sync
FLAG_BYTE  = 0x7E      # 01111110 — HDLC-Framegrenze (6 aufeinanderfolgende Marks)
N_PREAMBLE = 20        # × 0x55 vor dem ersten Flag
N_FLAGS    = 3         # × 0x7E als Frame-Start-Marker

AUDIO_KANAL_OWLP = "audio"   # OWLP-Kanalname für Audionachrichten


# ── Hilfen ────────────────────────────────────────────────────────────────────

def new_id() -> str:
    return os.urandom(4).hex()

def _plattform() -> str:
    s = platform.system()
    if s == "Windows": return "win"
    if s == "Darwin":  return "macos"
    return "linux"

def _audio_node_id() -> str:
    """Stabiler, gerätespezifischer virtueller Node-ID für Audiobrücke."""
    import hashlib
    raw = platform.node() + platform.machine()
    # SHA-256 statt SHA-1: sicherheitskritisch ist das hier nicht (die ID ist
    # nur ein stabiler Wiedererkennungswert, keine Integritaetsaussage), aber
    # SHA-256 kostet nichts und erspart die Frage bei der naechsten Durchsicht.
    h = hashlib.sha256(raw.encode()).hexdigest()[:8]
    return f"node-ab-{h}"


# ── CRC-16/IBM (AX.25/Bell-202-kompatibel) ───────────────────────────────────

def crc16(data: bytes) -> int:
    """CRC-16/IBM — kein pip, kein Import nötig."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


# ── Framing ───────────────────────────────────────────────────────────────────

def baue_frame(data: bytes) -> bytes:
    """Payload → Audio-Frame mit Preamble, Flags, Länge, CRC."""
    if len(data) > MAX_PAYLOAD:
        data = data[:MAX_PAYLOAD]
    length_field = struct.pack(">H", len(data))
    crc_field    = struct.pack("<H", crc16(data))
    return (
        bytes([SYNC_BYTE] * N_PREAMBLE) +
        bytes([FLAG_BYTE] * N_FLAGS) +
        length_field +
        data +
        crc_field +
        bytes([FLAG_BYTE])
    )


def lies_frame(rohdaten: bytes) -> bytes | None:
    """Extrahiert die erste gültige OWLP-Audio-Payload aus einem Byte-Strom.

    Sucht nach [FLAG_BYTE × N_FLAGS], liest Länge, Daten, prüft CRC.
    Gibt None zurück wenn kein gültiges Frame gefunden wird.
    """
    flag_seq = bytes([FLAG_BYTE] * N_FLAGS)
    pos = 0
    while True:
        idx = rohdaten.find(flag_seq, pos)
        if idx < 0:
            return None
        start = idx + N_FLAGS
        if start + 2 > len(rohdaten):
            return None
        length = struct.unpack(">H", rohdaten[start:start + 2])[0]
        if length == 0 or length > MAX_PAYLOAD:
            pos = idx + 1
            continue
        end_data = start + 2 + length
        end_crc  = end_data + 2
        if end_crc > len(rohdaten):
            pos = idx + 1
            continue
        data     = rohdaten[start + 2:end_data]
        crc_recv = struct.unpack("<H", rohdaten[end_data:end_crc])[0]
        if crc16(data) != crc_recv:
            pos = idx + 1
            continue
        return data
    return None


# ── FSK-Modulator (reine Python-Stdlib) ──────────────────────────────────────

def _bytes_zu_bits(data: bytes) -> list:
    """Bytes → Bits, LSB zuerst (8N1)."""
    bits = []
    for byte in data:
        for i in range(8):
            bits.append((byte >> i) & 1)
    return bits

def moduliere_fsk(frame_bytes: bytes) -> list:
    """Frame-Bytes → Liste von int16-Audio-Samples (phasenkontinuierlich).

    Phasenkontinuität verhindert Knacken an Bit-Grenzen und ist für
    Walkie-Talkies mit begrenzter Bandbreite besonders wichtig.
    """
    bits = _bytes_zu_bits(frame_bytes)
    samples = []
    phase = 0.0
    for bit_idx, bit in enumerate(bits):
        freq       = FREQ_MARK if bit else FREQ_SPACE
        phase_step = 2.0 * math.pi * freq / SAMPLE_RATE
        n = round((bit_idx + 1) * SAMPLE_RATE / BAUD_RATE) - len(samples)
        for _ in range(n):
            samples.append(int(AMPLITUDE * 32767 * math.sin(phase)))
            phase += phase_step
    return samples


# ── FSK-Demodulator (Goertzel-Algorithmus, reine Python-Stdlib) ──────────────

def _goertzel(samples: list, freq: float) -> float:
    """Signalenergie bei genau freq Hz (exakt, nicht auf DFT-Bin gerundet).

    Goertzel ist ein IIR-Filter, der präzise auf eine einzelne Frequenz
    abgestimmt werden kann — effizienter als FFT für unseren Zweck.
    """
    omega = 2.0 * math.pi * freq / SAMPLE_RATE
    coeff = 2.0 * math.cos(omega)
    s1 = s2 = 0.0
    for x in samples:
        s0 = x / 32768.0 + coeff * s1 - s2
        s2, s1 = s1, s0
    return s1 * s1 + s2 * s2 - coeff * s1 * s2

# Flag-Byte als Bitfolge, LSB zuerst — so wie _bytes_zu_bits() sendet.
# 0x7E = 0b01111110  →  LSB-first: 0,1,1,1,1,1,1,0
FLAG_BITS = [(FLAG_BYTE >> i) & 1 for i in range(8)]


def _finde_flagfolge(bits: list, ab: int = 0) -> int:
    """Index des ersten Bits NACH der Flagfolge — oder -1.

    Sucht auf BIT-Ebene, nicht auf Byte-Ebene. Genau dafuer gibt es die
    Praeambel: Eine Aufnahme beginnt an beliebiger Stelle, nicht an einer
    Bytegrenze.
    """
    muster = FLAG_BITS * N_FLAGS
    n = len(muster)
    grenze = len(bits) - n
    i = ab
    while i <= grenze:
        if bits[i:i + n] == muster:
            return i + n
        i += 1
    return -1


def _bits_zu_bytes(bits: list, ab: int, anzahl: int) -> bytes | None:
    """anzahl Bytes ab Bitposition 'ab' zusammensetzen (LSB zuerst)."""
    if ab + anzahl * 8 > len(bits):
        return None
    out = bytearray()
    for i in range(anzahl):
        byte = 0
        basis = ab + i * 8
        for j in range(8):
            byte |= bits[basis + j] << j
        out.append(byte)
    return bytes(out)


def demoduliere_fsk(raw_samples: list) -> bytes | None:
    """Raw-int16-Samples → dekodierte Frame-Payload (oder None).

    Ablauf:
      1. Goertzel pro Bit-Fenster: Space (1200 Hz) vs. Mark (2200 Hz)
      2. Flagfolge auf BIT-Ebene suchen → Byteraster festlegen
      3. Laenge, Daten und CRC ab dieser Position lesen

    Warum Schritt 2 auf Bit-Ebene laufen muss
    -----------------------------------------
    Bis 08/2026 wurden die Bits ab Position 0 stur zu Bytes gruppiert und
    danach im Bytestrom nach dem Flag gesucht. Das geht nur auf, wenn die
    Aufnahme exakt am Frameanfang beginnt — also im Schleifentest, wo man
    dieselben Samples zurueckgibt, die man erzeugt hat.

    Ueber die Luft beginnt die Aufnahme irgendwann. Liegt der Frameanfang
    nicht auf einem Vielfachen von 8 Bit, ist jedes Byte verschoben und
    0x7E taucht nie auf. Gemessen: **1 von 8 Bitversaetzen** war
    dekodierbar, die anderen sieben nicht. Die Bruecke haette am echten
    Mikrofon so gut wie nie etwas empfangen.

    Genau dafuer sind Praeambel und Flag da — sie muessen aber auch
    ausgewertet werden.
    """
    if not raw_samples:
        return None
    n_bits = int(len(raw_samples) * BAUD_RATE / SAMPLE_RATE)
    bits = []
    for bit_idx in range(n_bits):
        start  = round(bit_idx       * SAMPLE_RATE / BAUD_RATE)
        end    = round((bit_idx + 1) * SAMPLE_RATE / BAUD_RATE)
        window = raw_samples[start:end]
        if not window:
            break
        p_space = _goertzel(window, FREQ_SPACE)
        p_mark  = _goertzel(window, FREQ_MARK)
        bits.append(1 if p_mark > p_space else 0)

    # Ab jeder gefundenen Flagfolge einen Frame zu lesen versuchen. Schlaegt
    # die Pruefsumme fehl, war es ein Zufallstreffer — weitersuchen.
    ab = 0
    while True:
        nach_flag = _finde_flagfolge(bits, ab)
        if nach_flag < 0:
            return None
        ab = nach_flag - len(FLAG_BITS) * N_FLAGS + 1   # naechster Versuch

        kopf = _bits_zu_bytes(bits, nach_flag, 2)
        if kopf is None:
            return None
        length = struct.unpack(">H", kopf)[0]
        if length == 0 or length > MAX_PAYLOAD:
            continue

        rest = _bits_zu_bytes(bits, nach_flag + 16, length + 2)
        if rest is None:
            continue
        data, crc_feld = rest[:length], rest[length:]
        if crc16(data) == struct.unpack("<H", crc_feld)[0]:
            return data


# ── WAV-I/O (reine Python-Stdlib) ─────────────────────────────────────────────

def samples_zu_wav(samples: list) -> bytes:
    """int16-Samples → WAV-Bytes (ohne Datei, im Speicher)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()

def wav_zu_samples(wav_bytes: bytes) -> list:
    """WAV-Bytes → int16-Samples (Mono, wird ggf. auf SAMPLE_RATE resampelt)."""
    buf = io.BytesIO(wav_bytes)
    with wave.open(buf, "rb") as wf:
        n_channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        framerate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sample_width == 2:
        fmt = f"<{len(raw)//2}h"
        samples = list(struct.unpack(fmt, raw))
    elif sample_width == 1:
        samples = [b - 128 for b in raw]
        samples = [s * 256 for s in samples]
    else:
        return []
    # Stereo → Mono (Mittelung)
    if n_channels == 2:
        samples = [(samples[i] + samples[i+1]) // 2 for i in range(0, len(samples)-1, 2)]
    # Einfaches Resampling wenn nötig (lineare Interpolation)
    if framerate != SAMPLE_RATE:
        ratio = SAMPLE_RATE / framerate
        new_len = int(len(samples) * ratio)
        resampled = []
        for i in range(new_len):
            src = i / ratio
            lo = int(src)
            hi = min(lo + 1, len(samples) - 1)
            t = src - lo
            resampled.append(int(samples[lo] * (1 - t) + samples[hi] * t))
        samples = resampled
    return samples


# ── PTT-Steuerung ─────────────────────────────────────────────────────────────

class PttKontrolle:
    """Basisklasse für PTT (Push-to-Talk) Steuerung."""
    def an(self):  pass
    def aus(self): pass
    def schliessen(self): pass

class KeinePtt(PttKontrolle):
    """Kein PTT — VOX am Gerät oder manuell."""

class GpioPtt(PttKontrolle):
    """PTT über Raspberry Pi GPIO-Pin (BCM-Nummerierung).

    Versucht erst RPi.GPIO (auf Raspberry Pi OS vorinstalliert),
    fällt dann auf /sys/class/gpio (sysfs, kein pip nötig) zurück.

    Typische Verdrahtung:
      GPIO-Pin → Transistor-Basis → PTT-Leitung des Funkgeräts
    """
    def __init__(self, pin: int):
        self._pin  = pin
        self._gpio = None
        try:
            import RPi.GPIO as GPIO
            GPIO.setmode(GPIO.BCM)
            GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
            self._gpio = GPIO
            print(f"[PTT GPIO] Pin BCM {pin} über RPi.GPIO")
        except (ImportError, RuntimeError):
            # Sysfs-Fallback — funktioniert auf jedem Linux ohne pip
            try:
                with open("/sys/class/gpio/export", "w") as f:
                    f.write(str(pin))
            except OSError:
                pass  # bereits exportiert
            try:
                with open(f"/sys/class/gpio/gpio{pin}/direction", "w") as f:
                    f.write("out")
            except OSError as e:
                print(f"[PTT GPIO] Sysfs-Fehler: {e}")
            print(f"[PTT GPIO] Pin BCM {pin} über sysfs")

    def _sysfs(self, wert: str):
        try:
            with open(f"/sys/class/gpio/gpio{self._pin}/value", "w") as f:
                f.write(wert)
        except OSError as e:
            print(f"[PTT GPIO] Fehler: {e}")

    def an(self):
        if self._gpio: self._gpio.output(self._pin, self._gpio.HIGH)
        else:          self._sysfs("1")

    def aus(self):
        if self._gpio: self._gpio.output(self._pin, self._gpio.LOW)
        else:          self._sysfs("0")

    def schliessen(self):
        if self._gpio:
            try: self._gpio.cleanup(self._pin)
            except Exception: pass


class SerialPtt(PttKontrolle):
    """PTT über RTS-Leitung eines seriellen Ports — kein pip nötig.

    Funktioniert mit allen gängigen Hamradio-Interfaces (Signalink,
    DigiRig, selbstgebaute VOX-Bypass-Kabel, ...).

    Linux/macOS: termios + fcntl ioctl (Stdlib)
    Windows:     ctypes → kernel32.EscapeCommFunction (Stdlib)

    Typische Ports:
      Linux:   /dev/ttyUSB0, /dev/ttyS0
      macOS:   /dev/cu.usbserial-XXXX
      Windows: COM3, COM4, ...
    """

    # Linux-Konstanten (termios.h)
    _TIOCMBIS_LX = 0x5416
    _TIOCMBIC_LX = 0x5417
    # macOS-Konstanten (sys/ttycom.h)
    _TIOCMBIS_MAC = 0x8004746C
    _TIOCMBIC_MAC = 0x8004746B
    _TIOCM_RTS    = 0x0004

    def __init__(self, port: str):
        self._port  = port
        self._plat  = _plattform()
        self._fd     = None
        self._handle = None
        self._oeffne()

    def _oeffne(self):
        if self._plat in ("linux", "macos"):
            self._fd = os.open(self._port,
                               os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            print(f"[PTT Serial] RTS auf {self._port} (termios)")
        else:
            import ctypes
            GENERIC_READ  = 0x80000000
            GENERIC_WRITE = 0x40000000
            OPEN_EXISTING = 3
            # COM-Ports > COM9 brauchen das "\\.\" Präfix
            win_port = self._port if self._port.startswith("\\") \
                       else f"\\\\.\\{self._port}"
            self._handle = ctypes.windll.kernel32.CreateFileW(
                win_port, GENERIC_READ | GENERIC_WRITE,
                0, None, OPEN_EXISTING, 0, None)
            print(f"[PTT Serial] RTS auf {self._port} (Win32)")

    def _ioctl(self, setzen: bool):
        import fcntl
        if self._plat == "linux":
            cmd = self._TIOCMBIS_LX if setzen else self._TIOCMBIC_LX
        else:
            cmd = self._TIOCMBIS_MAC if setzen else self._TIOCMBIC_MAC
        fcntl.ioctl(self._fd, cmd, struct.pack("I", self._TIOCM_RTS))

    def an(self):
        if self._fd is not None:
            self._ioctl(True)
        elif self._handle is not None:
            import ctypes
            ctypes.windll.kernel32.EscapeCommFunction(self._handle, 3)  # SETRTS

    def aus(self):
        if self._fd is not None:
            self._ioctl(False)
        elif self._handle is not None:
            import ctypes
            ctypes.windll.kernel32.EscapeCommFunction(self._handle, 4)  # CLRRTS

    def schliessen(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        if self._handle is not None:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None


def baue_ptt(gpio_pin: int | None, serial_port: str | None) -> PttKontrolle:
    """Erzeugt die passende PTT-Instanz aus den CLI-Argumenten."""
    if gpio_pin is not None:
        return GpioPtt(gpio_pin)
    if serial_port:
        try:
            return SerialPtt(serial_port)
        except Exception as e:
            print(f"[PTT] Serial-Port {serial_port} nicht öffenbar: {e}")
            print("[PTT] Fahre ohne PTT fort (VOX oder manuell).")
    return KeinePtt()


# ── Audio-Wiedergabe per Subprocess ───────────────────────────────────────────

def spiele_wav(wav_bytes: bytes, geraet: str | None = None,
               ptt: PttKontrolle | None = None,
               ptt_delay: float = 0.3, ptt_tail: float = 0.2) -> bool:
    """WAV-Bytes per Subprocess abspielen. Gibt True zurück bei Erfolg.

    ptt_delay: Sekunden nach PTT-AN bevor Audio startet (Gerät hochfahren)
    ptt_tail:  Sekunden nach Audio-Ende bevor PTT-AUS (letztes Bit durchlassen)

    Plattform-Kommandos (kein pip nötig):
      Linux   — aplay  (alsa-utils)
      macOS   — afplay (macOS-Standardtool)
      Windows — PowerShell SoundPlayer
    """
    plat = _plattform()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        tmp = f.name
        f.write(wav_bytes)
    try:
        if ptt:
            ptt.an()
            time.sleep(ptt_delay)
        if plat == "linux":
            cmd = ["aplay"]
            if geraet:
                cmd += ["-D", geraet]
            cmd.append(tmp)
            subprocess.run(cmd, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif plat == "macos":
            subprocess.run(["afplay", tmp], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:  # Windows
            # PowerShell SoundPlayer — synchron, kein Install nötig
            ps_cmd = (
                f"$p=[System.Media.SoundPlayer]::new('{tmp}'); "
                "$p.PlaySync(); $p.Dispose()"
            )
            subprocess.run(
                ["powershell", "-NonInteractive", "-Command", ps_cmd],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        return True
    except Exception as e:
        print(f"[Audio TX] Wiedergabe fehlgeschlagen: {e}")
        return False
    finally:
        if ptt:
            time.sleep(ptt_tail)
            ptt.aus()
        try:
            os.unlink(tmp)
        except OSError:
            pass


# ── Audio-Aufnahme per Subprocess ─────────────────────────────────────────────

def finde_rekorder() -> str | None:
    """Sucht verfügbare Aufnahme-Tools — kein pip nötig."""
    plat = _plattform()
    if plat == "linux":
        if shutil.which("arecord"):
            return "arecord"
    elif plat == "macos":
        if shutil.which("sox"):
            return "sox"
        if shutil.which("ffmpeg"):
            return "ffmpeg"
    else:  # Windows
        if shutil.which("ffmpeg"):
            return "ffmpeg"
        if shutil.which("sox"):
            return "sox"
    return None

def nimm_auf(dauer_sek: float, geraet: str | None = None,
             rekorder: str | None = None) -> bytes | None:
    """Mikrofon-Audio aufnehmen. Gibt WAV-Bytes zurück oder None bei Fehler.

    Plattform-Kommandos (kein pip nötig):
      Linux   — arecord (alsa-utils)
      macOS   — sox  (brew install sox, meistens vorhanden)
      Windows — ffmpeg (falls installiert)
    """
    if rekorder is None:
        rekorder = finde_rekorder()
    if rekorder is None:
        print("[Audio RX] Kein Aufnahme-Tool gefunden (arecord/sox/ffmpeg).")
        return None

    plat = _plattform()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        tmp = f.name

    try:
        if rekorder == "arecord":
            cmd = ["arecord",
                   "-r", str(SAMPLE_RATE),
                   "-f", "S16_LE",
                   "-c", "1",
                   "-d", str(int(math.ceil(dauer_sek)))]
            if geraet:
                cmd += ["-D", geraet]
            cmd.append(tmp)
        elif rekorder == "sox":
            # sox -d (default device) → WAV-Datei
            cmd = ["sox", "-d",
                   "-r", str(SAMPLE_RATE),
                   "-c", "1",
                   "-b", "16",
                   "-e", "signed-integer",
                   tmp,
                   "trim", "0", str(dauer_sek)]
        elif rekorder == "ffmpeg":
            if plat == "linux":
                src = ["-f", "alsa", "-i", geraet or "default"]
            elif plat == "macos":
                src = ["-f", "avfoundation", "-i", ":0"]
            else:  # Windows
                src = ["-f", "dshow", "-i", "audio=Mikrofon"]
            cmd = (["ffmpeg", "-y"]
                   + src
                   + ["-ar", str(SAMPLE_RATE), "-ac", "1", "-t", str(dauer_sek), tmp])
        else:
            return None

        subprocess.run(cmd, check=True, timeout=int(dauer_sek) + 5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(tmp, "rb") as f:
            return f.read()
    except subprocess.TimeoutExpired:
        print("[Audio RX] Aufnahme-Timeout.")
        return None
    except Exception as e:
        print(f"[Audio RX] Aufnahme fehlgeschlagen ({rekorder}): {e}")
        return None
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# ── OWLP-HTTP-Uplink ──────────────────────────────────────────────────────────

def _audio_truncate(text: str) -> str:
    """Text auf MAX_PAYLOAD kürzen (lässt Platz für JSON-Overhead)."""
    encoded = text.encode("utf-8")
    if len(encoded) <= MAX_PAYLOAD - 100:
        return text
    return encoded[:MAX_PAYLOAD - 103].decode("utf-8", errors="ignore") + "…"


class OwlpHttpUplink:
    """HTTP-Verbindung zum lokalen Signaling-Server.

    Eingehend (Audio → Browser): POST /bruecke
    Ausgehend (Browser → Audio): GET  /bruecke_raus

    Dieselbe Schnittstelle wie in meshtastic_bridge.py — der Signaling-
    Server unterscheidet die Herkunft nicht.
    """

    def __init__(self, base_url: str, node_id: str, kanal: str = AUDIO_KANAL_OWLP):
        self.base_url = base_url.rstrip("/")
        self.node_id  = node_id
        self.kanal    = kanal

    def _post(self, path: str, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        req  = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        except Exception as e:
            print(f"[HTTP-Uplink] POST {path} fehlgeschlagen: {e}")
            return {}

    def _get(self, path: str) -> dict:
        req = urllib.request.Request(self.base_url + path, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        except Exception as e:
            print(f"[HTTP-Uplink] GET {path} fehlgeschlagen: {e}")
            return {}

    def send_chat(self, sender_name: str, text: str) -> None:
        """Empfangene Audionachricht ins OWLP-Netz einspeisen."""
        result = self._post("/bruecke", {
            "msg": {
                "from":        self.node_id,
                "sender_name": sender_name,
                "text":        _audio_truncate(text),
                "channel":     self.kanal,
                "msg_id":      new_id(),
                "timestamp":   int(time.time() * 1000),
                # "schmalband" ist hier nur noch ein Hinweis an ältere Server.
                # Der Empfänger glaubt es NICHT — er nimmt das Kennzeichen aus
                # dem Umschlag, den der Server baut (K1, 08/2026). Stünde die
                # Entscheidung im Text, könnte sie jeder mitschicken.
                "schmalband":  True,
                # Herkunftsvermerk nach §3.1: reine Anzeige, keine Prüfaussage.
                # Er erklärt, warum keine Signatur da ist — Sprechfunk hat für
                # 64 Byte Signatur keinen Platz. Ohne ihn zeigt dieselbe
                # Nachricht je nach Weg "[Funk]" oder "ungeprüft".
                "link":        "narrowband",
                "psk_ok":      False,
            }
        })
        verteilt = result.get("verteilt", 0)
        if verteilt:
            print(f"[HTTP-Uplink] Audionachricht an {verteilt} Peer(s) verteilt")

    async def poll_bruecke_raus(self) -> list:
        """Holt Browser→Audio-Nachrichten vom Server."""
        loop = asyncio.get_event_loop()
        data = await loop.run_in_executor(
            None, lambda: self._get("/bruecke_raus"))
        return [
            msg for msg in data.get("nachrichten", [])
            if str(msg.get("text", "")).strip()
        ]


# ── TX-Schleife ───────────────────────────────────────────────────────────────

async def audio_sender(uplink: OwlpHttpUplink, tx_intervall: float,
                       geraet: str | None,
                       ptt: PttKontrolle | None = None,
                       ptt_delay: float = 0.3, ptt_tail: float = 0.2):
    """Pollt /bruecke_raus und sendet neue Nachrichten als FSK-Audio."""
    ptt_info = ""
    if isinstance(ptt, GpioPtt):   ptt_info = f" | PTT GPIO {ptt._pin}"
    if isinstance(ptt, SerialPtt): ptt_info = f" | PTT RTS {ptt._port}"
    print(f"[Audio TX] Sender bereit{ptt_info}.")
    while True:
        try:
            nachrichten = await uplink.poll_bruecke_raus()
            for msg in nachrichten:
                text   = str(msg.get("text", "")).strip()
                sender = str(msg.get("from", uplink.node_id))
                if not text:
                    continue
                label = sender[:8] if len(sender) > 8 else sender
                payload_obj = {
                    # 'cf' = Version des Kompaktformats. Hiess bis 08/2026
                    # 'v' und kollidierte damit mit der Protokoll-
                    # Hauptversion aus §3 der Spec (siehe §2.3 Regel 2).
                    # Empfaenger nehmen 'v' weiter an, gesendet wird 'cf'.
                    "cf": 1, "t": "relay",
                    "f": sender, "x": "*",
                    "d": {
                        "type": "chat_broadcast",
                        "channel": uplink.kanal,
                        "sender_name": label,
                        "text": _audio_truncate(text),
                        "ts": int(time.time() * 1000),
                        "id": new_id(),
                    },
                }
                payload_bytes = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
                frame   = baue_frame(payload_bytes)
                samples = moduliere_fsk(frame)
                wav     = samples_zu_wav(samples)
                sek     = len(samples) / SAMPLE_RATE
                print(f"[Audio TX] Sende: '{text[:60]}' ({len(payload_bytes)} Byte, {sek:.1f}s)")
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    lambda w=wav: spiele_wav(w, geraet, ptt, ptt_delay, ptt_tail))
        except Exception as e:
            print(f"[Audio TX] Fehler: {e}")
        await asyncio.sleep(tx_intervall)


# ── RX-Schleife ───────────────────────────────────────────────────────────────

async def audio_empfaenger(uplink: OwlpHttpUplink, rx_dauer: float,
                           geraet: str | None, rekorder: str | None):
    """Nimmt wiederholt Audio auf und versucht FSK-Frames zu dekodieren."""
    if finde_rekorder() is None and rekorder is None:
        print("[Audio RX] Kein Aufnahme-Tool. RX-Modus deaktiviert.")
        print("[Audio RX] Installiere arecord (Linux), sox (macOS) oder ffmpeg für Empfang.")
        return

    print(f"[Audio RX] Empfänger aktiv (Aufnahmedauer {rx_dauer}s).")
    while True:
        try:
            loop = asyncio.get_event_loop()
            wav_bytes = await loop.run_in_executor(
                None, lambda: nimm_auf(rx_dauer, geraet, rekorder))
            if not wav_bytes:
                await asyncio.sleep(0.5)
                continue

            samples = wav_zu_samples(wav_bytes)
            if not samples:
                await asyncio.sleep(0.5)
                continue

            payload = demoduliere_fsk(samples)
            if payload is None:
                # Kein gültiges Frame gefunden — normales Rauschen, kein Log-Spam
                await asyncio.sleep(0.1)
                continue

            try:
                obj = json.loads(payload.decode("utf-8"))
            except Exception:
                print("[Audio RX] Frame empfangen, aber kein gültiges JSON.")
                await asyncio.sleep(0.1)
                continue

            # Transport-Layer-Format (v=1, t=relay) auswerten
            body = obj.get("d") or {}
            text        = body.get("text") or obj.get("text", "")
            sender_name = (body.get("sender_name")
                           or obj.get("sender_name")
                           or obj.get("f", uplink.node_id)[:8])
            if text:
                print(f"[Audio RX] Empfangen von '{sender_name}': {text[:80]}")
                uplink.send_chat(sender_name, text)
        except Exception as e:
            print(f"[Audio RX] Fehler: {e}")
            await asyncio.sleep(1)


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description="OWLP Audio-FSK-Brücke — verbindet OWLP-Netze über Walkie-Talkie",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Beispiele:
  Vollbetrieb ohne PTT (VOX am Gerät):
    python audio_bridge.py --owlp http://localhost:8088

  PTT über GPIO-Pin 17 (Raspberry Pi, BCM):
    python audio_bridge.py --owlp http://localhost:8088 --ptt-gpio 17

  PTT über seriellen Port RTS (CB-Funk, Amateurfunk-Interface):
    python audio_bridge.py --owlp http://localhost:8088 --ptt-serial /dev/ttyUSB0
    python audio_bridge.py --owlp http://localhost:8088 --ptt-serial COM3

  Längerer PTT-Vorlauf (träges Gerät, z.B. CB-Funkgerät):
    python audio_bridge.py --owlp http://localhost:8088 --ptt-serial /dev/ttyUSB0 --ptt-delay 0.5

  Nur senden / nur empfangen:
    python audio_bridge.py --owlp http://localhost:8088 --tx-only
    python audio_bridge.py --owlp http://localhost:8088 --rx-only

  Bestimmte Soundkarte (Linux ALSA):
    python audio_bridge.py --owlp http://localhost:8088 --audio-geraet hw:1,0
        """,
    )
    ap.add_argument("--owlp", default="http://localhost:8088",
                    help="URL des OWLP-Signaling-Servers (default: http://localhost:8088)")
    ap.add_argument("--kanal", default=AUDIO_KANAL_OWLP,
                    help=f"OWLP-Kanalname (default: {AUDIO_KANAL_OWLP})")
    ap.add_argument("--tx-intervall", type=float, default=3.0,
                    help="Sekunden zwischen /bruecke_raus-Abfragen (default: 3)")
    ap.add_argument("--rx-dauer", type=float, default=4.0,
                    help="Aufnahmedauer pro Empfangsversuch in Sekunden (default: 4)")
    ap.add_argument("--audio-geraet", default=None,
                    help="Soundkarte/Gerät (z.B. 'hw:1,0' für ALSA, leer = Standard)")
    ap.add_argument("--rekorder", default=None,
                    choices=["arecord", "sox", "ffmpeg"],
                    help="Aufnahme-Tool (auto-erkannt wenn nicht angegeben)")
    ap.add_argument("--ptt-gpio", type=int, default=None, metavar="PIN",
                    help="GPIO-Pin (BCM) für PTT — Raspberry Pi (z.B. 17). "
                         "Nutzt RPi.GPIO oder /sys/class/gpio, kein pip nötig.")
    ap.add_argument("--ptt-serial", default=None, metavar="PORT",
                    help="Serieller Port für PTT via RTS-Leitung "
                         "(z.B. /dev/ttyUSB0, COM3). Kein pip nötig.")
    ap.add_argument("--ptt-delay", type=float, default=0.3, metavar="SEK",
                    help="Sekunden nach PTT-AN vor Audiostart — "
                         "Zeit bis Sender hochgefahren ist (default: 0.3)")
    ap.add_argument("--ptt-tail", type=float, default=0.2, metavar="SEK",
                    help="Sekunden nach Audioende vor PTT-AUS — "
                         "lässt letztes Bit vollständig durch (default: 0.2)")
    ap.add_argument("--tx-only", action="store_true",
                    help="Nur senden, nicht empfangen")
    ap.add_argument("--rx-only", action="store_true",
                    help="Nur empfangen, nicht senden")
    ap.add_argument("--node-id", default=None,
                    help="Virtuelle OWLP-Node-ID (auto-generiert wenn nicht angegeben)")
    ap.add_argument("--test-ton", action="store_true",
                    help="Kurzen Testton abspielen (mit PTT falls konfiguriert) und beenden")
    args = ap.parse_args()

    node_id = args.node_id or _audio_node_id()
    ptt     = baue_ptt(args.ptt_gpio, args.ptt_serial)

    if args.test_ton:
        print("[Audio Brücke] Testton (1 Sek. 1200 Hz)...")
        s = [int(0.5 * 32767 * math.sin(2 * math.pi * 1200 * i / SAMPLE_RATE))
             for i in range(SAMPLE_RATE)]
        wav = samples_zu_wav(s)
        ok = spiele_wav(wav, ptt=ptt, ptt_delay=args.ptt_delay, ptt_tail=args.ptt_tail)
        print("[Audio Brücke] OK" if ok else "[Audio Brücke] FEHLER — Soundkarte prüfen")
        ptt.schliessen()
        return

    uplink = OwlpHttpUplink(args.owlp, node_id, args.kanal)

    print(f"[Audio Brücke] Node-ID  : {node_id}")
    print(f"[Audio Brücke] OWLP-URL : {args.owlp}")
    print(f"[Audio Brücke] Kanal    : {args.kanal}")
    print(f"[Audio Brücke] Baud     : {BAUD_RATE}, Töne: {FREQ_SPACE}/{FREQ_MARK} Hz")
    if args.audio_geraet:
        print(f"[Audio Brücke] Gerät    : {args.audio_geraet}")
    if isinstance(ptt, GpioPtt):
        print(f"[Audio Brücke] PTT      : GPIO {ptt._pin} (BCM), "
              f"Vorlauf {args.ptt_delay}s, Nachlauf {args.ptt_tail}s")
    elif isinstance(ptt, SerialPtt):
        print(f"[Audio Brücke] PTT      : RTS auf {ptt._port}, "
              f"Vorlauf {args.ptt_delay}s, Nachlauf {args.ptt_tail}s")
    else:
        print("[Audio Brücke] PTT      : keins (VOX oder manuell)")

    rec = args.rekorder or finde_rekorder()
    if rec:
        print(f"[Audio Brücke] Rekorder : {rec}")
    else:
        print("[Audio Brücke] Rekorder : keiner gefunden (nur TX möglich)")

    async def run():
        aufgaben = []
        if not args.rx_only:
            aufgaben.append(audio_sender(
                uplink, args.tx_intervall, args.audio_geraet,
                ptt, args.ptt_delay, args.ptt_tail))
        if not args.tx_only:
            aufgaben.append(audio_empfaenger(uplink, args.rx_dauer,
                                             args.audio_geraet, rec))
        if not aufgaben:
            print("[Audio Brücke] Weder TX noch RX aktiv — bitte --tx-only oder --rx-only weglassen")
            return
        await asyncio.gather(*aufgaben)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\n[Audio Brücke] Beendet.")
    finally:
        ptt.schliessen()


if __name__ == "__main__":
    main()
