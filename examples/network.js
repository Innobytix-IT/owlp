/**
 * Ilija Network — WebRTC P2P Mesh
 *
 * Jeder Browser der Ilija öffnet wird automatisch ein anonymer Knoten.
 * Knoten verbinden sich selbst, ohne dass der Nutzer etwas tun muss.
 * Nach dem Verbindungsaufbau läuft alles direkt P2P — der Server sieht nichts.
 */

const IlijaNetwork = (() => {

    // --- Konfiguration ---
    const BOOTSTRAP_PRIMARY  = 'signaling.php';   // eigener Server (relativ)
    const BOOTSTRAP_CACHE_KEY = 'ilija_bootstrap_cache';
    const FAILOVER_TIMEOUT   = 5000;  // ms pro Verbindungsversuch

    // Wird dynamisch zum ersten antwortenden Server gesetzt
    let SIGNALING_URL = BOOTSTRAP_PRIMARY;

    const POLL_INTERVAL      = 3000;
    const HEARTBEAT_INTERVAL = 10000;
    const MAX_PEERS          = 8;
    const ICE_SERVERS        = [
        { urls: 'stun:stun.l.google.com:19302' },
        { urls: 'stun:stun1.l.google.com:19302' }
    ];

    // --- Aufgaben-Typen ---
    // PUBLIC:  unkritisch — Web-Suche, Übersetzung, öffentliche Zusammenfassungen
    //          → darf automatisch an andere Knoten delegiert werden
    // PRIVATE: Gesprächsinhalte des Nutzers
    //          → bleibt lokal, außer Nutzer hat explizit Opt-in erteilt
    const TASK_TYPE = { PUBLIC: 'public', PRIVATE: 'private' };

    // --- Zustand ---
    let myId              = null;
    let peers             = new Map();   // peer_id → { conn, channel, state }
    let capabilities      = [];
    let canSharePrivate   = false;       // Standard: Gesprächsinhalte NICHT teilen
    let onPeerMessage     = null;
    let onNetworkUpdate   = null;
    let pollTimer         = null;
    let heartbeatTimer    = null;
    let pendingOffers     = new Set();

    // --- Öffentliche API ---

    async function join(caps = [], onMessage = null, onUpdate = null) {
        capabilities    = caps;
        onPeerMessage   = onMessage;
        onNetworkUpdate = onUpdate;

        // Kandidaten: eigener Server zuerst, dann gecachte externe Server als Fallback
        const candidates = [BOOTSTRAP_PRIMARY];
        try {
            const cached = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
            for (const url of cached) {
                if (!candidates.includes(url)) candidates.push(url);
            }
        } catch(e) {}

        // Kaskadierend registrieren — erster erreichbarer Server wird aktiver Signaling-Server
        let registered = false;
        for (const serverUrl of candidates) {
            try {
                log(`Versuche Bootstrap-Server: ${serverUrl}`);
                const res = await signalTo(serverUrl, 'register', { capabilities });
                if (res?.peer_id) {
                    myId = res.peer_id;
                    SIGNALING_URL = serverUrl;
                    registered = true;
                    log(`Dem Netz beigetreten via: ${SIGNALING_URL} — ID: ${myId}`);
                    break;
                }
            } catch(e) {
                log(`Kein Kontakt zu ${serverUrl} — nächster Kandidat...`);
            }
        }

        if (!registered) throw new Error('Kein Signaling-Server erreichbar.');

        notifyUpdate();
        await loadRegistry();

        for (const sigUrl of externalSignalingServers) {
            registerAtExternal(sigUrl).catch(() => {});
        }

        pollTimer      = setInterval(poll, POLL_INTERVAL);
        heartbeatTimer = setInterval(heartbeat, HEARTBEAT_INTERVAL);
        window.addEventListener('beforeunload', leave);

        await poll();
        return myId;
    }

    // Externe Signaling-Server aus der Registry
    let externalSignalingServers = [];
    let externalPeerIds = new Map();

    // Leitet die Basis-URL vom aktiven Signaling-Server ab
    function signalingBase() {
        if (SIGNALING_URL === BOOTSTRAP_PRIMARY || !SIGNALING_URL.startsWith('http')) {
            return '.';  // Relative Pfade — eigener Server
        }
        return SIGNALING_URL.replace(/\/signaling\.php$/, '');
    }

    async function loadRegistry() {
        try {
            const base = signalingBase();
            const res  = await fetch(`${base}/registry.json`);
            if (!res.ok) return;
            const data  = await res.json();
            const nodes = data.nodes || [];

            const allSignaling = nodes
                .filter(n => n.active && n.signaling)
                .map(n => n.signaling);

            // Für nächste Session und Extension-Failover cachen
            if (allSignaling.length > 0) {
                localStorage.setItem(BOOTSTRAP_CACHE_KEY, JSON.stringify(allSignaling));
                log(`Registry: ${allSignaling.length} Knoten gecacht`);
            }

            externalSignalingServers = allSignaling.filter(url => url !== SIGNALING_URL);

            fetch(`${base}/crawler.php`).catch(() => {});
        } catch(e) {
            log('Registry nicht verfügbar — nutze gecachte Server');
            try {
                const cached = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
                externalSignalingServers = cached.filter(url => url !== SIGNALING_URL);
            } catch(err) {}
        }
    }

    // Fetch an eine explizite Server-URL mit Timeout (für Failover-Schleife)
    async function signalTo(url, action, body = null, queryExtra = '') {
        const target     = `${url}?action=${action}${queryExtra ? '&' + queryExtra : ''}`;
        const controller = new AbortController();
        const timer      = setTimeout(() => controller.abort(), FAILOVER_TIMEOUT);
        try {
            const opts = body
                ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: controller.signal }
                : { method: 'GET', signal: controller.signal };
            const res = await fetch(target, opts);
            clearTimeout(timer);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            return await res.json();
        } catch(e) {
            clearTimeout(timer);
            throw e;
        }
    }

    async function registerAtExternal(sigUrl) {
        try {
            const res = await fetch(`${sigUrl}?action=register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ capabilities })
            });
            const data = await res.json();
            if (data.ok && data.peer_id) {
                externalPeerIds.set(sigUrl, data.peer_id);
                log(`Auch registriert bei: ${new URL(sigUrl).hostname}`);
                // Peers von diesem externen Server ebenfalls entdecken
                pollExternal(sigUrl);
            }
        } catch(e) {}
    }

    async function pollExternal(sigUrl) {
        try {
            const myExternalId = externalPeerIds.get(sigUrl);
            if (!myExternalId) return;

            const res  = await fetch(`${sigUrl}?action=peers&peer_id=${myExternalId}`);
            const data = await res.json();

            for (const peer of data.peers || []) {
                if (!peers.has(peer.id) && !pendingOffers.has(peer.id) && peers.size < MAX_PEERS) {
                    await connectToPeerViaExternal(peer.id, peer.capabilities || [], sigUrl, myExternalId);
                }
            }
        } catch(e) {}
    }

    async function connectToPeerViaExternal(peerId, peerCapabilities, sigUrl, myExternalId) {
        if (peers.has(peerId) || pendingOffers.has(peerId)) return;
        pendingOffers.add(peerId);

        const conn    = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        const channel = conn.createDataChannel('ilija', { ordered: true });

        setupChannel(channel, peerId, peerCapabilities);
        setupConnection(conn, peerId);
        peers.set(peerId, { conn, channel, state: 'connecting', capabilities: peerCapabilities });

        conn.onicecandidate = async (e) => {
            if (e.candidate) {
                await fetch(`${sigUrl}?action=ice`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ from: myExternalId, to: peerId, candidate: JSON.stringify(e.candidate) })
                }).catch(() => {});
            }
        };

        const offer = await conn.createOffer();
        await conn.setLocalDescription(offer);
        await fetch(`${sigUrl}?action=offer`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ from: myExternalId, to: peerId, sdp: JSON.stringify(offer) })
        }).catch(() => {});
    }

    async function leave() {
        clearInterval(pollTimer);
        clearInterval(heartbeatTimer);
        peers.forEach(p => { try { p.conn.close(); } catch(e) {} });
        peers.clear();
        if (myId) await signal('leave', { peer_id: myId });
        myId = null;
    }

    // Nachricht an alle verbundenen Peers senden
    function broadcast(msg) {
        const json = JSON.stringify(msg);
        peers.forEach(p => {
            if (p.channel?.readyState === 'open') {
                try { p.channel.send(json); } catch(e) {}
            }
        });
    }

    // Nachricht an einen bestimmten Peer senden
    function sendToPeer(peerId, msg) {
        const p = peers.get(peerId);
        if (p?.channel?.readyState === 'open') {
            p.channel.send(JSON.stringify(msg));
            return true;
        }
        return false;
    }

    // Unkritische Aufgabe an Netz delegieren (immer erlaubt)
    // Geeignet für: Web-Suche, Übersetzung, Zusammenfassungen öffentlicher Texte
    async function requestComputePublic(task) {
        return _delegateToNetwork({ ...task, privacy: TASK_TYPE.PUBLIC });
    }

    // Gesprächsinhalt an Netz delegieren (nur mit explizitem Opt-in)
    // Wirft einen Fehler wenn canSharePrivate === false
    async function requestComputePrivate(task) {
        if (!canSharePrivate) {
            throw new Error('PRIVATE_SHARING_DISABLED');
        }
        return _delegateToNetwork({ ...task, privacy: TASK_TYPE.PRIVATE });
    }

    // Interne Delegierungs-Logik
    async function _delegateToNetwork(task) {
        const computePeers = [...peers.values()].filter(
            p => p.state === 'connected' && p.capabilities?.includes('compute')
        );
        if (computePeers.length === 0) {
            throw new Error('Kein Compute-Knoten im Netz verfügbar');
        }

        return new Promise((resolve, reject) => {
            const taskId = Math.random().toString(36).slice(2);
            const timeout = setTimeout(
                () => reject(new Error('Kein Knoten hat innerhalb von 30s geantwortet')),
                30000
            );

            const originalHandler = onPeerMessage;
            onPeerMessage = (peerId, msg) => {
                if (msg.type === 'compute_result' && msg.task_id === taskId) {
                    clearTimeout(timeout);
                    onPeerMessage = originalHandler;
                    resolve({ result: msg.result, from: peerId });
                }
                if (originalHandler) originalHandler(peerId, msg);
            };

            broadcast({ type: 'compute_request', task_id: taskId, task });
        });
    }

    // Privates Teilen aktivieren oder deaktivieren
    function setPrivateSharing(enabled) {
        canSharePrivate = enabled;
        log(`Privates Teilen: ${enabled ? 'aktiviert' : 'deaktiviert'}`);
    }

    function getPrivateSharing() {
        return canSharePrivate;
    }

    // Veraltete Funktion — Abwärtskompatibilität
    async function requestCompute(task) {
        return requestComputePublic(task);
    }

    function getStats() {
        const connected = [...peers.values()].filter(p => p.state === 'connected');
        const withCompute = connected.filter(p => p.capabilities?.includes('compute'));
        return {
            my_id: myId,
            total_connected: connected.length,
            compute_nodes: withCompute.length,
            peers: [...peers.entries()].map(([id, p]) => ({
                id,
                state: p.state,
                capabilities: p.capabilities || []
            }))
        };
    }

    // Eigene Capabilities nachträglich ändern (z.B. wenn Modell geladen wurde)
    function updateCapabilities(newCaps) {
        capabilities = newCaps;
        // Signaling-Server informieren
        if (myId) heartbeat().catch(() => {});
        // Allen verbundenen Peers sofort mitteilen
        broadcast({ type: 'hello', capabilities, node_id: myId });
        notifyUpdate();
    }

    // --- Internes Polling & Signaling ---

    async function poll() {
        if (!myId) return;

        try {
            // 1. Neue Peers entdecken + Capabilities bekannter Peers aktualisieren
            const peersRes = await signal('peers', null, `peer_id=${myId}`);
            if (peersRes.peers) {
                let capsChanged = false;
                for (const peer of peersRes.peers) {
                    const existing = peers.get(peer.id);
                    if (existing) {
                        // Capabilities aus Signaling aktualisieren (Fallback falls P2P-hello verloren ging)
                        const newCaps = peer.capabilities || [];
                        if (JSON.stringify(existing.capabilities) !== JSON.stringify(newCaps)) {
                            existing.capabilities = newCaps;
                            capsChanged = true;
                        }
                    } else if (!pendingOffers.has(peer.id) && peers.size < MAX_PEERS) {
                        await connectToPeer(peer.id, peer.capabilities || []);
                    }
                }
                if (capsChanged) notifyUpdate();
            }

            // 2. Eigene Signaling-Nachrichten abholen
            const msgs = await signal('poll', { peer_id: myId });

            // Offers verarbeiten (jemand will sich mit uns verbinden)
            for (const offer of msgs.offers || []) {
                await handleOffer(offer.from, offer.sdp);
            }

            // Answers verarbeiten (unsere Offer wurde angenommen)
            for (const answer of msgs.answers || []) {
                await handleAnswer(answer.from, answer.sdp);
            }

            // ICE-Kandidaten verarbeiten
            for (const ice of msgs.ice || []) {
                await handleIce(ice.from, ice.candidate);
            }

        } catch (e) {
            // Netzwerkfehler beim Polling — still ignorieren
        }
    }

    async function heartbeat() {
        if (!myId) return;
        try {
            await signal('heartbeat', { peer_id: myId, capabilities });
        } catch (e) {}
    }

    // --- WebRTC Verbindungsaufbau ---

    async function connectToPeer(peerId, peerCapabilities) {
        if (peers.has(peerId) || pendingOffers.has(peerId)) return;
        pendingOffers.add(peerId);

        log(`Verbinde mit Knoten ${peerId.slice(0,8)}...`);

        const conn    = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        const channel = conn.createDataChannel('ilija', { ordered: true });

        setupChannel(channel, peerId, peerCapabilities);
        setupConnection(conn, peerId);

        peers.set(peerId, { conn, channel, state: 'connecting', capabilities: peerCapabilities });

        // ICE-Kandidaten sammeln und senden
        conn.onicecandidate = async (e) => {
            if (e.candidate) {
                await signal('ice', {
                    from: myId, to: peerId,
                    candidate: JSON.stringify(e.candidate)
                });
            }
        };

        // Offer erstellen und senden
        const offer = await conn.createOffer();
        await conn.setLocalDescription(offer);
        await signal('offer', { from: myId, to: peerId, sdp: JSON.stringify(offer) });
    }

    async function handleOffer(fromId, sdpJson) {
        const existing = peers.get(fromId);
        if (existing) {
            // Glare: beide haben gleichzeitig ein Offer gesendet.
            // "Perfect Negotiation": niedrigere ID ist "polite" und akzeptiert.
            const polite = myId < fromId;
            if (!polite) return; // Impolite: eigenes Offer hat Vorrang
            // Polite: Event-Handler zuerst entfernen, damit onclose den neuen
            // Map-Eintrag nicht asynchron löscht, dann alte Connection schließen
            if (existing.channel) {
                existing.channel.onclose   = null;
                existing.channel.onopen    = null;
                existing.channel.onmessage = null;
            }
            existing.conn.onconnectionstatechange = null;
            try { existing.conn.close(); } catch(e) {}
            peers.delete(fromId);
            pendingOffers.delete(fromId);
        }

        log(`Verbindungsanfrage von Knoten ${fromId.slice(0,8)}`);

        const conn = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        peers.set(fromId, { conn, channel: null, state: 'connecting', capabilities: [] });

        // DataChannel vom Initiator empfangen
        conn.ondatachannel = (e) => {
            const channel = e.channel;
            const p = peers.get(fromId);
            if (p) p.channel = channel;
            setupChannel(channel, fromId, []);
        };

        setupConnection(conn, fromId);

        conn.onicecandidate = async (e) => {
            if (e.candidate) {
                await signal('ice', {
                    from: myId, to: fromId,
                    candidate: JSON.stringify(e.candidate)
                });
            }
        };

        const offer = JSON.parse(sdpJson);
        await conn.setRemoteDescription(new RTCSessionDescription(offer));
        const answer = await conn.createAnswer();
        await conn.setLocalDescription(answer);
        await signal('answer', { from: myId, to: fromId, sdp: JSON.stringify(answer) });
    }

    async function handleAnswer(fromId, sdpJson) {
        const p = peers.get(fromId);
        if (!p) return;
        const answer = JSON.parse(sdpJson);
        try {
            await p.conn.setRemoteDescription(new RTCSessionDescription(answer));
        } catch(e) {}
        pendingOffers.delete(fromId);
    }

    async function handleIce(fromId, candidateJson) {
        const p = peers.get(fromId);
        if (!p?.conn) return;
        try {
            const candidate = JSON.parse(candidateJson);
            await p.conn.addIceCandidate(new RTCIceCandidate(candidate));
        } catch(e) {}
    }

    // --- P2P Relay-Signaling (Bob als blinder Postbote) ---

    // Alice: Verbindung zu Charlie über Bob initiieren (ohne Signaling-Server)
    async function initiateRelayConnection(targetPeerId, targetCapabilities, relayPeerId) {
        if (peers.has(targetPeerId) || pendingOffers.has(targetPeerId)) return;
        pendingOffers.add(targetPeerId);

        log(`[Relay] Verbinde mit ${targetPeerId.slice(0,8)} über ${relayPeerId.slice(0,8)}`);

        const conn    = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        const channel = conn.createDataChannel('ilija', { ordered: true });

        setupChannel(channel, targetPeerId, targetCapabilities);
        setupConnection(conn, targetPeerId);
        peers.set(targetPeerId, { conn, channel, state: 'connecting', capabilities: targetCapabilities });

        conn.onicecandidate = (e) => {
            if (e.candidate) {
                sendToPeer(relayPeerId, {
                    type: 'relay_ice', target: targetPeerId, from: myId,
                    candidate: JSON.stringify(e.candidate)
                });
            }
        };

        const offer = await conn.createOffer();
        await conn.setLocalDescription(offer);
        sendToPeer(relayPeerId, {
            type: 'relay_sdp', target: targetPeerId, from: myId,
            sdp: JSON.stringify(offer), sdp_type: 'offer'
        });
    }

    // Charlie/Alice: empfangenes SDP verarbeiten (Offer → Answer zurückschicken)
    async function handleRelayedSdp(fromId, sdpJson, sdpType, relayPeerId) {
        if (sdpType === 'offer') {
            if (peers.has(fromId)) return;
            log(`[Relay] Offer von ${fromId.slice(0,8)} via ${relayPeerId.slice(0,8)}`);

            const conn = new RTCPeerConnection({ iceServers: ICE_SERVERS });
            peers.set(fromId, { conn, channel: null, state: 'connecting', capabilities: [] });

            conn.ondatachannel = (e) => {
                const p = peers.get(fromId);
                if (p) p.channel = e.channel;
                setupChannel(e.channel, fromId, []);
            };
            setupConnection(conn, fromId);

            conn.onicecandidate = (e) => {
                if (e.candidate) {
                    sendToPeer(relayPeerId, {
                        type: 'relay_ice', target: fromId, from: myId,
                        candidate: JSON.stringify(e.candidate)
                    });
                }
            };

            await conn.setRemoteDescription(new RTCSessionDescription(JSON.parse(sdpJson)));
            const answer = await conn.createAnswer();
            await conn.setLocalDescription(answer);
            sendToPeer(relayPeerId, {
                type: 'relay_sdp', target: fromId, from: myId,
                sdp: JSON.stringify(answer), sdp_type: 'answer'
            });

        } else if (sdpType === 'answer') {
            const p = peers.get(fromId);
            if (!p) return;
            await p.conn.setRemoteDescription(new RTCSessionDescription(JSON.parse(sdpJson)));
            pendingOffers.delete(fromId);
        }
    }

    // ICE-Kandidaten aus Relay verarbeiten
    async function handleRelayedIce(fromId, candidateJson) {
        const p = peers.get(fromId);
        if (!p?.conn) return;
        try { await p.conn.addIceCandidate(new RTCIceCandidate(JSON.parse(candidateJson))); } catch(e) {}
    }

    function setupChannel(channel, peerId, caps) {
        channel.onopen = () => {
            const p = peers.get(peerId);
            if (p) { p.state = 'connected'; p.capabilities = caps; }
            pendingOffers.delete(peerId);
            log(`✅ Verbunden mit Knoten ${peerId.slice(0,8)}`);
            notifyUpdate();

            // Capabilities austauschen
            channel.send(JSON.stringify({ type: 'hello', capabilities, node_id: myId }));

            // PEX: bekannte Peers teilen → dezentrale Entdeckung ohne Signaling-Server
            const knownPeers = [...peers.entries()]
                .filter(([id, p]) => id !== peerId && p.state === 'connected')
                .map(([id, p]) => ({ id, capabilities: p.capabilities || [] }));
            if (knownPeers.length > 0) {
                channel.send(JSON.stringify({ type: 'pex_share', peers: knownPeers }));
            }
        };

        channel.onclose = () => {
            peers.delete(peerId);
            pendingOffers.delete(peerId);
            log(`Knoten ${peerId.slice(0,8)} hat das Netz verlassen`);
            notifyUpdate();
        };

        channel.onmessage = (e) => {
            try {
                const msg = JSON.parse(e.data);

                // Capabilities-Austausch
                if (msg.type === 'hello') {
                    const p = peers.get(peerId);
                    if (p) p.capabilities = msg.capabilities || [];
                    notifyUpdate();
                    return;
                }

                // PEX: neue Peers aus der Nachbarschaft entdecken → Relay-Signaling über Bob
                if (msg.type === 'pex_share') {
                    for (const peer of msg.peers || []) {
                        if (!peers.has(peer.id) && !pendingOffers.has(peer.id) && peers.size < MAX_PEERS) {
                            initiateRelayConnection(peer.id, peer.capabilities || [], peerId).catch(() => {});
                        }
                    }
                    return;
                }

                // Relay-Routing & Empfang: SDP/ICE über bestehende P2P-Verbindungen weiterleiten
                if (msg.type === 'relay_sdp' || msg.type === 'relay_ice') {
                    if (msg.target === myId) {
                        // Ich bin das Ziel — verarbeiten
                        if (msg.type === 'relay_sdp') {
                            handleRelayedSdp(msg.from, msg.sdp, msg.sdp_type, peerId).catch(() => {});
                        } else {
                            handleRelayedIce(msg.from, msg.candidate).catch(() => {});
                        }
                    } else {
                        // Ich bin Zwischenknoten — blind weiterleiten (Bob als Postbote)
                        const dest = peers.get(msg.target);
                        if (dest?.channel?.readyState === 'open') {
                            dest.channel.send(e.data);
                        }
                    }
                    return;
                }

                // Compute-Anfrage: kann ich helfen?
                if (msg.type === 'compute_request') {
                    handleComputeRequest(peerId, msg);
                    return;
                }

                if (onPeerMessage) onPeerMessage(peerId, msg);
            } catch(e) {}
        };
    }

    function setupConnection(conn, peerId) {
        conn.onconnectionstatechange = () => {
            if (conn.connectionState === 'failed' || conn.connectionState === 'disconnected') {
                peers.delete(peerId);
                pendingOffers.delete(peerId);
                notifyUpdate();
            }
        };
    }

    // Compute-Anfrage von einem anderen Knoten bearbeiten
    async function handleComputeRequest(fromPeerId, msg) {
        // Nur antworten wenn wir selbst ein Modell geladen haben
        if (!capabilities.includes('compute')) return;

        // Aufgabe an die lokale KI weitergeben (wird von außen gesetzt)
        if (IlijaNetwork.onComputeRequest) {
            try {
                const result = await IlijaNetwork.onComputeRequest(msg.task);
                sendToPeer(fromPeerId, {
                    type: 'compute_result',
                    task_id: msg.task_id,
                    result
                });
            } catch(e) {}
        }
    }

    // --- Signaling Helper ---

    async function signal(action, body = null, queryExtra = '') {
        const url = `${SIGNALING_URL}?action=${action}${queryExtra ? '&' + queryExtra : ''}`;
        const opts = body
            ? { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) }
            : { method: 'GET' };
        const res = await fetch(url, opts);
        return res.json();
    }

    function log(msg) {
        console.log(`[Ilija Network] ${msg}`);
    }

    function notifyUpdate() {
        if (onNetworkUpdate) onNetworkUpdate(getStats());
    }

    // Öffentliche Exports
    return {
        join,
        leave,
        broadcast,
        sendToPeer,
        requestCompute,
        requestComputePublic,
        requestComputePrivate,
        setPrivateSharing,
        getPrivateSharing,
        getStats,
        updateCapabilities,
        TASK_TYPE,
        onComputeRequest: null
    };

})();

export default IlijaNetwork;
