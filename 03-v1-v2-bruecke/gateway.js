// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * OWLP Gateway (§9) — v1 (Browser/WebRTC) <-> v2 (native/TCP)
 *
 * Der v2-Teil (dieses Modul) ist echter Code und gegen owlp2d.py
 * getestet: length-prefixed JSON-Framing exakt nach §2.1.
 *
 * Der v1-Teil ist bewusst als austauschbares Interface gehalten
 * (V1Transport). Die echte Implementierung braucht eine headless
 * WebRTC-Bibliothek für Node.js (empfohlen: 'node-datachannel', da
 * aktiv gepflegt) und muss gegen den echten signaling.php-Server
 * verbunden und dort erst noch getestet werden — das kann ich in
 * dieser Sandbox nicht: kein Browser, keine echte ICE/STUN-Gegenstelle.
 * Diese Datei liefert daher einen Stub, der exakt die Schnittstelle
 * erfüllt, die die echte WebRTC-Anbindung später bedienen muss, und
 * die bereits vollständig gegen den echten v2-Knoten durchspielbar ist.
 */

const net = require('net');
const { PeerIdMap, v1ToV2, v2ToV1, newMsgId } = require('./translate.js');

const MAX_FRAME = 1024 * 1024;

// Muss deutlich unter owlp2d.py's FRAME_TIMEOUT (30 s) liegen.
const V2_PING_INTERVAL   = 10000;
const V2_RECONNECT_DELAY = 5000;

class V2Link {
    constructor(host, port, nodeId) {
        this.host = host; this.port = port; this.nodeId = nodeId;
        this.socket = null;
        this.buffer = Buffer.alloc(0);
        this.onEnvelope = null;
        this.keepAliveTimer = null;
        this.reconnectTimer = null;
        this.gewollt = true;          // false erst nach close()
    }

    connect() {
        return new Promise((resolve, reject) => {
            this.socket = net.createConnection(this.port, this.host, () => {
                this.send({
                    v: 2, type: 'hello', msg_id: newMsgId(),
                    src: this.nodeId, dst: '*', ttl: 1,
                    body: { node_id: this.nodeId, capabilities: [], models: [], encodings: ['json'], tps: 0 }
                });
                this._lebenszeichenStarten();
                resolve();
            });
            this.socket.on('data', (chunk) => this._onData(chunk));
            this.socket.on('error', reject);
            this.socket.on('close', () => this._verbindungWeg());
        });
    }

    // owlp2d.py wendet FRAME_TIMEOUT (30 s, §10.1(1)) auch auf das Warten
    // auf den naechsten Header an. Eine untaetige Verbindung wird deshalb
    // nach 30 Sekunden als "protocol violation" geschlossen — mit LEERER
    // Meldung, weil str(asyncio.TimeoutError) leer ist.
    //
    // Ohne Lebenszeichen stirbt die v2-Seite also in jedem ruhigen Netz
    // im Halbminutentakt, waehrend die v1-Seite weiterlaeuft und der Knoten
    // von aussen gesund aussieht. Das Protokoll kennt 'ping' — genau dafuer.
    _lebenszeichenStarten() {
        this._lebenszeichenStoppen();
        this.keepAliveTimer = setInterval(() => {
            try {
                this.send({
                    v: 2, type: 'ping', msg_id: newMsgId(),
                    src: this.nodeId, dst: '*', ttl: 1, body: {},
                });
            } catch (e) { /* close-Handler uebernimmt */ }
        }, V2_PING_INTERVAL);
        if (this.keepAliveTimer.unref) this.keepAliveTimer.unref();
    }

    _lebenszeichenStoppen() {
        if (this.keepAliveTimer) { clearInterval(this.keepAliveTimer); this.keepAliveTimer = null; }
    }

    // Bisher blieb nach einem Abriss beides stehen: Prozess laeuft, v2-Seite
    // tot, niemand erfaehrt es. Das ist dieselbe Klasse wie Bug 19 in
    // CLAUDE.md — ein Fehlschlag ohne Empfaenger.
    _verbindungWeg() {
        this._lebenszeichenStoppen();
        if (!this.gewollt || this.reconnectTimer) return;
        console.error(`[Gateway] v2-Verbindung zu ${this.host}:${this.port} verloren — neuer Versuch in ${V2_RECONNECT_DELAY / 1000}s.`);
        this.reconnectTimer = setTimeout(async () => {
            this.reconnectTimer = null;
            this.buffer = Buffer.alloc(0);
            try {
                await this.connect();
                console.error('[Gateway] v2-Verbindung wiederhergestellt.');
            } catch (e) {
                console.error('[Gateway] v2-Neuverbindung fehlgeschlagen:', e.message);
                this._verbindungWeg();
            }
        }, V2_RECONNECT_DELAY);
        if (this.reconnectTimer.unref) this.reconnectTimer.unref();
    }

    send(envelope) {
        const payload = Buffer.from(JSON.stringify(envelope), 'utf8');
        const header = Buffer.alloc(4);
        header.writeUInt32BE(payload.length, 0);
        this.socket.write(Buffer.concat([header, payload]));
    }

    _onData(chunk) {
        this.buffer = Buffer.concat([this.buffer, chunk]);
        while (true) {
            if (this.buffer.length < 4) return;
            const len = this.buffer.readUInt32BE(0);
            if (len === 0 || len > MAX_FRAME) { this.socket.destroy(); return; }
            if (this.buffer.length < 4 + len) return;
            const payload = this.buffer.slice(4, 4 + len);
            this.buffer = this.buffer.slice(4 + len);
            let envelope;
            try {
                envelope = JSON.parse(payload.toString('utf8'));
            } catch (e) {
                // §2.1: "A frame that fails to parse as JSON MUST cause the
                // connection to be closed." Hier wurde der Rahmen bisher nur
                // uebersprungen und die Verbindung offengelassen.
                //
                // Das ist kein Formalismus: Kaputtes JSON heisst, dass der
                // Bytestrom nicht mehr das ist, wofuer wir ihn halten. Weiter
                // an derselben Stelle zu lesen bedeutet, auf gut Glueck nach
                // dem naechsten Laengenpraefix zu raten — und ein geratenes
                // Praefix kann bis zu 1 MiB Muell als naechsten "Rahmen"
                // ankuendigen. Zumachen und neu aufbauen ist billiger.
                console.error('[Gateway] Ungueltiges JSON im v2-Rahmen — Verbindung wird geschlossen.');
                this.socket.destroy();
                return;
            }
            if (this.onEnvelope) this.onEnvelope(envelope);
        }
    }

    close() {
        this.gewollt = false;
        this._lebenszeichenStoppen();
        if (this.reconnectTimer) { clearTimeout(this.reconnectTimer); this.reconnectTimer = null; }
        if (this.socket) this.socket.end();
    }
}

/**
 * Schnittstelle, die die echte WebRTC-Anbindung erfüllen muss.
 * sendToV1Peer / broadcastToV1: vom Gateway aufgerufen, wenn v2 → v1
 * onV1Message: von der WebRTC-Schicht aufgerufen, wenn ein v1-Peer sendet
 */
class V1Transport {
    sendToV1Peer(peerId, msg) { throw new Error('not implemented — wire up node-datachannel here'); }
    broadcastToV1(msg) { throw new Error('not implemented — wire up node-datachannel here'); }
    onV1Message(handler) { this._handler = handler; }
    _deliver(peerId, msg) { if (this._handler) this._handler(peerId, msg); }
}

class Gateway {
    constructor(v2Host, v2Port, gatewayNodeId, v1Transport) {
        this.idMap = new PeerIdMap(gatewayNodeId);
        this.v2 = new V2Link(v2Host, v2Port, gatewayNodeId);
        this.v1 = v1Transport;
        this.v2.onEnvelope = (env) => this._fromV2(env);
        this.v1.onV1Message((peerId, msg) => this._fromV1(peerId, msg));
    }

    async start() { await this.v2.connect(); }

    _fromV1(v1PeerId, msg) {
        const dst = msg.type === 'chat_direct' && msg.to ? this.idMap.toV2(msg.to) : '*';
        const envelope = v1ToV2(msg, v1PeerId, this.idMap, dst || '*');
        if (envelope) this.v2.send(envelope);
        // null = policy drop (private task) or v1-internal (relay_sdp etc.) — silently ignored
    }

    _fromV2(envelope) {
        const result = v2ToV1(envelope, this.idMap);
        if (!result) return;
        const { v1Msg, targetV1PeerId, broadcast } = result;

        if (broadcast) { this.v1.broadcastToV1(v1Msg); return; }

        if (targetV1PeerId) { this.v1.sendToV1Peer(targetV1PeerId, v1Msg); return; }

        // Gerichtete Nachricht, deren Ziel kein Browser-Peer dieses Gateways
        // ist — sie passiert uns nur. Verwerfen, NICHT verteilen.
        //
        // Vorher fiel dieser Fall in den Broadcast-Zweig: Eine chat_direct an
        // einen fremden v2-Knoten ging an jeden Browser, der gerade hier hing.
        // Ein Zustellproblem ist besser als ein Vertraulichkeitsbruch.
    }
}

module.exports = { Gateway, V1Transport, V2Link };
