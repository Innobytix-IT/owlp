// Testet die ECHTEN Funktionen aus network.js (per Kopie, da network.js
// ein Browser-Modul ist) gegen den echten laufenden PHP-Signaling-Server.

const SIGNALING_URL = process.argv[2] || 'http://localhost:18085/signaling.php';

function makeNode(myId, session) {
    const relayKeys = new Map();
    const relayKeypairs = new Map();
    const relayPending = new Map();
    let receivedMessages = [];

    // Die Sitzungskennung gehoert an JEDE Anfrage, nicht nur an poll.
    //
    // signaling.php gibt sie bei `register` aus und weist ohne sie mit
    // {"ok":false,"error":"Sitzung ungueltig"} ab. Dieser Test stammt aus
    // der Zeit davor und war seither dauerhaft rot — er meldete "B hat
    // empfangen: []", was wie ein Fehler in der Rueckfallebene aussah.
    // Tatsaechlich war nur sein Abholversuch abgewiesen worden; abgelegt
    // hatte der Server alles richtig (am 06.08.2026 gegen die Live-Instanz
    // nachgemessen). Ein Test, der nicht bestehen KANN, ist schlimmer als
    // keiner: Man gewoehnt sich an sein Rot.
    async function signal(action, body) {
        const res = await fetch(`${SIGNALING_URL}?action=${action}`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session, ...(body || {}) })
        });
        return res.json();
    }

    function bufToB64(buf) { return Buffer.from(buf).toString('base64'); }
    function b64ToBuf(b64) { return Uint8Array.from(Buffer.from(b64, 'base64')); }

    async function ensureRelayKey(peerId) {
        if (relayKeys.has(peerId) || relayKeypairs.has(peerId)) return;
        const kp = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveKey']);
        relayKeypairs.set(peerId, kp);
        const pubRaw = await crypto.subtle.exportKey('raw', kp.publicKey);
        await signal('relay_pubkey', { from: myId, to: peerId, pubkey: bufToB64(pubRaw) });
    }

    async function handleRelayPubkey(fromId, pubkeyB64) {
        let kp = relayKeypairs.get(fromId);
        if (!kp) {
            kp = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveKey']);
            relayKeypairs.set(fromId, kp);
            const pubRaw = await crypto.subtle.exportKey('raw', kp.publicKey);
            await signal('relay_pubkey', { from: myId, to: fromId, pubkey: bufToB64(pubRaw) });
        }
        const theirPub = await crypto.subtle.importKey('raw', b64ToBuf(pubkeyB64), { name: 'ECDH', namedCurve: 'P-256' }, false, []);
        const sharedKey = await crypto.subtle.deriveKey({ name: 'ECDH', public: theirPub }, kp.privateKey, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
        relayKeys.set(fromId, sharedKey);
        relayKeypairs.delete(fromId);
        const queued = relayPending.get(fromId) || [];
        relayPending.delete(fromId);
        for (const msg of queued) await sendViaRelay(fromId, msg);
    }

    async function sendViaRelay(peerId, msgObj) {
        const key = relayKeys.get(peerId);
        if (!key) {
            if (!relayPending.has(peerId)) relayPending.set(peerId, []);
            relayPending.get(peerId).push(msgObj);
            await ensureRelayKey(peerId);
            return;
        }
        const iv = crypto.getRandomValues(new Uint8Array(12));
        const plaintext = new TextEncoder().encode(JSON.stringify(msgObj));
        const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, plaintext);
        await signal('relay_cipher', { from: myId, to: peerId, iv: bufToB64(iv), ciphertext: bufToB64(ciphertext) });
    }

    async function handleRelayCipher(fromId, ivB64, ciphertextB64) {
        const key = relayKeys.get(fromId);
        if (!key) return;
        const plaintext = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: b64ToBuf(ivB64) }, key, b64ToBuf(ciphertextB64));
        const msg = JSON.parse(new TextDecoder().decode(plaintext));
        receivedMessages.push(msg);
    }

    async function pollOnce() {
        const msgs = await signal('poll', { peer_id: myId });
        for (const pk of msgs.relay_pubkeys || []) await handleRelayPubkey(pk.from, pk.pubkey);
        for (const c of msgs.relay_ciphers || []) await handleRelayCipher(c.from, c.iv, c.ciphertext);
    }

    return { sendViaRelay, pollOnce, getReceived: () => receivedMessages };
}

async function main() {
    const regA = await (await fetch(`${SIGNALING_URL}?action=register`, { method: 'POST', body: '{}' })).json();
    const regB = await (await fetch(`${SIGNALING_URL}?action=register`, { method: 'POST', body: '{}' })).json();
    const A = makeNode(regA.peer_id, regA.session);
    const B = makeNode(regB.peer_id, regB.session);
    console.log(`A=${regA.peer_id}  B=${regB.peer_id}`);

    console.log('\n--- A sendet Chat-Nachricht an B (Kanal noch nicht verbunden -> Rueckfallebene) ---');
    await A.sendViaRelay(regB.peer_id, { type: 'chat_direct', from: regA.peer_id, to: regB.peer_id, text: 'Geheime Testnachricht ueber Rueckfallebene', timestamp: Date.now() });

    console.log('--- B pollt (empfaengt Schluesselteil von A) ---');
    await B.pollOnce();
    console.log('--- A pollt (empfaengt Schluesselteil von B, verschluesselt jetzt die wartende Nachricht) ---');
    await A.pollOnce();
    console.log('--- B pollt erneut (sollte jetzt die entschluesselte Nachricht haben) ---');
    await B.pollOnce();
    await new Promise(r => setTimeout(r, 300));
    await B.pollOnce();

    const received = B.getReceived();
    console.log('\nB hat empfangen:', received);

    const ok = received.length === 1 && received[0].text === 'Geheime Testnachricht ueber Rueckfallebene';
    console.log(ok ? '\nBESTANDEN: verschluesselte Rueckfallebene funktioniert Ende-zu-Ende ueber echten PHP-Server'
                    : '\nFEHLGESCHLAGEN');
    process.exit(ok ? 0 : 1);
}

main().catch(e => { console.error('FEHLER:', e); process.exit(1); });
