// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * OWLP Gateway — Übersetzungsschicht v1 (flach, WebRTC) <-> v2 (Umschlag, TCP)
 *
 * Reine Funktionen, keine Netzwerk-Abhängigkeiten. Der eigentliche
 * WebRTC- und TCP-Transport (gateway.js) ruft nur diese Funktionen auf.
 * Das hält den fehleranfälligsten Teil (Feld-Zuordnung, Adress-Mapping)
 * isoliert und ohne Browser oder echte Verbindung testbar.
 */

const crypto = require('crypto');

function newMsgId() {
    return crypto.randomBytes(4).toString('hex');
}

/**
 * Jeder v1-Browser-Peer bekommt vom Gateway EINE stabile v2-Node-ID,
 * die für die Lebensdauer der WebRTC-Verbindung gilt. So kann das
 * v2-Mesh einen bestimmten Website-Besucher gezielt ansprechen, statt
 * nur "irgendwer beim Gateway".
 */
class PeerIdMap {
    constructor(gatewayPrefix = 'gw') {
        this.v1ToV2 = new Map();
        this.v2ToV1 = new Map();
        this.prefix = gatewayPrefix;
    }
    ensure(v1PeerId) {
        if (this.v1ToV2.has(v1PeerId)) return this.v1ToV2.get(v1PeerId);
        const v2Id = `node-${this.prefix}-${crypto.randomBytes(3).toString('hex')}`;
        this.v1ToV2.set(v1PeerId, v2Id);
        this.v2ToV1.set(v2Id, v1PeerId);
        return v2Id;
    }
    toV2(v1PeerId) { return this.v1ToV2.get(v1PeerId) || null; }
    toV1(v2NodeId) { return this.v2ToV1.get(v2NodeId) || null; }
    remove(v1PeerId) {
        const v2Id = this.v1ToV2.get(v1PeerId);
        if (v2Id) { this.v2ToV1.delete(v2Id); this.v1ToV2.delete(v1PeerId); }
    }
}

// ---------------------------------------------------------------
// v1 -> v2
// ---------------------------------------------------------------

/**
 * @param v1Msg   the flat message as received over a v1 DataChannel
 * @param v1PeerId  which v1 browser peer sent it (from the connection,
 *                   not from the message — v1 has no `from` field for
 *                   most types)
 * @param idMap     PeerIdMap instance
 * @param dst       v2 destination ('*' for broadcast, or a specific
 *                   v2 node id if this is being relayed onward)
 */
/**
 * Holt den Prompt aus einer v1-Compute-Aufgabe.
 *
 * v1 kennt ZWEI Formen, und das ist keine Nachlässigkeit, sondern
 * dokumentierte Absicht (CLAUDE.md, "onComputeRequest — zwei Formate"):
 *
 *   { prompt: "Wie reinige ich Wasser?" }              ← KI-Helfer im Widget
 *   { messages: [{role, content}, ...], max_tokens }   ← Hauptchat
 *
 * Der Gateway kannte nur die erste. Eine Anfrage aus dem Hauptchat wurde
 * dadurch mit LEEREM Prompt ins v2-Netz weitergereicht: Der v2-Knoten bekam
 * eine Frage ohne Frage und antwortete auf nichts. Kein Fehler, keine
 * Meldung — nur eine sinnlose Antwort.
 */
function promptAusTask(task) {
    if (typeof task.prompt === 'string' && task.prompt) return task.prompt;
    if (Array.isArray(task.messages)) {
        // Letzte Nutzeräußerung ist die eigentliche Frage; ein System-Prompt
        // steht davor und gehört nicht ins v2-Feld.
        for (let i = task.messages.length - 1; i >= 0; i--) {
            const m = task.messages[i];
            if (m && m.role === 'user' && typeof m.content === 'string') return m.content;
        }
    }
    return '';
}

function v1ToV2(v1Msg, v1PeerId, idMap, dst = '*') {
    const src = idMap.ensure(v1PeerId);
    // hops zählt aufwärts und gehört seit Draft 0.4 in jeden Umschlag (§3).
    // Ohne das Feld überspringt ein empfangender v2-Knoten das Routenlernen
    // für alles, was über diesen Gateway kommt — die Browser-Seite bliebe
    // dauerhaft unerreichbar für gelernte Unicast-Wege (§6.5).
    const base = { v: 2, msg_id: newMsgId(), src, dst, ttl: 8, hops: 0 };

    switch (v1Msg.type) {
        case 'hello':
            return {
                ...base, type: 'hello', dst: '*',
                body: {
                    node_id: src,
                    capabilities: v1Msg.capabilities || [],
                    models: [],        // v1 hat kein Modell-Feld — Gateway weiß es nicht
                    encodings: ['json'],
                    tps: 0
                }
            };

        case 'compute_request': {
            // PRIVACY-REGEL: v1 kennzeichnet Nutzer-Gespräche explizit.
            // Der Gateway lässt "private" NIEMALS ins v2-Mesh — das wäre
            // ein stiller Bruch des Opt-in-Schutzes, den v1 bewusst hat.
            const task = v1Msg.task || {};
            if (task.privacy === 'private') return null;

            const prompt = promptAusTask(task);
            // Eine Anfrage ohne erkennbare Frage gehört nicht ins v2-Netz.
            // Vorher wurde sie mit leerem Prompt weitergereicht und band
            // dort einen Rechenknoten für eine Antwort auf nichts.
            if (!prompt) return null;

            return {
                ...base, type: 'compute_request', dst: '*',
                msg_id: v1Msg.task_id || base.msg_id,  // task_id = msg_id, direkt kompatibel
                body: {
                    task: { type: 'generate', prompt },
                    // Aufrufparameter mitnehmen statt verwerfen — sonst
                    // antwortet der v2-Knoten mit anderen Einstellungen als
                    // der Fragende erwartet.
                    params: {
                        ...(task.max_tokens  != null ? { max_tokens:  task.max_tokens  } : {}),
                        ...(task.temperature != null ? { temperature: task.temperature } : {}),
                    }
                }
            };
        }

        case 'compute_result':
            return {
                ...base, type: 'compute_result',
                msg_id: v1Msg.task_id || base.msg_id,
                body: { task_id: v1Msg.task_id, result: v1Msg.result, node_id: src }
            };

        case 'chat_direct':
            return {
                ...base, type: 'chat_direct',
                dst: v1Msg.to ? (idMap.toV2(v1Msg.to) || v1Msg.to) : dst,
                body: { text: v1Msg.text, timestamp: Math.floor((v1Msg.timestamp || Date.now()) / 1000) }
            };

        case 'chat_broadcast':
            return {
                ...base, type: 'chat_broadcast', dst: '*',
                // Kam die Nachricht schon als Schmalband herein, bleibt der
                // Vermerk auch auf dem Rueckweg ins v2-Netz erhalten (§3.1).
                ...(v1Msg.link ? { link: v1Msg.link } : {}),
                body: {
                    channel: v1Msg.channel || 'general',
                    sender_name: v1Msg.sender_name || null,
                    text: v1Msg.text
                }
            };

        // relay_sdp, relay_ice, pex_share: reine v1-WebRTC-Interna.
        // Verlassen das v1-Mesh nie — kein v2-Äquivalent, kein Fehler.
        default:
            return null;
    }
}

// ---------------------------------------------------------------
// v2 -> v1
// ---------------------------------------------------------------

/**
 * @param v2Envelope   full envelope as received over the v2 TCP link
 * @param idMap        PeerIdMap instance
 * @returns { v1Msg, targetV1PeerId, broadcast }
 *
 * `broadcast: true`  → an ALLE v1-Peers dieses Gateways ausliefern
 * `broadcast: false` → nur an targetV1PeerId; ist der null, gehört die
 *                      Nachricht NICHT hierher und wird verworfen
 *
 * Warum die beiden Fälle getrennt sein müssen
 * -------------------------------------------
 * Vorher bedeutete `targetV1PeerId === null` beides zugleich: „an alle" UND
 * „Ziel unbekannt". Der Gateway konnte sie nicht unterscheiden und hat im
 * Zweifel gesendet. Damit landete eine `chat_direct` an einen fremden
 * v2-Knoten — also eine Nachricht, die diesen Gateway nur passiert — bei
 * JEDEM Browser, der gerade an ihm hing. Dasselbe galt für
 * `compute_result`: fremde Antworten an alle.
 *
 * Im Zweifel verwerfen ist hier richtig: Eine nicht zustellbare
 * Direktnachricht ist ein Zustellproblem, eine falsch zugestellte ist ein
 * Vertraulichkeitsbruch.
 */
function v2ToV1(v2Envelope, idMap) {
    const body = v2Envelope.body || {};

    switch (v2Envelope.type) {
        case 'hello':
            return {
                v1Msg: { type: 'hello', capabilities: body.capabilities || [], node_id: v2Envelope.src },
                targetV1PeerId: null, broadcast: true
            };

        case 'compute_request':
            return {
                v1Msg: {
                    type: 'compute_request',
                    task_id: v2Envelope.msg_id,
                    task: { prompt: (body.task && body.task.prompt) || '', privacy: 'public' }
                },
                targetV1PeerId: v2Envelope.dst === '*' ? null : idMap.toV1(v2Envelope.dst),
                broadcast: v2Envelope.dst === '*'
            };

        case 'compute_result':
            return {
                v1Msg: { type: 'compute_result', task_id: body.task_id, result: body.result },
                targetV1PeerId: idMap.toV1(v2Envelope.dst), broadcast: false
            };

        case 'chat_direct':
            return {
                v1Msg: {
                    type: 'chat_direct', from: v2Envelope.src, to: v2Envelope.dst,
                    text: body.text, timestamp: (body.timestamp || 0) * 1000
                },
                targetV1PeerId: idMap.toV1(v2Envelope.dst), broadcast: false
            };

        case 'chat_broadcast':
            return {
                v1Msg: {
                    type: 'chat_broadcast', from: v2Envelope.src,
                    channel: body.channel || 'general',
                    sender_name: body.sender_name || null,
                    text: body.text, timestamp: Date.now(),
                    // Herkunftsvermerk (§3.1) durchreichen: Er erklaert dem
                    // Browser, WARUM keine Signatur dabei ist. Ohne ihn zeigt
                    // dieselbe Funknachricht je nach Weg "[LoRa]" oder
                    // "ungeprueft". Reiner Anzeigehinweis — die Signatur-
                    // pruefung laeuft davon unbeeinflusst.
                    ...(v2Envelope.link ? { link: v2Envelope.link } : {})
                },
                targetV1PeerId: null, broadcast: true
            };

        default:
            return null;  // unbekannter/ nicht-übersetzbarer Typ — verwerfen
    }
}

module.exports = { PeerIdMap, v1ToV2, v2ToV1, newMsgId };
