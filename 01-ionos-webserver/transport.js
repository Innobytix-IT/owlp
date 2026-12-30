// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
//
// OWLP — Transport-Abstraktionsschicht
//
// Kapselt alle Übertragungswege hinter einer einheitlichen Schnittstelle.
// HTTP (WebRTC-Signaling + Relay via signaling.php) ist der Standard-Transport
// und direkt in network.js eingebaut — er muss hier NICHT registriert werden.
//
// Weitere Transports (Meshtastic/LoRa, Audio-Modem, BLE ...) implementieren
// die Transport-Klasse und melden sich über transportBus.registriere() an.
// network.js bindet sich einmalig an den Bus und verarbeitet eingehende
// Nachrichten aus allen Transports identisch wie Relay-Nachrichten vom
// HTTP-Signaling-Server.
//
// ── Kompaktes Drahtformat für eingeschränkte Transports ────────────────────
//
// LoRa/Meshtastic: max. 228 Byte pro Paket (Meshtastic-Hardlimit).
// Davon gehen 18 Byte OWLP-SB-v1-Kopf ab → 210 Byte Text.
// Hier stand bis 08/2026 die Zahl 237; maßgeblich ist 228, wie in
// meshtastic_bridge.py (LORA_MAX_BYTES), im Widget und in Nachtrag E.
// Audio-Modem:    ~500 Byte bei 1200 Baud (2 Sek. Übertragungszeit)
//
// Alle Typen:
//   { cf, t, f, x, d [, s] }
//
//   cf Version DIESES Kompaktformats (Zahl, aktuell: 1)
//
//      Hiess bis 08/2026 'v' — und kollidierte damit mit dem 'v' aus §3 der
//      Spec, wo es die Protokoll-Hauptversion ist (dort: 2). Zwei
//      verschiedene Bedeutungen unter demselben Namen, eine Zeile
//      auseinander. §2.3 Regel 2 verbietet das jetzt ausdruecklich: Wer
//      eine eigene Formatversion braucht, nennt sie anders.
//
//      Uebergang nach §14.4: 'v' wird beim Empfang weiter akzeptiert,
//      gesendet wird nur noch 'cf'.
//
//   t  Typ: 'hello' | 'relay' | 'ack'
//   f  Absender-Peer-ID (32 Hex-Zeichen = 128 Bit)
//   x  Empfänger: Peer-ID oder '*' für Broadcast
//   d  Nutzlast (typabhängig, siehe unten)
//   s  Ed25519-Signatur (128 Hex-Zeichen) — optional bei Schmalband
//
// Typ 'hello'  — Peer meldet sich an, macht sich bekannt:
//   d: { pk: pubkeyHex, n: nickname, c: capabilities[] }
//   Beispiel (~170 Byte):
//   {"v":1,"t":"hello","f":"a3f9b2c1...","x":"*","d":{"pk":"ab12...","n":"Anna","c":[]}}
//
// Typ 'relay'  — Chat-Nachricht oder beliebige App-Nachricht:
//   d: { type, text, ts, id, [channel, sender_name] }
//   Beispiel (~180 Byte für kurze Nachricht):
//   {"v":1,"t":"relay","f":"a3f9...","x":"*","d":{"type":"chat_broadcast","text":"Hallo","ts":...,"id":"..."}}
//
// Typ 'ack'    — Empfangsbestätigung (zukünftig):
//   d: { id: msgId }

/**
 * Basisklasse für OWLP-Transports.
 *
 * Jeder konkrete Transport (Meshtastic, Audio-Modem, BLE ...) erbt diese
 * Klasse und überschreibt mindestens sende() und registriereEmpfaenger().
 */
export class Transport {
    /** Eindeutiger Name, z.B. 'meshtastic', 'audio-modem' */
    get name() { return 'abstract'; }

    /** Ist der Transport gerade einsatzbereit? */
    get verfuegbar() { return false; }

    /**
     * Maximale Nutzdaten-Größe in Byte.
     * Wird vom TransportBus genutzt um Nachrichten ggf. zu fragmentieren
     * (Fragmentierung noch nicht implementiert — Transports lehnen zu große
     * Nachrichten mit einem geworfenen Fehler ab).
     */
    get maxBytes() { return Infinity; }

    /**
     * Sendet eine OWLP-Nachricht im Kompaktformat.
     * @param {object} msg  Nachrichtenobjekt { v, t, f, x, d [, s] }
     * @returns {Promise<void>}
     * @throws {Error} wenn der Transport nicht verfügbar ist oder die Nachricht zu groß
     */
    async sende(msg) {
        throw new Error(`[OWLP Transport] ${this.name}: sende() nicht implementiert`);
    }

    /**
     * Registriert einen Empfänger für eingehende Nachrichten.
     * Wird einmalig vom TransportBus aufgerufen, direkt nach registriere().
     * @param {function(object): void} callback  (nachricht im Kompaktformat)
     */
    registriereEmpfaenger(callback) {}

    /** Startet den Transport (Verbindung aufbauen, Port öffnen, ...) */
    async starte() {}

    /** Stoppt den Transport sauber (Verbindung trennen, Ressourcen freigeben). */
    async stoppe() {}
}

/**
 * Verwaltet alle registrierten Transports und leitet Nachrichten weiter.
 *
 * network.js bindet sich genau einmal an den Bus (onNachricht) und erhält
 * dann Nachrichten aus ALLEN Transports über einen einzigen Callback.
 */
class TransportBus {
    constructor() {
        this._transports = new Map();   // name → Transport
        this._empfaenger = null;        // gesetzt von network.js via onNachricht()
    }

    /**
     * Meldet einen Transport an.
     *
     * Alle Nachrichten, die der Transport empfängt, werden an den in
     * onNachricht() registrierten Handler weitergeleitet.
     * Startet den Transport automatisch (starte() wird aufgerufen).
     *
     * @param {Transport} transport
     */
    async registriere(transport) {
        if (!(transport instanceof Transport)) {
            throw new TypeError('[OWLP Transport] Nur Transport-Instanzen erlaubt');
        }
        if (this._transports.has(transport.name)) {
            console.warn(`[OWLP Transport] '${transport.name}' bereits registriert — wird ersetzt`);
            await this.entferne(transport.name);
        }

        transport.registriereEmpfaenger(msg => {
            if (this._empfaenger) this._empfaenger(msg, transport.name);
        });

        try {
            await transport.starte();
        } catch (e) {
            console.error(`[OWLP Transport] '${transport.name}' konnte nicht gestartet werden:`, e);
            return;
        }

        this._transports.set(transport.name, transport);
        console.log(
            `[OWLP Transport] '${transport.name}' aktiv` +
            (transport.maxBytes < Infinity ? ` (max ${transport.maxBytes} Byte/Paket)` : '')
        );
    }

    /**
     * Meldet einen Transport ab und stoppt ihn sauber.
     */
    async entferne(name) {
        const t = this._transports.get(name);
        if (!t) return;
        try { await t.stoppe(); } catch (e) {}
        this._transports.delete(name);
        console.log(`[OWLP Transport] '${name}' entfernt`);
    }

    /**
     * Registriert den zentralen Nachrichtenempfänger.
     * Wird exklusiv von network.js aufgerufen.
     * @param {function(object, string): void} callback  (nachricht, transportName)
     */
    onNachricht(callback) {
        this._empfaenger = callback;
    }

    /**
     * Sendet eine Nachricht über ALLE verfügbaren Transports.
     *
     * HTTP hat seine eigene Logik (signal/signalTo in network.js) und wird
     * hier nicht angesprochen — nur alternative Wege.
     *
     * @param {object} msg   OWLP-Kompaktnachricht { v, t, f, x, d }
     * @returns {Promise<{name: string, ok: boolean, fehler?: Error}[]>}
     */
    async sendeAlle(msg) {
        const aktive = [...this._transports.values()].filter(t => t.verfuegbar);
        if (aktive.length === 0) return [];

        const ergebnisse = await Promise.allSettled(aktive.map(t => t.sende(msg)));
        return aktive.map((t, i) => ({
            name: t.name,
            ok:   ergebnisse[i].status === 'fulfilled',
            fehler: ergebnisse[i].reason,
        }));
    }

    /**
     * Sendet über einen bestimmten Transport.
     * @param {string} name  Transport-Name
     * @param {object} msg   OWLP-Kompaktnachricht
     */
    async sendeMit(name, msg) {
        const t = this._transports.get(name);
        if (!t)           throw new Error(`[OWLP Transport] '${name}' nicht bekannt`);
        if (!t.verfuegbar) throw new Error(`[OWLP Transport] '${name}' nicht verfügbar`);
        return t.sende(msg);
    }

    /** Alle aktuell verfügbaren Transports als Array. */
    get verfuegbar() {
        return [...this._transports.values()].filter(t => t.verfuegbar);
    }

    /** Liste aller registrierten Transport-Namen. */
    get namen() {
        return [...this._transports.keys()];
    }

    /** Anzahl registrierter Transports. */
    get anzahl() {
        return this._transports.size;
    }
}

// ── Singleton ──────────────────────────────────────────────────────────────
// Importiert von network.js (Anbindung an Empfangspipeline) und von
// zukünftigen Transport-Modulen (meshtastic-transport.js, audio-transport.js).
export const transportBus = new TransportBus();

// ── Hilfsfunktion: OWLP-Kompaktnachricht bauen ────────────────────────────

/**
 * Erstellt eine OWLP-Kompaktnachricht für alternative Transports.
 *
 * @param {string} typ        'hello' | 'relay'
 * @param {string} vonId      Absender-Peer-ID
 * @param {string} anId       Empfänger-Peer-ID oder '*'
 * @param {object} nutzlast   Typ-abhängige Daten
 * @returns {object}          Kompaktnachricht { v, t, f, x, d }
 */
export function bauNachricht(typ, vonId, anId, nutzlast) {
    return { cf: 1, t: typ, f: vonId, x: anId ?? '*', d: nutzlast };
}

/**
 * Formatversion einer empfangenen Kompaktnachricht.
 * Nimmt das alte Feld 'v' weiter an (§14.4: Alias beim Empfang).
 */
export function formatVersion(kompakt) {
    return kompakt?.cf ?? kompakt?.v ?? null;
}
