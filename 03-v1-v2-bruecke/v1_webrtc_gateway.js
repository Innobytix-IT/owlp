// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * v1_webrtc_gateway.js — echte WebRTC-Anbindung fuer den v1<->v2-Gateway
 *
 * Ersetzt den Platzhalter V1Transport aus gateway.js durch eine echte
 * Verbindung zu deinem signaling.php — dieselbe Anmelde-/Verbindungs-
 * logik wie network.js im Browser, nur hier als eigenstaendiger
 * Node.js-Prozess (kein Browser noetig).
 *
 * Nutzt node-datachannel's Browser-kompatibles Polyfill (RTCPeerConnection
 * etc.), daher fast identischer Code zu network.js's connectToPeer/
 * handleOffer/handleAnswer/handleIce — bewusst so gehalten, damit
 * beide Implementierungen sich nicht auseinanderentwickeln.
 */

const path = require('path');
const {
    RTCPeerConnection, RTCSessionDescription, RTCIceCandidate,
} = require(path.join(__dirname, 'node_modules/node-datachannel/dist/cjs/polyfill/index.cjs'));

const { V1Transport } = require('./gateway.js');

// Wie in network.js: STUN reicht nicht fuer alle Netzwerke (Mobilfunk-
// NAT, restriktive Firewalls). Eigene kostenlose TURN-Zugangsdaten unter
// https://www.metered.ca/tools/openrelay/ holen und hier eintragen.
const TURN_USERNAME = process.env.TURN_USERNAME || '';
const TURN_CREDENTIAL = process.env.TURN_CREDENTIAL || '';
const ICE_SERVERS = [
    { urls: 'stun:stun.l.google.com:19302' },
    ...(TURN_USERNAME ? [
        { urls: 'turn:standard.relay.metered.ca:80', username: TURN_USERNAME, credential: TURN_CREDENTIAL },
        { urls: 'turn:standard.relay.metered.ca:443?transport=tcp', username: TURN_USERNAME, credential: TURN_CREDENTIAL },
    ] : []),
];
if (!TURN_USERNAME) {
    console.warn('[v1-Gateway] Kein TURN-Server konfiguriert (TURN_USERNAME env fehlt) — ' +
        'Verbindungen zu Besuchern hinter restriktivem NAT koennen fehlschlagen.');
}
// Ein DAUERKNOTEN ist kein tippender Mensch.
//
// Bis 01.09.2026 stand hier dieselbe Taktung wie im Browser: alle 3 Sekunden
// pollen. Das sind rund 28.800 Anfragen am Tag gegen ein Shared-Hosting, das
// ab etwa neun gleichzeitigen Anfragen mit HTTP 503 abweist. Gemessen an dem
// Abend, an dem der Dauerknoten in Betrieb ging: 2.194 poll-Fehler in zehn
// Stunden -- rund jede fuenfte eigene Abfrage -- und 25 % Ausfall selbst bei
// EINZELNEN Anfragen mit zwei Sekunden Abstand.
//
// Die Folge war nicht bloss Verkehr: Ein Absender, dessen `kanal_fanout` einen
// 503 bekommt, markiert seine Nachricht als NICHT ZUGESTELLT -- auch wenn sie
// ueber einen anderen Weg ankommt. Am 01.09.2026 standen auf einem Handy drei
// Nachrichten als "nicht zugestellt", die nachweislich angekommen waren.
// Das ist Bug 20 an neuer Stelle, ausgeloest durch selbst erzeugte Last.
//
// Ein Knoten, der nur weiterreicht, darf traeger sein. Der Wert ist ueber
// --poll-interval einstellbar, falls eine Insel mehr Tempo braucht.
// Obergrenze fuer den Herzschlag: PEER_TIMEOUT betraegt 60 s.
const POLL_INTERVAL = parseInt(process.env.OWLP_POLL_MS || '', 10) || 10000;
const HEARTBEAT_INTERVAL = parseInt(process.env.OWLP_HEARTBEAT_MS || '', 10) || 25000;

class RealV1Transport extends V1Transport {
    constructor(signalingUrl, capabilities = ['meshbridge'], nickname = '', preferredId = '') {
        super();
        this.signalingUrl = signalingUrl.replace(/\/$/, '');
        this.capabilities = capabilities;
        // Ohne Nickname erscheint der Knoten in jeder Peer-Liste als nackte
        // Hex-ID. Das ist die Anzeige aus Bug 8 (CLAUDE.md) — dort ging der
        // Name verloren, hier wurde nie einer gesetzt. Gleiche Wirkung.
        this.nickname = nickname;
        // CLAUDE.md §5: Eine Knoten-ID muss ueber Neustarts hinweg stabil sein
        // ("Nicht wieder auf zufaellige IDs pro Session zurueckaendern").
        // Browser loesen das ueber localStorage; die Bruecke tat es gar nicht
        // und war nach jedem Neustart ein anderer Knoten — Direktnachrichten
        // an sie waren damit nicht verlaesslich adressierbar.
        this.preferredId = /^[0-9a-f]{32}$/.test(preferredId) ? preferredId : '';
        this.myId = null;
        this.peers = new Map();          // peerId -> { conn, channel, state }
        this.pendingOffers = new Set();
        this.allKnownPeers = new Set();  // alle Peers aus der Signaling-Liste (für relay_plain Fallback)
    }

    async start() {
        const reg = await this._sig('register', {
            capabilities: this.capabilities,
            ...(this.nickname ? { nickname: this.nickname } : {}),
            ...(this.preferredId ? { preferred_id: this.preferredId } : {}),
        });
        if (!reg.peer_id) throw new Error('signaling.php hat keine peer_id zurueckgegeben');
        this.myId = reg.peer_id;
        // Sitzungsgeheimnis aus register mitnehmen und bei poll/heartbeat
        // mitschicken. Ohne das weist ein aktueller Signaling-Server beide
        // Aufrufe mit "Sitzung ungueltig" ab — er kann sonst nicht
        // unterscheiden, ob wirklich WIR pollen oder jemand, der nur unsere
        // Peer-ID kennt (die gibt ?action=peers an jeden heraus).
        // Aeltere Server schicken kein Feld; dann bleibt es leer und alles
        // laeuft wie bisher.
        this.session = reg.session || '';
        console.log(`[v1-Gateway] Registriert bei ${this.signalingUrl} — ID: ${this.myId}`);
        // Nicht stillschweigend hinnehmen: Bekommen wir eine ANDERE ID als die
        // gewuenschte, ist die alte noch belegt (Geist aus einem zu schnellen
        // Neustart) oder der Server ist zu alt. Beides muss man sehen koennen.
        if (this.preferredId && this.myId !== this.preferredId) {
            console.error(`[v1-Gateway] Wunsch-ID ${this.preferredId} wurde NICHT vergeben — ` +
                          `stattdessen ${this.myId}. Alte Anmeldung laeuft noch (bis zu ` +
                          `PEER_TIMEOUT) oder der Server kennt preferred_id nicht.`);
        }

        setInterval(() => this._poll().catch(e => console.error('[v1-Gateway] poll-Fehler:', e.message)), POLL_INTERVAL);
        setInterval(() => this._sig('heartbeat', {
            peer_id: this.myId, capabilities: this.capabilities, session: this.session,
            ...(this.nickname ? { nickname: this.nickname } : {}),
        }).catch(() => {}), HEARTBEAT_INTERVAL);
        // Der erste Poll darf NICHT toedlich sein. Siehe _antwort(): ein
        // einzelner 503 beendete bis 01.09.2026 den ganzen Prozess, obwohl
        // die Anmeldung bereits stand und der Takt darueber laengst lief.
        await this._poll().catch(e =>
            console.error('[v1-Gateway] Erster poll fehlgeschlagen (' + e.message +
                          ') — der Takt versucht es weiter.'));
    }

    // ---- relay_plain: Fallback-Senden wenn kein WebRTC-DataChannel offen ist ----
    async _relayPlain(toPeerId, msg) {
        if (!this.myId) return;
        await this._sig('relay_plain', {
            from: this.myId,
            to: toPeerId,
            payload: JSON.stringify(msg),
            msg_id: require('crypto').randomBytes(4).toString('hex'),
        });
    }

    // ---- V1Transport-Schnittstelle (von gateway.js aufgerufen) ----
    sendToV1Peer(peerId, msg) {
        const p = this.peers.get(peerId);
        if (p?.channel?.readyState === 'open') {
            p.channel.send(JSON.stringify(msg));
            return true;
        }
        // Fallback: relay_plain wenn DataChannel noch nicht offen
        this._relayPlain(peerId, msg).catch(() => {});
        return false;
    }

    broadcastToV1(msg) {
        const json = JSON.stringify(msg);
        const sent = new Set();
        // Fast path: WebRTC DataChannel
        for (const [peerId, p] of this.peers.entries()) {
            if (p.channel?.readyState === 'open') {
                try { p.channel.send(json); } catch (e) {}
                sent.add(peerId);
            }
        }
        // Fallback: relay_plain für alle anderen bekannten Peers
        for (const peerId of this.allKnownPeers) {
            if (!sent.has(peerId)) {
                this._relayPlain(peerId, msg).catch(() => {});
            }
        }
    }

    // Antwort auswerten, BEVOR sie als JSON gelesen wird.
    //
    // IONOS weist ab etwa neun gleichzeitigen Anfragen mit HTTP 503 ab und
    // schickt dabei den reinen TEXT "Service Unavailable" -- kein JSON.
    // `res.json()` warf daraufhin einen SyntaxError, der ungebremst bis in
    // main() durchschlug und den Prozess beendete:
    //
    //   Fehler beim Start: SyntaxError: Unexpected token 'S',
    //   "Service Unavailable" is not valid JSON
    //
    // Gemessen am 01.09.2026: 25 % Ausfall selbst bei EINZELNEN Anfragen mit
    // zwei Sekunden Abstand. Ein Viertel aller Startversuche endete also
    // sofort -- und der Wachhund schickte den Knoten alle fuenf Minuten in
    // dieselbe Lotterie. Dass er seit 14:04 lief, war Glueck.
    async _antwort(res, action) {
        if (!res.ok) {
            const fehler = new Error(`HTTP ${res.status} bei ${action}`);
            // 5xx und 429 heissen "gleich nochmal", nicht "endgueltig aus".
            fehler.voruebergehend = res.status === 429 || res.status >= 500;
            throw fehler;
        }
        const text = await res.text();
        try {
            return JSON.parse(text);
        } catch (e) {
            throw new Error(`Antwort auf ${action} war kein JSON: ` +
                            text.slice(0, 60));
        }
    }

    // ---- Signaling-Helper (identische API wie network.js's signal()) ----
    async _sig(action, body) {
        const url = `${this.signalingUrl}?action=${action}`;
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        return this._antwort(res, action);
    }

    async _sigGet(action, query = '') {
        const res = await fetch(`${this.signalingUrl}?action=${action}${query}`);
        return this._antwort(res, action);
    }

    // ---- Polling (wie network.js's poll()) ----
    async _poll() {
        if (!this.myId) return;

        // Peers-Liste aktualisieren + WebRTC-Verbindungen aufbauen
        const peersRes = await this._sigGet('peers', `&peer_id=${this.myId}`);
        const freshPeers = new Set();
        for (const peer of peersRes.peers || []) {
            freshPeers.add(peer.id);
            this.allKnownPeers.add(peer.id);
            if (!this.peers.has(peer.id) && !this.pendingOffers.has(peer.id)) {
                await this._connectToPeer(peer.id);
            }
        }
        // Peers die nicht mehr im Signaling auftauchen vergessen
        for (const id of this.allKnownPeers) {
            if (!freshPeers.has(id)) this.allKnownPeers.delete(id);
        }

        // WebRTC-Signaling (Offer/Answer/ICE)
        const msgs = await this._sig('poll', { peer_id: this.myId, session: this.session });
        if (msgs && msgs.ok === false && msgs.error) {
            // Nicht stumm weiterlaufen: Ohne gueltige Sitzung kommt nie wieder
            // etwas an, und ein Gateway, der nichts mehr durchreicht, sieht
            // von aussen aus wie ein Netzproblem.
            console.error(`[v1-Gateway] poll abgewiesen: ${msgs.error}`);
        }
        for (const offer of msgs.offers || []) await this._handleOffer(offer.from, offer.sdp);
        for (const answer of msgs.answers || []) await this._handleAnswer(answer.from, answer.sdp);
        for (const ice of msgs.ice || []) await this._handleIce(ice.from, ice.candidate);

        // relay_messages: Nachrichten von Peers ohne offenen DataChannel
        for (const rm of msgs.relay_messages || []) {
            try {
                const msg = JSON.parse(rm.payload);
                if (msg.type && msg.type !== 'hello') {
                    this._deliver(rm.from, msg);
                }
            } catch (e) {}
        }
    }

    // ---- Verbindungsaufbau (mirrors network.js connectToPeer) ----
    async _connectToPeer(peerId) {
        if (this.peers.has(peerId) || this.pendingOffers.has(peerId)) return;
        this.pendingOffers.add(peerId);
        console.log(`[v1-Gateway] Verbinde mit Browser-Peer ${peerId.slice(0, 8)}...`);

        const conn = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        const channel = conn.createDataChannel('ilija', { ordered: true });
        this._setupChannel(channel, peerId);
        this.peers.set(peerId, { conn, channel, state: 'connecting' });

        conn.onicecandidate = (e) => {
            if (e.candidate) {
                this._sig('ice', { from: this.myId, to: peerId, candidate: JSON.stringify(e.candidate) }).catch(() => {});
            }
        };

        const offer = await conn.createOffer();
        await conn.setLocalDescription(offer);
        await this._sig('offer', { from: this.myId, to: peerId, sdp: JSON.stringify(conn.localDescription) });
    }

    async _handleOffer(fromId, sdpJson) {
        const existing = this.peers.get(fromId);
        if (existing) {
            // Glare: beide Seiten haben gleichzeitig ein Offer geschickt.
            // "Perfect Negotiation", identisch zur Regel in network.js:
            // die numerisch/lexikalisch kleinere ID ist "polite" und weicht.
            const polite = this.myId < fromId;
            if (!polite) return;  // eigenes Offer hat Vorrang, eingehendes ignorieren
            if (existing.channel) {
                existing.channel.onclose = null;
                existing.channel.onopen = null;
                existing.channel.onmessage = null;
            }
            try { existing.conn.close(); } catch (e) {}
            this.peers.delete(fromId);
            this.pendingOffers.delete(fromId);
        }

        console.log(`[v1-Gateway] Verbindungsanfrage von ${fromId.slice(0, 8)}`);

        const conn = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        this.peers.set(fromId, { conn, channel: null, state: 'connecting' });

        conn.ondatachannel = (e) => {
            const p = this.peers.get(fromId);
            if (p) p.channel = e.channel;
            this._setupChannel(e.channel, fromId);
        };

        conn.onicecandidate = (e) => {
            if (e.candidate) {
                this._sig('ice', { from: this.myId, to: fromId, candidate: JSON.stringify(e.candidate) }).catch(() => {});
            }
        };

        await conn.setRemoteDescription(new RTCSessionDescription(JSON.parse(sdpJson)));
        const answer = await conn.createAnswer();
        await conn.setLocalDescription(answer);
        await this._sig('answer', { from: this.myId, to: fromId, sdp: JSON.stringify(conn.localDescription) });
    }

    async _handleAnswer(fromId, sdpJson) {
        const p = this.peers.get(fromId);
        if (!p) return;
        await p.conn.setRemoteDescription(new RTCSessionDescription(JSON.parse(sdpJson)));
        this.pendingOffers.delete(fromId);
    }

    async _handleIce(fromId, candidateJson) {
        const p = this.peers.get(fromId);
        if (!p?.conn) return;
        try { await p.conn.addIceCandidate(new RTCIceCandidate(JSON.parse(candidateJson))); } catch (e) {}
    }

    _setupChannel(channel, peerId) {
        channel.onopen = () => {
            const p = this.peers.get(peerId);
            if (p) p.state = 'connected';
            this.pendingOffers.delete(peerId);
            console.log(`[v1-Gateway] Verbunden mit ${peerId.slice(0, 8)}`);
            channel.send(JSON.stringify({ type: 'hello', capabilities: this.capabilities, node_id: this.myId }));
        };
        channel.onclose = () => {
            this.peers.delete(peerId);
            this.pendingOffers.delete(peerId);
            console.log(`[v1-Gateway] ${peerId.slice(0, 8)} getrennt`);
        };
        channel.onmessage = (e) => {
            try {
                const msg = JSON.parse(e.data);
                if (msg.type === 'hello') return;   // nur Capabilities-Austausch, nichts weiterzuleiten
                this._deliver(peerId, msg);
            } catch (e) {}
        };
    }
}

module.exports = { RealV1Transport };
