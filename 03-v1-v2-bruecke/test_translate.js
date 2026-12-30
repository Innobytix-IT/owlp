const assert = require('assert');
const { PeerIdMap, v1ToV2, v2ToV1 } = require('./translate.js');

let passed = 0, failed = 0;
function check(name, fn) {
    try { fn(); console.log(`  OK  ${name}`); passed++; }
    catch (e) { console.log(`FAIL  ${name}\n      ${e.message}`); failed++; }
}

console.log('--- Peer-ID-Mapping ---');
check('stabile ID pro v1-Peer, deterministisch abrufbar', () => {
    const m = new PeerIdMap('site1');
    const a = m.ensure('v1peer-abc123');
    const b = m.ensure('v1peer-abc123');
    assert.strictEqual(a, b, 'gleiche v1-ID muss gleiche v2-ID ergeben');
    assert.ok(a.startsWith('node-site1-'), 'v2-ID trÃ¤gt Gateway-Prefix');
});
check('RÃ¼ckrichtung funktioniert', () => {
    const m = new PeerIdMap();
    const v2id = m.ensure('v1peer-xyz');
    assert.strictEqual(m.toV1(v2id), 'v1peer-xyz');
});

console.log('--- hello: v1 -> v2 -> v1 ---');
check('hello-Rundreise erhÃ¤lt capabilities', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'hello', capabilities: ['compute'], node_id: 'ignored' }, 'peerA', m);
    assert.strictEqual(v2.type, 'hello');
    assert.deepStrictEqual(v2.body.capabilities, ['compute']);
    assert.strictEqual(v2.dst, '*');

    const back = v2ToV1(v2, m);
    assert.strictEqual(back.v1Msg.type, 'hello');
    assert.deepStrictEqual(back.v1Msg.capabilities, ['compute']);
});

console.log('--- compute_request: task_id <-> msg_id bleibt Korrelations-SchlÃ¼ssel ---');
check('task_id wird zu msg_id und zurÃ¼ck', () => {
    const m = new PeerIdMap();
    const v1req = { type: 'compute_request', task_id: 'abc123xy', task: { prompt: 'Wie pflanze ich Kartoffeln?', privacy: 'public' } };
    const v2 = v1ToV2(v1req, 'peerA', m);
    assert.strictEqual(v2.msg_id, 'abc123xy', 'msg_id muss exakt der v1 task_id entsprechen');
    assert.strictEqual(v2.body.task.prompt, 'Wie pflanze ich Kartoffeln?');

    const back = v2ToV1(v2, m);
    assert.strictEqual(back.v1Msg.task_id, 'abc123xy');
    assert.strictEqual(back.v1Msg.task.prompt, 'Wie pflanze ich Kartoffeln?');
});

console.log('--- PRIVACY-REGEL (wichtigster Test) ---');
check('private compute_request verlÃ¤sst das v1-Mesh NIEMALS', () => {
    const m = new PeerIdMap();
    const v1req = { type: 'compute_request', task_id: 'x', task: { prompt: 'geheim', privacy: 'private' } };
    const v2 = v1ToV2(v1req, 'peerA', m);
    assert.strictEqual(v2, null, 'private Anfragen mÃ¼ssen null ergeben (verworfen, nicht weitergeleitet)');
});
check('public compute_request wird normal weitergeleitet', () => {
    const m = new PeerIdMap();
    const v1req = { type: 'compute_request', task_id: 'x', task: { prompt: 'Ã¶ffentlich', privacy: 'public' } };
    const v2 = v1ToV2(v1req, 'peerA', m);
    assert.notStrictEqual(v2, null);
});

console.log('--- compute_result: Rundreise ---');
check('Ergebnis kommt beim richtigen v1-Peer an', () => {
    const m = new PeerIdMap();
    const v2Node = m.ensure('peerA');
    const v2result = {
        v: 2, type: 'compute_result', msg_id: 'x', src: 'node-far-away', dst: v2Node,
        ttl: 8, body: { task_id: 'task-42', result: 'Kartoffeln im Fruehjahr pflanzen.' }
    };
    const { v1Msg, targetV1PeerId } = v2ToV1(v2result, m);
    assert.strictEqual(targetV1PeerId, 'peerA', 'muss an den ursprÃ¼nglich fragenden Browser-Peer geroutet werden');
    assert.strictEqual(v1Msg.result, 'Kartoffeln im Fruehjahr pflanzen.');
});

console.log('--- chat_direct: Rundreise inkl. Adressierung ---');
check('chat_direct behÃ¤lt Ziel Ã¼ber Rundreise', () => {
    const m = new PeerIdMap();
    m.ensure('peerBob');
    const v1msg = { type: 'chat_direct', from: 'peerAlice', to: m.toV2ByV1 ? null : m.ensure('peerBob'), text: 'Treffen am Brunnen', timestamp: Date.now() };
    v1msg.to = m.ensure('peerBob');
    const v2 = v1ToV2(v1msg, 'peerAlice', m);
    assert.strictEqual(v2.type, 'chat_direct');
    assert.strictEqual(v2.dst, m.ensure('peerBob'));
    assert.strictEqual(v2.body.text, 'Treffen am Brunnen');

    const back = v2ToV1(v2, m);
    assert.strictEqual(back.targetV1PeerId, 'peerBob');
    assert.strictEqual(back.v1Msg.text, 'Treffen am Brunnen');
});

console.log('--- chat_broadcast: Rundreise ---');
check('chat_broadcast bleibt Broadcast (kein einzelnes Ziel)', () => {
    const m = new PeerIdMap();
    const v1msg = { type: 'chat_broadcast', from: 'peerA', channel: 'emergency', sender_name: 'Manuel', text: 'Sturmwarnung' };
    const v2 = v1ToV2(v1msg, 'peerA', m);
    assert.strictEqual(v2.dst, '*');
    assert.strictEqual(v2.body.channel, 'emergency');

    const back = v2ToV1(v2, m);
    assert.strictEqual(back.targetV1PeerId, null, 'Broadcast darf kein Einzelziel haben');
    assert.strictEqual(back.v1Msg.sender_name, 'Manuel');
    assert.strictEqual(back.v1Msg.channel, 'emergency');
});

console.log('--- WebRTC-Interna dÃ¼rfen das v1-Mesh nie verlassen ---');
check('relay_sdp wird verworfen, nicht weitergeleitet', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'relay_sdp', target: 'x', from: 'y', sdp: '...', sdp_type: 'offer' }, 'peerA', m);
    assert.strictEqual(v2, null);
});
check('relay_ice wird verworfen', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'relay_ice', target: 'x', from: 'y', candidate: '...' }, 'peerA', m);
    assert.strictEqual(v2, null);
});
check('pex_share wird verworfen', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'pex_share', peers: [] }, 'peerA', m);
    assert.strictEqual(v2, null);
});



console.log('--- Zwei Aufgaben-Formate (CLAUDE.md: "onComputeRequest — zwei Formate") ---');
check('messages-Format wird uebersetzt, nicht verschluckt', () => {
    const m = new PeerIdMap();
    // So schickt es der Hauptchat (index.html, sendViaNetwork)
    const v1req = { type: 'compute_request', task_id: 't1', task: {
        messages: [
            { role: 'system', content: 'Du bist Ilija.' },
            { role: 'user',   content: 'Wie reinige ich Trinkwasser?' },
        ],
        max_tokens: 1024, temperature: 0.7, privacy: 'public',
    }};
    const v2 = v1ToV2(v1req, 'peerA', m);
    assert.ok(v2, 'darf nicht verworfen werden');
    assert.strictEqual(v2.body.task.prompt, 'Wie reinige ich Trinkwasser?',
        'letzte Nutzeraeusserung ist die Frage — nicht der System-Prompt');
});
check('prompt-Format funktioniert weiterhin', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'compute_request', task_id: 't2',
        task: { prompt: 'Direkt gefragt', privacy: 'public' } }, 'peerA', m);
    assert.strictEqual(v2.body.task.prompt, 'Direkt gefragt');
});
check('Aufrufparameter gehen nicht verloren', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'compute_request', task_id: 't3',
        task: { prompt: 'x', max_tokens: 256, temperature: 0.2, privacy: 'public' } }, 'peerA', m);
    assert.strictEqual(v2.body.params.max_tokens, 256);
    assert.strictEqual(v2.body.params.temperature, 0.2);
});
check('Anfrage ohne erkennbare Frage wird verworfen', () => {
    const m = new PeerIdMap();
    assert.strictEqual(v1ToV2({ type: 'compute_request', task_id: 't4',
        task: { privacy: 'public' } }, 'peerA', m), null);
    assert.strictEqual(v1ToV2({ type: 'compute_request', task_id: 't5',
        task: { messages: [{ role: 'system', content: 'nur System' }], privacy: 'public' } }, 'peerA', m), null,
        'ein System-Prompt allein ist keine Frage');
});
check('Privacy-Regel gilt auch im messages-Format', () => {
    const m = new PeerIdMap();
    assert.strictEqual(v1ToV2({ type: 'compute_request', task_id: 't6', task: {
        messages: [{ role: 'user', content: 'vertraulich' }], privacy: 'private',
    }}, 'peerA', m), null, 'privat bleibt privat, egal in welchem Format');
});

console.log('--- Umschlag traegt hops (Draft 0.4, Paragraph 3) ---');
check('jeder uebersetzte Umschlag hat hops: 0', () => {
    const m = new PeerIdMap();
    for (const v1 of [
        { type: 'hello', capabilities: [] },
        { type: 'chat_broadcast', text: 'hallo', channel: 'general' },
        { type: 'compute_request', task_id: 'z', task: { prompt: 'f', privacy: 'public' } },
    ]) {
        const v2 = v1ToV2(v1, 'peerA', m);
        assert.strictEqual(v2.hops, 0, `${v1.type} muss hops tragen`);
    }
});

console.log('--- "an alle" und "Ziel unbekannt" duerfen sich nicht vermischen ---');
check('chat_direct an fremden Knoten wird NICHT an alle verteilt', () => {
    const m = new PeerIdMap();
    m.ensure('browser-A');                    // ein Browser haengt an diesem Gateway
    const fremd = {
        v: 2, type: 'chat_direct', msg_id: 'x1',
        src: 'node-weit-weg', dst: 'node-ganz-woanders', ttl: 8, hops: 1,
        body: { text: 'nur fuer dich', timestamp: 0 },
    };
    const r = v2ToV1(fremd, m);
    assert.strictEqual(r.broadcast, false, 'chat_direct ist niemals Broadcast');
    assert.strictEqual(r.targetV1PeerId, null, 'Ziel ist keiner unserer Browser');
    // Der Gateway verwirft daraufhin — frueher waere hier verteilt worden.
});
check('compute_result an fremden Knoten wird NICHT an alle verteilt', () => {
    const m = new PeerIdMap();
    m.ensure('browser-A');
    const r = v2ToV1({ v: 2, type: 'compute_result', msg_id: 'x2',
        src: 'node-rechner', dst: 'node-fremd', ttl: 8,
        body: { task_id: 't', result: 'geheim' } }, m);
    assert.strictEqual(r.broadcast, false);
    assert.strictEqual(r.targetV1PeerId, null);
});
check('echte Broadcasts bleiben Broadcasts', () => {
    const m = new PeerIdMap();
    for (const typ of ['hello', 'chat_broadcast']) {
        const r = v2ToV1({ v: 2, type: typ, msg_id: 'y', src: 'n', dst: '*', ttl: 8,
                           body: { text: 'hallo', capabilities: [] } }, m);
        assert.strictEqual(r.broadcast, true, `${typ} muss Broadcast bleiben`);
    }
});
check('compute_request an * ist Broadcast, an einen Knoten nicht', () => {
    const m = new PeerIdMap();
    const v2id = m.ensure('browser-B');
    const anAlle = v2ToV1({ v: 2, type: 'compute_request', msg_id: 'z1', src: 'n',
        dst: '*', ttl: 8, body: { task: { prompt: 'f' } } }, m);
    assert.strictEqual(anAlle.broadcast, true);

    const gezielt = v2ToV1({ v: 2, type: 'compute_request', msg_id: 'z2', src: 'n',
        dst: v2id, ttl: 8, body: { task: { prompt: 'f' } } }, m);
    assert.strictEqual(gezielt.broadcast, false);
    assert.strictEqual(gezielt.targetV1PeerId, 'browser-B');
});

console.log('--- link: "narrowband" — Herkunftsvermerk (§3.1) ---');
check('v2 -> v1: Vermerk kommt beim Browser an', () => {
    const m = new PeerIdMap();
    const r = v2ToV1({ v: 2, type: 'chat_broadcast', msg_id: 'l1', src: 'node-lora',
        dst: '*', ttl: 8, hops: 2, link: 'narrowband',
        body: { channel: 'general', sender_name: 'Funk', text: 'Wasser knapp' } }, m);
    assert.strictEqual(r.v1Msg.link, 'narrowband',
        'ohne den Vermerk zeigt der Browser "ungeprueft" statt "[LoRa]"');
});
check('v2 -> v1: normale Nachrichten bekommen KEINEN Vermerk angehaengt', () => {
    const m = new PeerIdMap();
    const r = v2ToV1({ v: 2, type: 'chat_broadcast', msg_id: 'l2', src: 'node-x',
        dst: '*', ttl: 8, body: { channel: 'general', text: 'hallo' } }, m);
    assert.ok(!('link' in r.v1Msg),
        'ein leeres Feld waere ein stiller Hinweis auf etwas, das nicht stimmt');
});
check('v1 -> v2: Vermerk ueberlebt den Rueckweg ins Mesh', () => {
    const m = new PeerIdMap();
    const v2 = v1ToV2({ type: 'chat_broadcast', channel: 'general',
        text: 'weiter', link: 'narrowband' }, 'browser-C', m);
    assert.strictEqual(v2.link, 'narrowband');
});
check('Rundreise v2 -> v1 -> v2 verliert den Vermerk nicht', () => {
    const m = new PeerIdMap();
    m.ensure('browser-D');
    const hin = { v: 2, type: 'chat_broadcast', msg_id: 'l3', src: 'node-funk',
        dst: '*', ttl: 8, link: 'narrowband',
        body: { channel: 'notfall', text: 'Brand Hauptstrasse' } };
    const beimBrowser = v2ToV1(hin, m);
    const zurueck = v1ToV2(beimBrowser.v1Msg, 'browser-D', m);
    assert.strictEqual(zurueck.link, 'narrowband');
});
check('der Vermerk ist reine Anzeige — er faelscht keine Verifikation', () => {
    // Die Uebersetzung darf aus "link" NIEMALS ein Vertrauensmerkmal machen.
    // Wer das Feld setzt, hat damit nur gesagt WARUM keine Signatur da ist,
    // nicht dass eine da waere. Vgl. die Luecke von 08/2026 in network.js.
    const m = new PeerIdMap();
    const r = v2ToV1({ v: 2, type: 'chat_broadcast', msg_id: 'l4', src: 'node-boese',
        dst: '*', ttl: 8, link: 'narrowband',
        body: { channel: 'general', text: 'x' } }, m);
    assert.ok(!('verifiziert' in r.v1Msg), 'Uebersetzung setzt kein Vertrauensfeld');
    assert.ok(!('schmalband' in r.v1Msg), 'schmalband entsteht erst nach der Pruefung');
});

console.log(`\n${passed} bestanden, ${failed} fehlgeschlagen`);
process.exit(failed > 0 ? 1 : 0);
