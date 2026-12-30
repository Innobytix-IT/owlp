/**
 * mock_signaling.js — bildet signaling.php's JSON-Vertrag exakt nach,
 * NUR zum lokalen Testen. Nicht deployen, das ist nicht signaling.php.
 */
const http = require('http');

const state = new Map();

function json(res, obj) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(obj));
}

const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://x');
    const action = url.searchParams.get('action');
    let body = '';
    req.on('data', c => body += c);
    req.on('end', () => {
        let input = {};
        try { input = JSON.parse(body || '{}'); } catch (e) {}

        if (action === 'register') {
            const peer_id = require('crypto').randomBytes(8).toString('hex');
            state.set(peer_id, { id: peer_id, capabilities: input.capabilities || [], offers: [], answers: [], ice: [] });
            return json(res, { ok: true, peer_id });
        }
        if (action === 'peers') {
            const myId = url.searchParams.get('peer_id');
            const peers = [...state.values()].filter(p => p.id !== myId)
                .map(p => ({ id: p.id, capabilities: p.capabilities, joined: Date.now() }));
            return json(res, { ok: true, peers, total: peers.length });
        }
        if (action === 'offer' || action === 'answer') {
            const target = state.get(input.to);
            if (target) target[action + 's'].push({ from: input.from, sdp: input.sdp });
            return json(res, { ok: true });
        }
        if (action === 'ice') {
            const target = state.get(input.to);
            if (target) target.ice.push({ from: input.from, candidate: input.candidate });
            return json(res, { ok: true });
        }
        if (action === 'poll') {
            const p = state.get(input.peer_id);
            if (!p) return json(res, { ok: false, offers: [], answers: [], ice: [] });
            const out = { ok: true, offers: p.offers, answers: p.answers, ice: p.ice };
            p.offers = []; p.answers = []; p.ice = [];
            return json(res, out);
        }
        if (action === 'heartbeat' || action === 'leave') {
            return json(res, { ok: true });
        }
        json(res, { ok: false, error: 'unbekannte Aktion' });
    });
});

const PORT = process.env.MOCK_PORT || 15980;
server.listen(PORT, () => console.log(`[mock signaling] laeuft auf :${PORT}`));
