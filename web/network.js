// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * Ilija Network — WebRTC P2P Mesh
 *
 * Jeder Browser der Ilija öffnet wird automatisch ein anonymer Knoten.
 * Knoten verbinden sich selbst, ohne dass der Nutzer etwas tun muss.
 * Nach dem Verbindungsaufbau läuft alles direkt P2P — der Server sieht nichts.
 *
 * Identität und Echtheit von Nachrichten hängen an einem Schlüsselpaar,
 * nicht am Signaling-Server (siehe identity.js). Der Server vermittelt nur
 * noch — er kann Nachrichten zurückhalten, aber keine erfinden oder ändern.
 */

import * as Ident from './identity.js?v=20260802b';
import { transportBus, bauNachricht } from './transport.js';

const IlijaNetwork = (() => {

    // --- Konfiguration ---
    const BOOTSTRAP_PRIMARY  = 'signaling.php';   // eigener Server (relativ)
    const BOOTSTRAP_CACHE_KEY = 'ilija_bootstrap_cache';
    const FAILOVER_TIMEOUT   = 5000;  // ms pro Verbindungsversuch

    // Wird dynamisch zum ersten antwortenden Server gesetzt
    let SIGNALING_URL = BOOTSTRAP_PRIMARY;

    const POLL_INTERVAL      = 3000;
    const HEARTBEAT_INTERVAL = 10000;

    // Adaptive Peer-Grenze: Mobilgeräte schonen Akku/RAM, Desktops und
    // Genesis-Sticks übernehmen mehr Weiterleitungslast im Mesh.
    const _mobil = /Mobi|Android|iPhone|iPad|iPod/i.test(navigator.userAgent);
    const _touch = navigator.maxTouchPoints > 1 && window.innerWidth < 1024;
    const MAX_PEERS = (() => {
        if (_mobil || _touch)           return  8;   // Smartphone / Tablet
        if (navigator.hardwareConcurrency >= 8) return 32;  // Desktop / Stick / Pi
        return 16;                                           // schwächerer Desktop
    })();

    // STUN reicht fuer die meisten Verbindungen, aber NICHT fuer alle —
    // ca. 8-10% aller WebRTC-Verbindungen brauchen zwingend einen TURN-
    // Server, z.B. bei Mobilfunk-NAT ("Carrier-Grade NAT") oder
    // restriktiven Firewalls. Ohne TURN bleiben genau diese Verbindungen
    // bei "verbindet..." haengen, ohne Fehlermeldung — schwer zu
    // diagnostizieren, wenn man es nicht weiss.
    //
    // TODO: eigene kostenlose TURN-Zugangsdaten eintragen (dauert ein
    // paar Minuten, keine Kreditkarte noetig):
    //   https://www.metered.ca/tools/openrelay/
    // Dort ein Konto anlegen, "Open Relay" TURN-Zugangsdaten kopieren,
    // unten bei TURN_USERNAME / TURN_CREDENTIAL eintragen.
    const TURN_USERNAME   = '';  // <- hier eintragen
    const TURN_CREDENTIAL = '';  // <- hier eintragen

    const ICE_SERVERS = [
        { urls: 'stun:stun.l.google.com:19302' },
        { urls: 'stun:stun1.l.google.com:19302' },
        ...(TURN_USERNAME ? [
            { urls: 'turn:standard.relay.metered.ca:80', username: TURN_USERNAME, credential: TURN_CREDENTIAL },
            { urls: 'turn:standard.relay.metered.ca:443', username: TURN_USERNAME, credential: TURN_CREDENTIAL },
            { urls: 'turn:standard.relay.metered.ca:443?transport=tcp', username: TURN_USERNAME, credential: TURN_CREDENTIAL },
        ] : [])
    ];

    if (!TURN_USERNAME) {
        console.warn('[Ilija Network] Kein TURN-Server konfiguriert — ' +
            'Verbindungen ueber Mobilfunk oder restriktive Netzwerke ' +
            'koennen fehlschlagen. Siehe Kommentar bei ICE_SERVERS.');
    }

    // --- Aufgaben-Typen ---
    // PUBLIC:  unkritisch — Web-Suche, Übersetzung, öffentliche Zusammenfassungen
    //          → darf automatisch an andere Knoten delegiert werden
    // PRIVATE: Gesprächsinhalte des Nutzers
    //          → bleibt lokal, außer Nutzer hat explizit Opt-in erteilt
    const TASK_TYPE = { PUBLIC: 'public', PRIVATE: 'private' };

    // --- Zustand ---
    let myId              = null;
    let sitzung           = '';          // Sitzungsgeheimnis vom Signaling-Server
    let peers             = new Map();   // peer_id → { conn, channel, state }
    let capabilities      = [];
    let myNickname        = '';  // im Browser gespeichert, wird im hello mitgeschickt
    let canSharePrivate   = false;       // Standard: Gesprächsinhalte NICHT teilen
    let onPeerMessage     = null;
    let onChatMessage     = null;
    let onNetworkUpdate   = null;
    let pollTimer         = null;
    let heartbeatTimer    = null;
    let pendingOffers     = new Set();
    let knownPeerIds      = new Set();  // ueberlebt Verbindungsabbrueche — fuer die Rueckfallebene noetig
    const knownPeerCapabilities = new Map();  // peerId → capabilities[] — auch wenn WebRTC-Eintrag weg
    // Nicknames getrennt von der peers-Map halten: ein Name, der einmal
    // bekannt ist, soll einen WebRTC-Abbruch ueberleben und auch fuer
    // Peers gelten, die nur ueber die Relay-Ebene erreichbar sind.
    const knownPeerNicknames = new Map();  // peerId → nickname
    // Zeitpunkt des letzten Lebenszeichens je Peer. Ohne das wuerde
    // knownPeerIds monoton wachsen und laengst offline gegangene Knoten
    // weiter als "verbunden" zaehlen.
    const knownPeerLastSeen = new Map();   // peerId → Date.now()
    // Grosszuegiger als das Server-Timeout (60s + bis zu 15s Cleanup-Cooldown),
    // damit ein Peer nicht verschwindet, nur weil ein poll() mal ausfaellt.
    const PEER_STALE_MS = 90000;

    // Fehlschlag-Zaehler je externer Signaling-Server — nach SERVER_MAX_FAILURES
    // aufeinanderfolgenden Ausfaellen wird der Server aus dem Cache entfernt.
    const serverFailures     = new Map();  // sigUrl → consecutive failure count
    const SERVER_MAX_FAILURES = 10;

    // Deduplication: verhindert Doppelnachrichten wenn eine Nachricht
    // sowohl via WebRTC als auch via Relay ankommt (Belt-and-Suspenders-
    // Zustellung). Beschraenkt auf 500 Eintraege damit der Speicher nicht
    // unbegrenzt waechst.
    const seenMsgIds = new Set();
    // Grosszuegig bemessen, weil dieselbe Nachricht seit dem Mesh-Weiterreichen
    // aus mehreren Richtungen eintrifft. Ist der Speicher zu klein, faellt eine
    // alte Kennung heraus, waehrend noch Kopien unterwegs sind — die Nachricht
    // gaelte dann als neu und liefe erneut durchs Netz.
    const SEEN_MAX = 5000;
    function seenOrAdd(msgId) {
        if (!msgId) return false;
        if (seenMsgIds.has(msgId)) return true;
        if (seenMsgIds.size >= SEEN_MAX) {
            // Aelteste Kennungen zuerst entfernen (Set behaelt Einfuegereihenfolge)
            const weg = seenMsgIds.size - SEEN_MAX + 1;
            let i = 0;
            for (const alt of seenMsgIds) {
                seenMsgIds.delete(alt);
                if (++i >= weg) break;
            }
        }
        seenMsgIds.add(msgId);
        return false;
    }

    // Einen Serverausfall registrieren. Nach SERVER_MAX_FAILURES aufeinanderfolgenden
    // Fehlern wird der Server aus externalPeerIds und dem Bootstrap-Cache entfernt
    // — verhindert, dass tote URLs im Cache auf ewig Fehlermeldungen erzeugen.
    function noteServerFailure(sigUrl) {
        const n = (serverFailures.get(sigUrl) || 0) + 1;
        serverFailures.set(sigUrl, n);
        if (n >= SERVER_MAX_FAILURES) {
            externalPeerIds.delete(sigUrl);
            serverFailures.delete(sigUrl);
            try {
                const cached = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
                localStorage.setItem(BOOTSTRAP_CACHE_KEY,
                    JSON.stringify(cached.filter(u => u !== sigUrl)));
            } catch(e) {}
            log(`Server ${sigUrl} nach ${SERVER_MAX_FAILURES} Fehlern aus Cache entfernt.`);
        }
    }

    // Registriert eine Peer-ID bei JEDEM Kontakt, unabhaengig davon ob die
    // WebRTC-Verbindung gerade steht — verhindert, dass knownPeerIds beim
    // Senden leer ist, weil ein Peer zwar ueber offers/answers/ice bekannt
    // ist, aber noch keinen poll()-Zyklus ausgeloest hat.
    // Zulaessige Peer-IDs. Erlaubt sind alle real vorkommenden Formen:
    //   32 Hex-Zeichen        Browser-Knoten (Fingerabdruck, identity.js)
    //   node-<8 Hex>          owlp2d.py
    //   node-mt-… node-sb-…   Meshtastic-/Schmalband-Bruecke
    //   node-ab-… node-gw-…   Audio-Bruecke, Gateway
    //
    // Der Zweck ist nicht Echtheit — die belegt die Signatur — sondern
    // Unschaedlichkeit: Eine ID wandert durch Datenattribute im DOM, durch
    // Log-Zeilen und durch URLs. Ohne diese Pruefung genuegte ein einziger
    // unauthentifizierter POST an signaling.php (?action=heartbeat), um jedem
    // Besucher eine ID wie `"><img src=x onerror=…>` unterzuschieben.
    const ID_MUSTER = /^[A-Za-z0-9_-]{1,64}$/;

    function istGueltigePeerId(peerId) {
        return typeof peerId === 'string' && ID_MUSTER.test(peerId);
    }

    function registerKnownPeer(peerId) {
        if (!peerId || peerId === myId) return false;
        if (!istGueltigePeerId(peerId)) {
            console.warn('[Ilija Network] Peer-ID mit unzulaessigen Zeichen verworfen:',
                          String(peerId).slice(0, 40));
            return false;
        }
        knownPeerIds.add(peerId);
        knownPeerLastSeen.set(peerId, Date.now());
        return true;
    }

    // Nickname aus einer beliebigen Quelle uebernehmen (hello, Signaling,
    // Chat-Nachricht). Gibt true zurueck, wenn sich etwas geaendert hat —
    // dann lohnt ein notifyUpdate().
    function learnNickname(peerId, rawName) {
        if (!peerId || peerId === myId) return false;
        if (typeof rawName !== 'string') return false;
        const name = rawName.trim().slice(0, 20);
        // Interne Marker des Chat-Widgets sind keine Personennamen.
        if (!name || name.startsWith('[')) return false;
        if (knownPeerNicknames.get(peerId) === name) return false;
        knownPeerNicknames.set(peerId, name);
        return true;
    }

    // Zaehlt verworfene Faelschungsversuche — auffaellig, wenn das oefter
    // vorkommt: Dann manipuliert jemand auf dem Weg.
    let verworfeneNachrichten = 0;

    /**
     * Prueft eine eingehende Chat-Nachricht.
     *
     * Entscheidend ist, dass diese Pruefung hier stattfindet und nicht auf
     * dem Server: Die Signatur belegt die Herkunft unabhaengig davon, welchen
     * Weg die Nachricht genommen hat. Ob sie ueber den Signaling-Server, ueber
     * einen Nachbarknoten oder spaeter ueber Funk kam, spielt keine Rolle.
     *
     * @returns {boolean} false, wenn die Nachricht verworfen werden soll
     */
    function nachrichtAnnehmen(msg, istSchmalband = false) {
        // "schmalband" ist eine Aussage des TRANSPORTS, nicht des Absenders.
        // Sie darf deshalb nur aus dem zweiten Argument stammen und niemals
        // aus dem Nachrichteninhalt.
        //
        // Bis 08/2026 las diese Funktion msg.schmalband direkt aus dem
        // empfangenen JSON. Da das Feld beim Parsen fremder Nachrichten
        // nirgends entfernt wurde, konnte jeder Absender die Signaturpruefung
        // mit einem einzigen Feld abschalten und beliebige Absender-IDs
        // faelschen — auch auf dem Notfall-Kanal. Der Wert wird hier
        // ueberschrieben, damit ein mitgeschickter nie durchkommt.
        // Echte Schmalband-Nachrichten (LoRa/Funk) kommen ohne Signatur an —
        // das Protokoll hat keinen Platz dafuer (Nachtrag E, §E.2.1).
        // Sie werden akzeptiert aber als ungeprüft markiert.
        if (istSchmalband) {
            msg.schmalband  = true;
            msg.verifiziert = false;
            // Den Herkunftsvermerk (§3.1) auf die Nachricht schreiben, damit er
            // erhalten bleibt, wenn sie dieses Fenster wieder verlaesst — etwa
            // ueber den v1<->v2-Gateway ins native Netz. Der Umschlag, aus dem
            // wir 'istSchmalband' haben, existiert dort nicht mehr.
            msg.link = 'narrowband';
            return true;
        }
        // Ab hier gilt: Die Signaturpruefung LAEUFT. Nichts aus der Nachricht
        // darf sie noch abkuerzen.
        msg.schmalband = false;

        const status = Ident.pruefeNachricht(msg);
        if (status === 'ungueltig') {
            verworfeneNachrichten++;
            console.warn('[Ilija Network] Nachricht mit ungueltiger Signatur verworfen — ' +
                'angeblich von', String(msg?.from).slice(0, 8),
                '(bisher verworfen:', verworfeneNachrichten + ')');
            return false;
        }
        // Der Empfaenger soll den Unterschied sehen koennen: geprueft oder
        // nur behauptet. Unsignierte Nachrichten stammen von aelteren Knoten
        // — ODER von einer Funkstrecke, in die keine Signatur passt.
        msg.verifiziert = (status === 'gueltig');

        // Anzeigehinweis aus dem Umschlag (§3.1). Er steht BEWUSST hier, nach
        // der Pruefung: Zu diesem Zeitpunkt ist die Sicherheitsentscheidung
        // laengst gefallen, das Feld kann sie nicht mehr beeinflussen. Genau
        // daran ist die Luecke von 08/2026 gescheitert — damals entschied ein
        // Feld aus der Nachricht darueber, OB geprueft wird.
        //
        // Was es bewirkt: Eine unsignierte Funknachricht wird als "[LoRa] —
        // offener Kanal, keine Signatur moeglich" angezeigt statt als
        // "ungeprueft — Herkunft nicht ueberpruefbar". Beides heisst
        // unbestaetigt; der Vermerk erklaert nur, warum.
        if (!msg.verifiziert && msg.link === 'narrowband') {
            msg.schmalband = true;
        }

        if (status === 'gueltig') {
            // In die Kette des Absenders einordnen. Das deckt auf, was die
            // Signatur allein nicht zeigt: ob unterwegs etwas fehlt. Eine
            // gefaelschte Nachricht wird abgewiesen — eine unterschlagene
            // faellt sonst niemandem auf.
            const platz = Ident.ketteEintragen(msg);
            msg.kette = platz.position;

            if (platz.position === 'bruch') {
                // Zwei verschiedene Nachrichten unter derselben Nummer, oder
                // ein Vorgaenger, der nicht passt. Beides ist nicht durch
                // Uebertragungsfehler erklaerbar.
                console.warn('[Ilija Network] Kettenbruch bei',
                    String(msg.from).slice(0, 8), '— Nachricht verworfen.');
                verworfeneNachrichten++;
                return false;
            }
            if (platz.position === 'doppelt') return false;  // schon gehabt
            if (platz.fehlen?.length) {
                console.warn('[Ilija Network] Von', String(msg.from).slice(0, 8),
                    'fehlen Nachrichten:', platz.fehlen.join(', '));
            }
        }
        return true;
    }

    // Entfernt Knoten, von denen es seit PEER_STALE_MS kein Lebenszeichen
    // mehr gab und zu denen auch kein offener WebRTC-Kanal besteht.
    function pruneStalePeers() {
        const now = Date.now();
        let removed = false;
        for (const id of [...knownPeerIds]) {
            if (peers.get(id)?.state === 'connected') continue;  // lebt nachweislich
            const seen = knownPeerLastSeen.get(id);
            if (seen === undefined || now - seen > PEER_STALE_MS) {
                knownPeerIds.delete(id);
                knownPeerLastSeen.delete(id);
                knownPeerCapabilities.delete(id);
                knownPeerNicknames.delete(id);
                removed = true;
            }
        }
        return removed;
    }

    // --- Öffentliche API ---

    async function join(caps = [], onMessage = null, onUpdate = null, onChatHandler = null) {
        // relay_plain_only signalisiert Peers dass wir kein crypto.subtle haben
        // (HTTP-Kontext wie http://192.168.x.x) und nur Plaintext-Relay koennen.
        capabilities    = canEncrypt ? caps : [...caps, 'relay_plain_only'];
        onPeerMessage   = onMessage;
        onNetworkUpdate = onUpdate;
        onChatMessage   = onChatHandler;
        myNickname      = localStorage.getItem('ilija_nickname') || '';

        // Kandidaten: eigener Server zuerst, dann gecachte externe Server als Fallback
        const candidates = [BOOTSTRAP_PRIMARY];
        try {
            const cached = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
            for (const url of cached) {
                if (!candidates.includes(url)) candidates.push(url);
            }
        } catch(e) {}

        // Die eigene ID ist der Fingerabdruck des oeffentlichen Schluessels.
        // Sie laesst sich damit nicht mehr frei waehlen: Frueher wuenschte
        // sich der Client eine Zufallszahl und der Server nickte sie ab —
        // wer wusste, welche ID jemand fuehrt, konnte sie nach dessen
        // Abmeldung uebernehmen und trat fuer alle als diese Person auf.
        await Ident.initialisiereIdentitaet();
        const ident = Ident.identitaet();
        const preferredId = ident.id;
        if (ident.neu) log('Neue Schluessel-Identitaet erzeugt.');

        // Kaskadierend registrieren — erster erreichbarer Server wird aktiver Signaling-Server
        let registered = false;
        for (const serverUrl of candidates) {
            try {
                log(`Versuche Bootstrap-Server: ${serverUrl}`);
                const nachweis = Ident.registrierungsNachweis();
                const res = await signalTo(serverUrl, 'register', {
                    capabilities, preferred_id: preferredId, nickname: myNickname,
                    // Der Nachweis belegt, dass wir den privaten Schluessel zu
                    // dieser ID besitzen. Server, die ihn pruefen koennen,
                    // weisen fremde Anmeldungen damit ab.
                    pubkey: nachweis.pubkey, reg_ts: nachweis.ts, reg_sig: nachweis.sig,
                });
                if (res?.peer_id) {
                    if (res.peer_id !== preferredId) {
                        // Der Server hat uns eine andere ID zugeteilt, als der
                        // Schluessel ergibt. Damit waeren unsere Signaturen fuer
                        // alle anderen ungueltig — dieser Server ist unbrauchbar.
                        log(`Server ${serverUrl} vergibt abweichende ID (${res.peer_id} statt ${preferredId}) — uebersprungen.`);
                        continue;
                    }
                    myId = res.peer_id;
                    SIGNALING_URL = serverUrl;
                    // Sitzungsgeheimnis: belegt bei jedem poll/heartbeat, dass
                    // wir dieser Knoten sind. Ohne das konnte jeder, der eine
                    // Peer-ID kannte — und die gibt ?action=peers heraus —
                    // fremde Warteschlangen abrufen UND leeren: Zustellung
                    // zuverlaessig verhindern, ohne dass es auffaellt.
                    // Aeltere Server schicken kein Feld; dann bleibt es leer
                    // und alles laeuft wie bisher.
                    sitzung = res.session || '';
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
        await loadNearby();

        for (const sigUrl of externalSignalingServers) {
            registerAtExternal(sigUrl).catch(() => {});
        }

        // Transport-Bus anbinden: alle registrierten Nicht-HTTP-Transports
        // speisen ihre Nachrichten in dieselbe Pipeline wie der HTTP-Relay.
        transportBus.onNachricht(verarbeiteTransportNachricht);

        pollTimer      = setInterval(poll, POLL_INTERVAL);
        heartbeatTimer = setInterval(heartbeat, HEARTBEAT_INTERVAL);
        window.addEventListener('beforeunload', leave);
        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) poll();
        });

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

    // Entdeckt andere OWLP-Sticks im selben lokalen Netz via UDP-Broadcast-Discovery.
    // Der Signaling-Server sammelt Broadcasts und gibt sie über ?action=nearby zurück.
    // Neu entdeckte Sticks werden sofort als externe Server registriert — ohne
    // manuelle IP-Konfiguration.
    let _nearbyLastCheck = 0;
    async function loadNearby() {
        try {
            const res  = await signal('nearby', null);
            const urls = (res.urls || []).filter(url => url !== SIGNALING_URL);
            if (urls.length === 0) return;
            log(`Lokale Nachbar-Sticks entdeckt: ${urls.join(', ')}`);
            // In Bootstrap-Cache mergen damit sie beim nächsten Start sofort bekannt sind
            const cached = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
            const merged = [...new Set([...cached, ...urls])];
            localStorage.setItem(BOOTSTRAP_CACHE_KEY, JSON.stringify(merged));
            // Sofort registrieren (falls noch nicht bekannt)
            for (const url of urls) {
                if (!externalPeerIds.has(url)) {
                    registerAtExternal(url).catch(() => {});
                }
            }
        } catch(e) {}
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

    /**
     * Sitzungsgeheimnisse fremder Server: sigUrl -> session.
     *
     * Ohne sie weist ein fremder Server jeden Herzschlag UND jedes Abholen
     * ab ("Sitzung ungueltig") — `sitzung_ok()` verlangt das Geheimnis,
     * sobald eines hinterlegt ist, und `register` hinterlegt immer eines.
     *
     * Die Folge war schwerwiegend und lange unsichtbar: Ein Knoten, der bei
     * einem fremden Server nur Gast ist, konnte dort sein Postfach NIE
     * leeren. Nachrichten, ECDH-Schluessel und WebRTC-Handschlaege, die dort
     * fuer ihn lagen, hat er nie gesehen. Zugestellt wurde nur, was zufaellig
     * auch auf seinem EIGENEN Server landete.
     *
     * Gefunden am 13.08.2026, als Melanies Handy (auf innobytix) einen Laptop
     * erreichen sollte, der auf localhost haengt und bei innobytix nur Gast
     * ist. Gemessen gegen den Live-Server:
     *   heartbeat ohne session -> {"ok":false,"error":"Sitzung ungueltig"}
     *   poll      ohne session -> dito, alle Listen leer
     */
    const externalSessions = new Map();

    async function registerAtExternal(sigUrl) {
        try {
            // Mit Schluesselnachweis anmelden — sonst vergaebe der fremde
            // Server eine zufaellige ID, und Nachrichten an unsere eigentliche
            // Identitaet landeten dort in einem Postfach, das wir nie abholen.
            const nachweis = Ident.registrierungsNachweis();
            const res = await fetch(`${sigUrl}?action=register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    capabilities, nickname: myNickname,
                    pubkey: nachweis.pubkey, reg_ts: nachweis.ts, reg_sig: nachweis.sig,
                })
            });
            const data = await res.json();
            if (data.ok && data.peer_id) {
                if (data.peer_id !== myId) {
                    // Der Server leitet die ID nicht aus dem Schluessel ab.
                    // Ihn zu nutzen brächte nichts: Was dort für uns ankommt,
                    // träfe eine andere Identität als die, unter der wir
                    // signieren.
                    log(`${new URL(sigUrl).hostname} vergibt abweichende ID — nicht verwendet.`);
                    return;
                }
                serverFailures.delete(sigUrl);  // Erfolg: Zähler zurücksetzen
                externalPeerIds.set(sigUrl, data.peer_id);
                externalSessions.set(sigUrl, data.session || '');
                log(`Auch registriert bei: ${new URL(sigUrl).hostname}`);
                // Peers von diesem externen Server ebenfalls entdecken
                pollExternal(sigUrl);
            } else {
                // Eine abgelehnte Anmeldung MUSS sichtbar sein.
                //
                // Bis 08.08.2026 endete die Funktion hier ohne jede Spur: kein
                // Log, kein Fehlerzaehler. Antwortete ein Server mit
                // {"ok":false} — etwa "Anmeldenachweis ungueltig" —, wurde er
                // stillschweigend nie wieder benutzt. Der Knoten lief weiter,
                // wirkte gesund, war aber von diesem Server abgeschnitten.
                //
                // Aufgefallen im Livetest am 08.08.2026: Ein Knoten auf dem
                // lokalen Server verlor nach einem Neuladen die Verbindung zur
                // Live-Instanz. In der Konsole stand nichts — weder ein Fehler
                // noch die sonst uebliche Zeile "Auch registriert bei". Genau
                // dieses Schweigen machte die Ursachensuche teuer.
                log(`${new URL(sigUrl).hostname} lehnt die Anmeldung ab: ` +
                    (data.error || data.fehler || JSON.stringify(data).slice(0, 120)));
                noteServerFailure(sigUrl);
            }
        } catch(e) {
            log(`${new URL(sigUrl).hostname} nicht erreichbar: ${e.message}`);
            noteServerFailure(sigUrl);
        }
    }

    /**
     * Alle Server, bei denen wir angemeldet sind — der aktive und alle
     * weiteren. Nachrichten gehen an alle, und bei allen wird abgeholt.
     *
     * Die Vervielfaeltigung uebernimmt bewusst der Client und nicht ein
     * Abgleich zwischen den Servern: Im Krisenfall sind Server oft
     * gegenseitig nicht erreichbar — verschiedene Inseln, getrennte Netze.
     * Ein Geraet, das zwischen ihnen wandert, verbindet sie trotzdem und
     * traegt Nachrichten von einer Insel zur anderen.
     */
    function alleServer() {
        const urls = new Set([SIGNALING_URL]);
        for (const url of externalPeerIds.keys()) urls.add(url);
        // Begrenzt: Redundanz braucht keine Vollstaendigkeit. Zwei Kopien
        // zusaetzlich zum eigenen Server ueberstehen den Ausfall einzelner
        // Server; jeder weitere kostet nur Sendezeit — ueber Funk die
        // knappste Ressource ueberhaupt.
        return [...urls].slice(0, MAX_ABLAGE_SERVER);
    }
    const MAX_ABLAGE_SERVER = 3;

    async function pollExternal(sigUrl) {
        try {
            const myExternalId = externalPeerIds.get(sigUrl);
            if (!myExternalId) return;
            serverFailures.delete(sigUrl);  // erreichbar → Zähler zurücksetzen

            // 1. Neue Peers entdecken
            const peersRes = await fetch(`${sigUrl}?action=peers&peer_id=${myExternalId}`);
            const peersData = await peersRes.json();
            let namenNeu = false;
            for (const peer of peersData.peers || []) {
                // Namen IMMER uebernehmen, nicht nur bei neuen Verbindungen.
                //
                // Bis 08.08.2026 stand hier nur der Verbindungsaufbau: `id` und
                // `capabilities` wurden gelesen, `nickname` stand in derselben
                // Antwort und wurde weggeworfen. Der Hauptweg `poll()` nimmt ihn
                // seit jeher — aber der fragt nur den EIGENEN Server.
                //
                // Folge: Wer auf einem fremden Server haengt, erschien dauerhaft
                // als nackte ID. Im Livetest am 08.08. sah ein Knoten auf dem
                // lokalen Server drei Live-Peers als `83fe25be`, `a2ed9f61`,
                // `3e324bb7` — obwohl der Live-Server alle drei Namen kannte
                // und sie in derselben Antwort mitlieferte.
                //
                // Das ist derselbe Riss wie bei A10: zwei Abfragewege, die
                // auseinanderlaufen. Was der eine lernt, muss der andere auch
                // lernen — sonst haengt es vom Zufall ab, ueber welchen Weg ein
                // Peer zuerst bekannt wurde.
                //
                // Und es ist nicht kosmetisch: In einer Krise ist der
                // Unterschied zwischen "83fe25be" und "Feuerwehr Nord" der
                // Unterschied zwischen Erkennen und Nichterkennen.
                if (registerKnownPeer(peer.id)) {
                    if (learnNickname(peer.id, peer.nickname)) namenNeu = true;
                    knownPeerCapabilities.set(peer.id, peer.capabilities || []);
                }
                if (!peers.has(peer.id) && !pendingOffers.has(peer.id) && peers.size < MAX_PEERS) {
                    await connectToPeerViaExternal(peer.id, peer.capabilities || [], sigUrl, myExternalId);
                }
            }
            if (namenNeu) notifyUpdate();

            // 2. Signaling-Nachrichten für WebRTC-Handshake abholen.
            // Ohne diesen Poll kommen Answers und ICE-Kandidaten vom externen Server
            // nie an — der Handshake bleibt hängen und die Verbindung kommt nicht zustande.
            const pollRes = await fetch(`${sigUrl}?action=poll`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ peer_id: myExternalId,
                                       session: externalSessions.get(sigUrl) || '' })
            });
            const msgs = await pollRes.json();
            // Sitzung abgelaufen oder Server neu gestartet: neu anmelden,
            // sonst bliebe dieses Postfach fuer immer verschlossen.
            if (msgs.ok === false && /Sitzung/i.test(String(msgs.error || ''))) {
                log(`Sitzung bei ${new URL(sigUrl).hostname} ungueltig — melde neu an.`);
                externalPeerIds.delete(sigUrl);
                externalSessions.delete(sigUrl);
                registerAtExternal(sigUrl).catch(() => {});
                return;
            }

            // Answers + ICE: reine lokale WebRTC-API-Aufrufe, kein Signaling nötig
            for (const answer of msgs.answers || []) {
                await handleAnswer(answer.from, answer.sdp);
            }
            for (const ice of msgs.ice || []) {
                await handleIce(ice.from, ice.candidate);
            }
            // Offers von externen Peers: Answer muss zurück an den externen Server
            for (const offer of msgs.offers || []) {
                await handleExternalOffer(offer.from, offer.sdp, sigUrl, myExternalId);
            }

            // Postfach dieses Servers leeren. Ohne diesen Schritt bliebe alles
            // liegen, was waehrend unserer Abwesenheit hier ankam — und die
            // Vervielfaeltigung auf mehrere Server waere wertlos, weil wir nur
            // beim zuletzt genutzten nachgesehen haetten.
            if (msgs.nachgereicht) {
                log(`${msgs.nachgereicht} nachgereichte Nachricht(en) von ${new URL(sigUrl).hostname}`);
            }
            for (const pk of msgs.relay_pubkeys || []) {
                await handleRelayPubkey(pk.from, pk.pubkey);
            }
            for (const c of msgs.relay_ciphers || []) {
                await handleRelayCipher(c.from, c.iv, c.ciphertext);
            }
            for (const rm of msgs.relay_messages || []) {
                try {
                    registerKnownPeer(rm.from);
                    const msg = JSON.parse(rm.payload);
                    if ((msg.type === 'chat_direct' || msg.type === 'chat_broadcast') && onChatMessage) {
                        // Dieselbe Nachricht liegt absichtlich auf mehreren
                        // Servern — hier faellt die Mehrfachzustellung weg.
                        if (seenOrAdd(msg.msg_id)) continue;
                        // Das Schmalband-Kennzeichen kommt aus dem UMSCHLAG
                        // (rm), nicht aus der Nutzlast (msg): Den Umschlag
                        // baut der Server, und nur sein Bruecken-Endpunkt
                        // setzt das Feld. Ein Peer, der ueber 'relay_plain'
                        // sendet, kann es nicht setzen — genau darum ging es.
                        if (!nachrichtAnnehmen(msg, rm.schmalband === true)) continue;
                        // A10: Genau hier kommen Funknachrichten herein — die
                        // Bruecke speist ueber den Server ein, nicht ueber
                        // WebRTC. Wuerde nur der Kanal-Zweig unten weiterreichen,
                        // bliebe die Entscheidung wirkungslos: Eine LoRa-Meldung
                        // erreicht diesen Browser nie ueber einen Peer, sondern
                        // immer ueber diese Abholung.
                        //
                        // Nur Schmalband — fuer signierte Nachrichten bleibt es
                        // wie bisher. Die erreichen ohnehin jeden Peer dieses
                        // Servers direkt; ihre Verbreitung zu aendern waere eine
                        // eigene Entscheidung mit eigener Rechnung.
                        if (schmalbandWeitergabeErlaubt(msg)) {
                            weiterreichen(msg, rm.from, SCHMALBAND_TTL);
                        }
                        if (learnNickname(rm.from, msg.sender_name)) notifyUpdate();
                        onChatMessage(rm.from, msg);
                    } else if (onPeerMessage) {
                        onPeerMessage(rm.from, msg);
                    }
                } catch(e) {}
            }
        } catch(e) {
            noteServerFailure(sigUrl);
        }
    }

    // Wie handleOffer(), aber Answer und ICE gehen zurück an den externen Signaling-Server.
    async function handleExternalOffer(fromId, sdpJson, sigUrl, myExternalId) {
        if (peers.has(fromId) || pendingOffers.has(fromId)) return;
        log(`Verbindungsanfrage von externem Knoten ${fromId.slice(0,8)}`);

        const conn = new RTCPeerConnection({ iceServers: ICE_SERVERS });
        peers.set(fromId, { conn, channel: null, state: 'connecting', capabilities: [] });

        conn.ondatachannel = (e) => {
            const p = peers.get(fromId);
            if (p) p.channel = e.channel;
            setupChannel(e.channel, fromId, []);
        };
        setupConnection(conn, fromId);

        conn.onicecandidate = async (e) => {
            if (!e.candidate) return;
            await fetch(`${sigUrl}?action=ice`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ from: myExternalId, to: fromId, candidate: JSON.stringify(e.candidate) })
            }).catch(() => {});
        };

        const offer = JSON.parse(sdpJson);
        await conn.setRemoteDescription(new RTCSessionDescription(offer));
        const answer = await conn.createAnswer();
        await conn.setLocalDescription(answer);
        await fetch(`${sigUrl}?action=answer`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ from: myExternalId, to: fromId, sdp: JSON.stringify(answer) })
        }).catch(() => {});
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
        let zugestellt = 0;
        peers.forEach(p => {
            if (p.channel?.readyState === 'open') {
                try { p.channel.send(json); zugestellt++; } catch(e) {}
            }
        });
        return zugestellt;
    }

    // ── Transport-Bus-Empfang ─────────────────────────────────────────────────
    // Eingehende Nachrichten aus alternativen Transports (Meshtastic, Audio-Modem
    // etc.) werden hier in dieselbe Verarbeitungspipeline eingespeist wie
    // Relay-Nachrichten vom HTTP-Signaling-Server.
    //
    // Kompaktformat → internes Format:
    //   t:'hello' → registerKnownPeer + Nickname/Caps lernen
    //   t:'relay' → wie relay_plain-Nachricht, aber mit schmalband:true markiert
    //               (schmalband überspringt Signaturprüfung, da Schmalband-Transports
    //               keine 64-Byte-Signatur mitführen können — bereits in
    //               nachrichtAnnehmen() vorbereitet, Zeile ~186)

    function verarbeiteTransportNachricht(kompakt, transportName) {
        try {
            // Formatversion: 'cf' ist der neue Name, 'v' wird als Alias
            // weiter angenommen (§14.4). 'v' war doppelt belegt — in §3 der
            // Spec ist es die Protokoll-Hauptversion.
            const formatV = kompakt?.cf ?? kompakt?.v ?? null;
            if (!kompakt || formatV !== 1 || !kompakt.t || !kompakt.f) return;
            const vonId = String(kompakt.f);

            if (kompakt.t === 'hello') {
                registerKnownPeer(vonId);
                if (kompakt.d?.pk)  knownPeerCapabilities.set(vonId, []);  // pubkey für spätere Verif.
                if (kompakt.d?.c)   knownPeerCapabilities.set(vonId, kompakt.d.c);
                if (learnNickname(vonId, kompakt.d?.n)) notifyUpdate();
                log(`[${transportName}] Peer ${vonId.slice(0,8)} gemeldet`);
                return;
            }

            if (kompakt.t === 'relay') {
                registerKnownPeer(vonId);
                const msg = typeof kompakt.d === 'string' ? JSON.parse(kompakt.d) : kompakt.d;
                if (!msg) return;
                if ((msg.type === 'chat_direct' || msg.type === 'chat_broadcast') && onChatMessage) {
                    if (seenOrAdd(msg.msg_id)) return;
                    // Nur HIER ist schmalband=true berechtigt: Die Nachricht
                    // kam nachweislich ueber einen Schmalband-Transport an.
                    if (!nachrichtAnnehmen(msg, true)) return;
                    if (learnNickname(vonId, msg.sender_name)) notifyUpdate();
                    onChatMessage(vonId, msg);
                } else if (onPeerMessage) {
                    onPeerMessage(vonId, msg);
                }
            }
        } catch (e) {
            console.warn(`[OWLP Transport] Nachricht von '${transportName}' nicht verarbeitbar:`, e);
        }
    }

    // --- Rueckfall-Ebene ueber signaling.php ---
    // Springt ein, wenn WebRTC nicht klappt (restriktives NAT, verschiedene Netzwerkkontexte).
    // Zwei Modi je nach Browser-Kontext:
    //   VERSCHLUESSELT (HTTPS / localhost): ECDH-P256 + AES-256-GCM, Server sieht nur Geheimtext.
    //   PLAINTEXT (HTTP auf LAN-IP): relay_plain-Aktion, Server leitet JSON direkt weiter.
    //     Akzeptabel fuer lokale Krisennetze — kein Internet, kein externer Angreifer.
    const canEncrypt     = !!(window.isSecureContext && crypto?.subtle);
    const relayKeys      = new Map();  // peerId -> abgeleiteter AES-Schluessel
    const relayFremdPub  = new Map();  // peerId -> zuletzt gesehener fremder Pubkey (b64)
    const relayPending   = new Map();  // peerId -> [wartende Nachrichten bis Schluessel fertig ist]
    const relayAngefragt = new Map();  // peerId -> Zeitpunkt der letzten eigenen Pubkey-Sendung

    // EIN eigenes ECDH-Paar fuer alle Gegenstellen, stabil fuer die ganze
    // Sitzung.
    //
    // Bis 13.08.2026 erzeugte JEDE Aushandlung ein neues Paar und warf es
    // nach dem Ableiten weg (`relayKeypairs.delete(fromId)`). Traf danach
    // noch ein `relay_pubkey` der Gegenseite ein — und das tat es, weil
    // jede Antwort die naechste ausloeste — fand handleRelayPubkey() kein
    // Paar mehr, erzeugte ein neues, schickte es los und leitete daraus
    // einen ANDEREN Schluessel ab. Die Gegenseite tat dasselbe. Ab da
    // hielten beide Seiten verschiedene Schluessel, und jede weitere Runde
    // verschob sie erneut — ein Ping-Pong, das nie konvergiert.
    //
    // Im Betrieb sah das so aus: Die Nachricht wurde verschluesselt
    // abgelegt, der Server nahm sie an, der Absender sah sie im Verlauf
    // stehen — und beim Empfaenger scheiterte crypto.subtle.decrypt mit
    // OperationError. Sie verschwand, ohne dass eine der beiden Seiten
    // etwas bemerkte. Gefunden am 13.08.2026 im Dreier-Test (Laptop lokal,
    // Laptop online, Handy): 0 von 5 Direktnachrichten kamen an, 0 wurden
    // als unzustellbar gemeldet.
    //
    // Das ist Glare wie bei WebRTC (Bug 1), nur eine Ebene tiefer und ohne
    // die dortige Hoeflichkeitsregel.
    //
    // Mit einem stabilen Paar ist die Ableitung idempotent:
    // ECDH(privA, pubB) === ECDH(privB, pubA) — gleich, wie oft und in
    // welcher Reihenfolge Schluessel ausgetauscht werden. Glare kann nicht
    // mehr entstehen, weil es nichts mehr gibt, was auseinanderlaufen
    // koennte.
    let eigenesPaar    = null;
    let eigenesPaarB64 = '';

    // Zaehler unlesbar angekommener Rueckfall-Nachrichten. Er gehoert in
    // getStats(), weil genau dieser Fall vorher NUR in der Konsole stand —
    // und eine Konsolenzeile sieht im Ernstfall niemand.
    let rueckfallUnlesbar = 0;

    // Der Weg Browser -> LoRa (?action=bruecke_raus) lief mit .catch(() => {})
    // ins Nichts. Auf GENAU diesem Weg ist am 05.08.2026 schon einmal eine
    // Antwort nach Suedthueringen verschwunden -- damals wegen des Kanalnamens;
    // der Fehler ist behoben, die STILLE war es nicht. Lehnen alle Server das
    // Ablegen ab, erreicht die Nachricht kein Funkgeraet, steht aber im eigenen
    // Verlauf. Und "ok:false" kommt mit HTTP 200 -- ein catch sieht das nicht.
    // Im gesunden Betrieb bleibt der Zaehler 0.
    let funkNichtAbgelegt = 0;
    const funkFehlerGemeldet = new Set();

    function vermerkeFunkFehler(sigUrl, antwort, fehler) {
        funkNichtAbgelegt++;
        if (funkFehlerGemeldet.has(sigUrl)) return;
        funkFehlerGemeldet.add(sigUrl);
        const grund = fehler ? fehler.message
                    : (antwort && (antwort.error || antwort.fehler)) || 'Antwort ohne ok:true';
        console.warn('[Ilija Network] Funknachricht NICHT abgelegt bei ' + sigUrl +
                     ' — ' + grund + '. Sie erreicht kein Meshtastic-Geraet.');
    }


    // Ueberregionale Kanaele (national/global) gehen ueber die Server-Aktion
    // 'channel_route'. Die kennt bislang NUR signaling.php — nicht
    // signaling_server.py und nicht .go. Auf einem Stick oder Pi mit eigenem
    // Server scheiterte der Sprung deshalb lautlos: Der Aufruf stand mit
    // .catch(() => {}) da, und "Unbekannte Aktion" kommt ohnehin als HTTP 200
    // mit ok:false zurueck -- ein catch haette sie gar nicht gesehen (Bug 19a).
    // Folge: Die Nachricht blieb auf der eigenen Insel, der Absender hielt sie
    // fuer national verschickt. Im gesunden Betrieb bleibt der Zaehler 0.
    let ueberregionalUngeroutet = 0;
    const routeFehlerGemeldet = new Set();   // je Server nur einmal ins Log

    function vermerkeRouteFehler(sigUrl, antwort, fehler) {
        ueberregionalUngeroutet++;
        if (routeFehlerGemeldet.has(sigUrl)) return;
        routeFehlerGemeldet.add(sigUrl);
        const grund = fehler ? fehler.message
                    : (antwort && (antwort.error || antwort.fehler)) || 'Antwort ohne ok:true';
        console.warn('[Ilija Network] Ueberregionaler Kanal NICHT weitergereicht von ' +
                     sigUrl + ' — ' + grund + '. Die Nachricht bleibt lokal.');
    }

    const RELAY_ANFRAGE_ABSTAND = 3000;    // ms zwischen zwei Pubkey-Sendungen an denselben Peer
    const RELAY_HEILUNG_ABSTAND = 10000;   // ms Mindestabstand fuer einen Heilungsversuch

    function bufToB64(buf) {
        return btoa(String.fromCharCode(...new Uint8Array(buf)));
    }
    function b64ToBuf(b64) {
        return Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    }

    // Das eigene ECDH-Paar — einmal erzeugt, fuer alle Gegenstellen und die
    // ganze Sitzung gleich. Siehe die lange Begruendung bei eigenesPaar.
    async function eigenesRelayPaar() {
        if (!eigenesPaar) {
            eigenesPaar = await crypto.subtle.generateKey(
                { name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveKey']);
            eigenesPaarB64 = bufToB64(
                await crypto.subtle.exportKey('raw', eigenesPaar.publicKey));
        }
        return eigenesPaar;
    }

    // Eigenen oeffentlichen Teil an eine Gegenstelle schicken — an ALLE
    // bekannten Server, denn der Empfaenger kann auf einem anderen
    // registriert sein (z.B. lokaler Knoten gegen Ionos-Knoten).
    async function sendeRelayPubkey(peerId) {
        await eigenesRelayPaar();
        relayAngefragt.set(peerId, Date.now());
        await Promise.allSettled(alleServer().map(url =>
            signalTo(url, 'relay_pubkey',
                { from: myId, to: peerId, pubkey: eigenesPaarB64 })));
    }

    async function ensureRelayKey(peerId) {
        if (!canEncrypt) return;  // Plaintext-Modus — kein Schluessel noetig
        if (relayKeys.has(peerId)) return;
        // Laeuft schon: nicht bei jeder wartenden Nachricht erneut anfragen.
        if (Date.now() - (relayAngefragt.get(peerId) || 0) < RELAY_ANFRAGE_ABSTAND) return;
        try {
            if (!window.isSecureContext || !crypto.subtle) {
                console.warn('[Ilija Network] Verschluesselte Rueckfallebene nicht verfuegbar — ' +
                    'crypto.subtle fehlt (nur ueber HTTPS oder localhost nutzbar). ' +
                    'isSecureContext=' + window.isSecureContext);
                return;
            }
            await sendeRelayPubkey(peerId);
        } catch (e) {
            console.warn('[Ilija Network] ensureRelayKey fehlgeschlagen fuer', peerId, ':', e);
        }
    }

    async function handleRelayPubkey(fromId, pubkeyB64) {
        registerKnownPeer(fromId);
        // Im HTTP-Kontext ist crypto.subtle nicht verfuegbar — ECDH-Austausch
        // wuerde hier mit TypeError abstuerzen. Einfach ignorieren: wir nutzen
        // relay_plain und brauchen keinen Schluessel.
        if (!canEncrypt) return;
        try {
            const kp = await eigenesRelayPaar();

            // Beantwortet wird nur ein UNBEKANNTER Fremdschluessel. Ohne diese
            // Bedingung beantwortet jede Antwort die naechste und der Austausch
            // endet nie. So endet er nach genau einer Runde:
            //
            //   A schickt pubA   -> B kennt ihn nicht -> B antwortet pubB
            //   A empfaengt pubB -> A kennt ihn nicht -> A antwortet pubA
            //   B empfaengt pubA -> schon bekannt     -> Schluss
            //
            // Laedt eine Seite neu, ist ihr Pubkey neu und dieselbe kurze
            // Runde laeuft noch einmal — danach ist wieder Ruhe.
            const istNeu = relayFremdPub.get(fromId) !== pubkeyB64;

            const theirPub = await crypto.subtle.importKey(
                'raw', b64ToBuf(pubkeyB64), { name: 'ECDH', namedCurve: 'P-256' }, false, []);
            const sharedKey = await crypto.subtle.deriveKey(
                { name: 'ECDH', public: theirPub }, kp.privateKey,
                { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
            relayKeys.set(fromId, sharedKey);
            relayFremdPub.set(fromId, pubkeyB64);

            if (istNeu) {
                console.log('[Ilija Network] Rueckfall-Schluessel mit', fromId, 'ausgehandelt.');
                await sendeRelayPubkey(fromId);
            }

            // Wartende Nachrichten jetzt nachtraeglich verschluesselt senden
            const queued = relayPending.get(fromId) || [];
            relayPending.delete(fromId);
            for (const e of queued) {
                const erg = await sendViaRelay(fromId, e.msg, e.melden);
                if (erg !== 'wartet') vermerkeZustellung(e.msg?.msg_id, erg === true);
            }
        } catch (e) {
            console.warn('[Ilija Network] handleRelayPubkey fehlgeschlagen fuer', fromId, ':', e);
        }
    }

    /**
     * Wie lange eine Nachricht auf den Schluesseltausch warten darf, bevor
     * sie als unzustellbar gilt. Lieber ein sichtbares Kreuz am Verlauf als
     * eine Nachricht, die der Absender fuer zugestellt haelt und die in
     * Wahrheit in einer Warteschlange verstaubt.
     */
    const RELAY_WARTEFRIST = 20000;
    const relayVerfall     = new Map();   // peerId -> Timer

    function planeVerfallDerWartenden(peerId) {
        if (relayVerfall.has(peerId)) return;   // laeuft schon
        relayVerfall.set(peerId, setTimeout(() => {
            relayVerfall.delete(peerId);
            if (relayKeys.has(peerId)) return;  // Schluessel kam doch noch
            const wartend = relayPending.get(peerId) || [];
            relayPending.delete(peerId);
            if (!wartend.length) return;
            console.warn('[Ilija Network]', wartend.length,
                'Nachricht(en) an', String(peerId).slice(0, 8),
                'unzustellbar - kein Schluesseltausch binnen',
                RELAY_WARTEFRIST / 1000, 'Sekunden.');
            for (const e of wartend) {
                if (e.melden) meldeUnzustellbar(e.msg?.msg_id, peerId);
                else          vermerkeZustellung(e.msg?.msg_id, false);
            }
        }, RELAY_WARTEFRIST));
    }

    /**
     * Wir konnten eine Rueckfall-Nachricht nicht lesen. Das kann nach dem
     * Fix nur noch eintreten, wenn die Gegenseite die Seite neu geladen hat
     * und noch mit dem alten Schluessel verschluesselt.
     *
     * Ohne Gegenmassnahme bliebe DIESE RICHTUNG bis zum naechsten Neuladen
     * taub — der Absender bekommt vom Fehlschlag nichts mit, er hat ja
     * erfolgreich abgelegt. Also werfen wir unseren abgeleiteten Schluessel
     * weg und schicken unseren oeffentlichen Teil erneut; die Gegenseite
     * leitet daraufhin neu ab. Der Mindestabstand verhindert, dass ein
     * Schwung alter Nachrichten eine Lawine ausloest.
     */
    function heileRueckfall(fromId, grund) {
        rueckfallUnlesbar++;
        if (Date.now() - (relayAngefragt.get(fromId) || 0) < RELAY_HEILUNG_ABSTAND) return;
        console.warn('[Ilija Network] Rueckfall-Schluessel mit', fromId,
            'passt nicht (' + grund + ') — wird neu ausgehandelt.');
        relayKeys.delete(fromId);
        relayFremdPub.delete(fromId);
        sendeRelayPubkey(fromId).catch(() => {});
    }

    // Nicht zustellbare Nachrichten — damit die Oberflaeche sie kennzeichnen
    // kann. Eine Konsolenzeile reicht nicht: Der Absender sieht seine
    // Nachricht im Verlauf stehen und haelt sie fuer angekommen.
    const unzustellbar = new Set();          // msg_id
    let onUnzustellbar = null;               // Rueckruf fuer die Oberflaeche

    /**
     * Zustellstand je Rundnachricht.
     *
     * Eine Rundnachricht geht an mehrere Empfaenger. Sie ist zugestellt,
     * sobald sie IRGENDJEMAND bekommen hat — unzustellbar erst, wenn alle
     * Wege erschoepft sind und keiner getragen hat. Beides falsch zu machen
     * ist leicht, und beide Fehler sind schon passiert:
     *
     *   - Bis 13.08.2026 markierte JEDER fehlgeschlagene Empfaenger die
     *     ganze Nachricht. Melanies "Hi" stand bei ihr als "nicht zugestellt"
     *     und gleichzeitig im Verlauf des Geraets, das es bekommen hatte.
     *   - Der erste Versuch der Behebung zaehlte "liegt in der Warteschlange"
     *     als Erfolg. Damit bekam eine Rundnachricht, die NIEMANDEN erreichte,
     *     gar keine Kennzeichnung mehr — der schlimmere der beiden Fehler.
     *
     * Deshalb wird gezaehlt statt geraten: offen = wie viele Wege noch
     * antworten muessen, erfolg = wie viele getragen haben.
     */
    const zustellStand = new Map();   // msg_id -> { offen, erfolg }

    function erwarteZustellung(msgId, wege, schonAngekommen) {
        if (!msgId) return;
        zustellStand.set(msgId, { offen: wege, erfolg: schonAngekommen ? 1 : 0 });
        pruefeZustellStand(msgId);
    }

    /** Ein Weg hat sich entschieden. Fuer Direktnachrichten ohne Eintrag: nichts. */
    /** Weitere Wege nachtragen, wenn erst spaeter feststeht, wie viele es sind. */
    function erweitereZustellung(msgId, zusaetzlich) {
        const s = zustellStand.get(msgId);
        if (s) s.offen += zusaetzlich;
    }

    function vermerkeZustellung(msgId, geschafft) {
        const s = zustellStand.get(msgId);
        if (!s) return;
        if (s.offen > 0) s.offen--;
        if (geschafft) s.erfolg++;
        pruefeZustellStand(msgId);
    }

    function pruefeZustellStand(msgId) {
        const s = zustellStand.get(msgId);
        if (!s || s.offen > 0) return;
        zustellStand.delete(msgId);
        if (s.erfolg === 0) meldeUnzustellbar(msgId, null);
    }

    function meldeUnzustellbar(msgId, peerId) {
        if (!msgId) return;
        unzustellbar.add(msgId);
        if (onUnzustellbar) {
            try { onUnzustellbar(msgId, peerId); } catch (e) { /* Anzeige darf nichts brechen */ }
        }
    }

    /**
     * @param {boolean} melden  false fuer Broadcasts: Dort entscheidet der
     *   Aufrufer ueber die Kennzeichnung, weil eine Rundnachricht schon dann
     *   zugestellt ist, wenn sie IRGENDJEMAND bekommen hat. Ohne diesen
     *   Schalter markierte ein einziger nicht erreichbarer Empfaenger die
     *   ganze Nachricht als unzustellbar — am 13.08.2026 im Dreier-Test
     *   sichtbar geworden: Melanies "Hi" stand bei ihr als "nicht
     *   zugestellt" und im Verlauf des zweiten Geraets gleichzeitig da.
     *   Eine Falschmeldung in diese Richtung ist harmloser als die
     *   umgekehrte, aber sie ist trotzdem falsch.
     */
    async function sendViaRelay(peerId, msgObj, melden = true) {
        // relay_plain nutzen wenn:
        //   a) Wir selbst kein crypto.subtle haben (HTTP-Kontext), ODER
        //   b) Der Ziel-Peer relay_plain_only signalisiert hat (ebenfalls HTTP-Kontext)
        //      → verschluesseltes relay_cipher waere unentschluesselbar fuer ihn
        const directCaps = peers.get(peerId)?.capabilities || [];
        const peerCaps = directCaps.length > 0 ? directCaps : (knownPeerCapabilities.get(peerId) || []);
        const useRelayPlain = !canEncrypt || peerCaps.includes('relay_plain_only');

        if (useRelayPlain) {
            const koerper = {
                from: myId, to: peerId, payload: JSON.stringify(msgObj),
                msg_id: msgObj.msg_id || '',
            };
            // An jeden bekannten Server. Liegt dieselbe Nachricht in mehreren
            // Postfaechern, ueberlebt sie den Ausfall eines Servers — und der
            // Empfaenger findet sie bei dem, den er zuerst erreicht.
            // Doppelte Zustellung ist unschaedlich: Der Server erkennt sie an
            // der msg_id, der Empfaenger zusaetzlich ueber seenOrAdd().
            // ERNEUT VERSUCHEN, statt beim ersten Nein aufzugeben.
            //
            // Gemessen am 13.08.2026: Bei vielen gleichzeitigen Anfragen
            // weist IONOS mit HTTP 503 ab ("The page is temporarily
            // unavailable", nginx), der lokale Python-Server bricht die
            // Verbindung ganz ab. Beides sind Lastgrenzen, keine Fehler —
            // nach kurzer Pause geht es wieder.
            //
            // Vorher endete das hier mit einer console.warn(), die niemand
            // liest: Die Nachricht stand im eigenen Verlauf und war nirgends
            // angekommen. Wieder "Erfolg melden, wo keiner ist", diesmal auf
            // der Senderseite.
            const ABSTAENDE = [0, 400, 1200];   // ms vor dem jeweiligen Versuch
            let zugestellt = 0, abgelegt = 0, versuche = 0;
            for (const warte of ABSTAENDE) {
                if (warte) await new Promise(r => setTimeout(r, warte));
                versuche++;
                const ergebnisse = await Promise.allSettled(
                    alleServer().map(url => signalTo(url, 'relay_plain', koerper))
                );
                abgelegt = ergebnisse.filter(e =>
                    e.status === 'fulfilled' && e.value?.zustellung === 'postfach').length;
                zugestellt = ergebnisse.filter(e =>
                    e.status === 'fulfilled' && e.value?.zustellung === 'direkt').length;
                if (zugestellt || abgelegt) break;
            }
            if (zugestellt === 0 && abgelegt === 0) {
                console.warn('[Ilija Network] Nachricht an', String(peerId).slice(0, 8),
                    `konnte nach ${versuche} Versuchen nirgends abgelegt werden.`);
                if (melden) meldeUnzustellbar(koerper.msg_id, peerId);
                return false;
            }
            if (versuche > 1) {
                console.log('[Ilija Network] An', String(peerId).slice(0, 8),
                            `— erst im ${versuche}. Versuch angenommen.`);
            }
            // Alternative Transports ebenfalls bedienen (LoRa, Audio-Modem ...).
            // Nur wenn mindestens einer registriert und verfügbar ist.
            if (transportBus.verfuegbar.length > 0) {
                transportBus.sendeAlle(bauNachricht('relay', myId, peerId, msgObj)).catch(() => {});
            }
            return true;
        }
        try {
            const key = relayKeys.get(peerId);
            if (!key) {
                // Schluessel noch nicht fertig ausgehandelt — Nachricht kurz
                // zwischenspeichern, wird nach handleRelayPubkey nachgereicht.
                if (!relayPending.has(peerId)) relayPending.set(peerId, []);
                relayPending.get(peerId).push({ msg: msgObj, melden });
                await ensureRelayKey(peerId);
                // ... aber nicht unbegrenzt. Kommt der Schluesseltausch nie
                // zustande — Peer offline, ID gibt es nicht mehr, Server
                // unerreichbar —, laege die Nachricht sonst FUER IMMER in
                // relayPending, und `return true` haette dem Absender
                // Zustellung gemeldet. Gemessen am 13.08.2026: 5 Nachrichten
                // an eine erfundene ID, 0 zugestellt, 0 gemeldet.
                planeVerfallDerWartenden(peerId);
                // NICHT true: Eingereiht ist nicht zugestellt. Wer das
                // gleichsetzt, meldet Erfolg fuer eine Nachricht, die noch
                // nirgends angekommen ist.
                return 'wartet';
            }
            const iv = crypto.getRandomValues(new Uint8Array(12));
            const plaintext = new TextEncoder().encode(JSON.stringify(msgObj));
            const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, plaintext);
            const koerper = {
                from: myId, to: peerId,
                iv: bufToB64(iv), ciphertext: bufToB64(ciphertext),
                msg_id: msgObj.msg_id || '',
            };
            // Ebenfalls an alle Server — die Kopien bleiben verschluesselt,
            // kein Verwahrer kann den Inhalt lesen.
            // Dieselbe Wiederholung wie im unverschluesselten Zweig — die
            // Lastgrenze des Servers kennt den Unterschied nicht.
            let erreicht = 0, versuche = 0;
            for (const warte of [0, 400, 1200]) {
                if (warte) await new Promise(r => setTimeout(r, warte));
                versuche++;
                const ergebnisse = await Promise.allSettled(
                    alleServer().map(url => signalTo(url, 'relay_cipher', koerper))
                );
                // Nur eine ECHTE Ablage zaehlt. Der Server antwortet auch dann
                // mit ok:true, wenn er den Empfaenger gar nicht kennt — dann
                // steht in `zustellung` das Wort "verworfen". Bis 13.08.2026
                // zaehlte hier `e.status === 'fulfilled'`, also jede
                // beantwortete HTTP-Anfrage: 25 Nachrichten galten als bei drei
                // Servern abgelegt und kamen bei keinem an. Der unverschluesselte
                // Zweig prueft `zustellung` seit dem 12.08. richtig — dieser
                // nicht. Zwei Wege fuer dieselbe Sache, einer davon gepflegt;
                // dieselbe Ursache wie bei Nr. 8 und Nr. 10 in CLAUDE.md.
                erreicht = ergebnisse.filter(e =>
                    e.status === 'fulfilled'
                    && (e.value?.zustellung === 'postfach'
                        || e.value?.zustellung === 'direkt'
                        || e.value?.zustellung === 'federation')).length;
                if (erreicht) break;
            }
            if (!erreicht) {
                console.warn('[Ilija Network] Verschluesselte Nachricht an',
                    String(peerId).slice(0, 8),
                    `konnte nach ${versuche} Versuchen nirgends abgelegt werden.`);
                if (melden) meldeUnzustellbar(koerper.msg_id, peerId);
                return false;
            }
            console.log('[Ilija Network] Verschluesselt an', String(peerId).slice(0, 8),
                '— abgelegt bei', erreicht, 'Server(n)' +
                (versuche > 1 ? `, im ${versuche}. Versuch` : '') + '.');
            return true;
        } catch (e) {
            console.warn('[Ilija Network] sendViaRelay fehlgeschlagen fuer', peerId, ':', e);
            if (melden) meldeUnzustellbar(msgObj.msg_id, peerId);
            return false;
        }
    }

    async function handleRelayCipher(fromId, ivB64, ciphertextB64) {
        registerKnownPeer(fromId);
        const key = relayKeys.get(fromId);
        if (!key) {
            console.warn('[Ilija Network] Verschluesselte Nachricht von', fromId,
                'erhalten, aber noch kein Schluessel vorhanden — verworfen.');
            // Auch das ist ein stiller Verlust: Der Absender hat erfolgreich
            // abgelegt. Wir schicken unseren oeffentlichen Teil, damit die
            // naechste Nachricht lesbar ist.
            heileRueckfall(fromId, 'kein Schluessel');
            return;
        }
        try {
            const plaintext = await crypto.subtle.decrypt(
                { name: 'AES-GCM', iv: b64ToBuf(ivB64) }, key, b64ToBuf(ciphertextB64));
            const msg = JSON.parse(new TextDecoder().decode(plaintext));
            console.log('[Ilija Network] Nachricht ueber Rueckfallebene von', fromId, 'entschluesselt.');
            if ((msg.type === 'chat_direct' || msg.type === 'chat_broadcast') && onChatMessage) {
                if (seenOrAdd(msg.msg_id)) return;  // Belt-and-Suspenders-Dedup
                if (!nachrichtAnnehmen(msg)) return;
                if (learnNickname(fromId, msg.sender_name)) notifyUpdate();
                onChatMessage(fromId, msg);
            } else if (onPeerMessage) {
                onPeerMessage(fromId, msg);
            }
        } catch (e) {
            console.warn('[Ilija Network] Entschluesselung fehlgeschlagen fuer Nachricht von', fromId, ':', e);
            heileRueckfall(fromId, 'Entschluesselung fehlgeschlagen');
        }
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

    // --- Chat (OWLP §13) — flache v1-Form, gatewaykompatibel ---
    // Ein Gateway-Knoten übersetzt diese Felder 1:1 in den v2-Umschlag
    // (from → src, to → dst, text/timestamp/channel unverändert).
    //
    // Beide Funktionen nutzen zuerst die direkte WebRTC-Verbindung.
    // Ist die zu einem Peer nicht offen (z.B. NAT-Problem), greift
    // automatisch die verschlüsselte Rückfallebene über signaling.php
    // (echtes ECDH + AES-256-GCM, siehe oben) — für den Aufrufer ist
    // der Unterschied unsichtbar, die Nachricht kommt so oder so an.
    function sendChatDirect(peerId, text) {
        const msg = Ident.signiereNachricht({
            type: 'chat_direct', from: myId, to: peerId,
            sender_name: myNickname || null,  // Empfaenger sieht Nickname sofort
            text, timestamp: Date.now(),
            // Auch Direktnachrichten brauchen eine msg_id: Sie geht in die
            // Signatur ein und verhindert, dass eine mitgeschnittene
            // Nachricht spaeter erneut eingespielt wird.
            msg_id: `${myId}_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        });
        const sentDirect = sendToPeer(peerId, msg);
        if (!sentDirect) sendViaRelay(peerId, msg);
        // Die msg_id zurueckgeben, damit die Oberflaeche ihre eigene
        // Nachricht wiederfindet, falls die Zustellung spaeter scheitert.
        // Ein String ist wahr — bestehende Aufrufer mit if(...) merken nichts.
        return msg.msg_id;
    }

    function broadcastChat(text, channel = 'general', senderName = null) {
        const msg = Ident.signiereNachricht({
            type: 'chat_broadcast', from: myId, channel,
            sender_name: senderName || myNickname || null,
            text, timestamp: Date.now(),
            // msg_id verhindert Doppelnachrichten wenn WebRTC und Relay
            // dieselbe Nachricht gleichzeitig zustellen (Belt-and-Suspenders).
            msg_id: `${myId}_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        });
        // ttl zaehlt die verbleibenden Sprünge herunter (Spec §13.4).
        // Es steht bewusst AUSSERHALB der Signatur: Der Wert aendert sich
        // unterwegs, waehrend die Signatur den unveraenderlichen Inhalt
        // schuetzt. Gegen Manipulation daran schuetzt nicht die Signatur,
        // sondern die Wiedererkennung ueber msg_id — eine Nachricht, die
        // ein Knoten schon gesehen hat, gibt er nicht erneut weiter, egal
        // was im Zaehler steht.
        msg.ttl = MAX_TTL;

        // 1. An die direkten Nachbarn. Die reichen weiter, deren Nachbarn
        // ebenfalls — so erreicht die Nachricht das ganze Netz, ohne dass
        // der Absender jeden einzeln anspricht. Frueher ging eine Nachricht
        // an jeden bekannten Knoten einzeln: bei 1000 Teilnehmern 1000
        // Sendungen statt acht.
        const perKanal = broadcast(msg);

        // 2. Relay nur fuer Knoten ohne offenen WebRTC-Kanal, und nur fuer
        // eine begrenzte Zahl davon. Wer im Mesh haengt, bekommt die
        // Nachricht ueber seine Nachbarn.
        //
        // WELCHE Knoten die begrenzten Plaetze bekommen, entschied bis
        // 31.08.2026 der Zufall der Eintrittsreihenfolge: `knownPeerIds` ist
        // ein Set, es zaehlt in Einfuegereihenfolge, und `slice(0, 6)` nahm
        // damit immer die am LAENGSTEN bekannten — auch die, die es laengst
        // nicht mehr gibt.
        //
        // Gemessen mit zehn nacheinander beigetretenen Teilnehmern: Die sechs
        // Plaetze gingen an tote Knoten aus frueheren Sitzungen, und ALLE ZEHN
        // bekamen nichts. Wer spaeter dazukommt, stand strukturell hinten und
        // war vom oeffentlichen Kanal ausgeschlossen — genau das, was in einem
        // offenen Kanal nicht passieren darf.
        //
        // Jetzt: zuerst die, von denen zuletzt ein Lebenszeichen kam. Ein
        // Neuankoemmling ist per Definition der frischeste und rutscht damit
        // nach vorn statt nach hinten. Knoten ohne jedes Lebenszeichen und
        // solche, die laenger als PEER_STALE_MS still sind, fallen ganz raus —
        // sie haetten sonst Plaetze belegt, die jemand Erreichbares braucht.
        const jetzt = Date.now();
        const ohneKanal = [...knownPeerIds]
            .filter(id => {
                const p = peers.get(id);
                if (p?.channel?.readyState === 'open') return false;   // hat schon
                const gesehen = knownPeerLastSeen.get(id);
                return gesehen !== undefined && jetzt - gesehen <= PEER_STALE_MS;
            })
            .sort((a, b) => (knownPeerLastSeen.get(b) || 0) - (knownPeerLastSeen.get(a) || 0))
            .slice(0, RELAY_FANOUT);

        if (ohneKanal.length) {
            console.log('[Ilija Network] Broadcast: Mesh +', ohneKanal.length, 'ohne Kanal');
        }

        // Zustellwege sind eine KETTE, keine Summe.
        //
        // C (Server verteilt) zuerst: ein Aufruf je Server statt einer je
        // Empfaenger — und er erreicht ALLE angemeldeten Knoten, nicht nur die
        // sechs, die in RELAY_FANOUT passen. Nur wenn kein Server das kann
        // (aeltere Fassung), faellt es auf A zurueck: der Absender bedient die
        // Rueckfall-Knoten selbst.
        //
        // Beides gleichzeitig zu tun waere falsch: Die msg_id-Wiedererkennung
        // verhindert doppelte ANZEIGE, nicht doppelten Verkehr — und IONOS
        // liegt bei rund neun gleichzeitigen Anfragen (gemessen 31.08.2026:
        // 31 von 40 parallelen Anfragen mit HTTP 503 abgewiesen).
        //
        // Hat jeder Empfaenger einen offenen WebRTC-Kanal, entfaellt beides:
        // broadcast() hat sie dann schon bedient.
        erwarteZustellung(msg.msg_id, ohneKanal.length ? 1 : 0, perKanal > 0);

        if (ohneKanal.length) {
            (async () => {
                let empfaenger = 0;
                try {
                    const ergebnisse = await Promise.allSettled(alleServer().map(url =>
                        signalTo(url, 'kanal_fanout', {
                            from: myId, payload: JSON.stringify(msg),
                            msg_id: msg.msg_id,
                        })));
                    for (const e of ergebnisse) {
                        if (e.status === 'fulfilled' && e.value?.zustellung === 'kanal') {
                            empfaenger = Math.max(empfaenger, Number(e.value.empfaenger) || 0);
                        }
                    }
                } catch (e) { /* faellt unten auf A zurueck */ }

                if (empfaenger > 0) {
                    console.log('[Ilija Network] Broadcast: Server verteilt an',
                                empfaenger, 'Knoten.');
                    vermerkeZustellung(msg.msg_id, true);
                    return;
                }

                // Rueckfall A: kein Server konnte verteilen.
                console.log('[Ilija Network] Broadcast: Server verteilt nicht —',
                            'sende selbst an', ohneKanal.length, 'Knoten.');
                erweitereZustellung(msg.msg_id, ohneKanal.length);
                vermerkeZustellung(msg.msg_id, false);   // der Fanout-Weg hat nicht getragen
                for (const peerId of ohneKanal) {
                    sendViaRelay(peerId, msg, false).then(erg => {
                        if (erg !== 'wartet') vermerkeZustellung(msg.msg_id, erg === true);
                    }).catch(() => vermerkeZustellung(msg.msg_id, false));
                }
            })();
        }

        // Eine Rundnachricht gilt als zugestellt, sobald sie IRGENDJEMAND
        // bekommen hat — ueber einen offenen WebRTC-Kanal oder ueber ein
        // Postfach. Unzustellbar ist sie erst, wenn sie NIEMANDEN erreicht.
        //
        // Bis 13.08.2026 markierte jeder einzelne fehlgeschlagene Empfaenger
        // die ganze Nachricht. Im Dreier-Test sah das so aus: Melanies "Hi"
        // stand auf ihrem Handy als "nicht zugestellt" — und gleichzeitig im
        // Verlauf des zweiten Geraets, das es bekommen hatte. Sie hat darauf
        // dreimal dasselbe geschrieben und gefragt, warum es so lange dauert.
        //
        // Ein Mesh stellt nicht an alle zu; es stellt weiter. Die Anzeige
        // muss dieselbe Sprache sprechen.

        // 3. Schmalband-Bruecke (Browser → LoRa): Nachricht fuer meshtastic_bridge.py
        //    hinterlegen, damit die Bruecke sie beim naechsten Poll weiterleitet.
        //    Funktioniert mit PHP (?action=bruecke_raus) und Python/Go-Server gleichermassen.
        //    Unterkanaele MUESSEN mit: Der Vergleich war bis 05.08.2026
        //    `channel === 'meshtastic'`, also exakt. Jeder Reiter, den
        //    ensureTab() aus echtem Funkverkehr anlegt, heisst aber
        //    'meshtastic:<Name>' — PKI, Alert, PingSuedthueringen … Eine
        //    Antwort dort verliess den Browser NIE. Sie stand im eigenen
        //    Verlauf, als waere sie unterwegs, und niemand hat sie je
        //    gesehen. Live aufgefallen, als eine Antwort nach Suedthueringen
        //    ins Leere ging.
        //
        //    Der Kanalname wird jetzt mitgegeben statt fest auf 'meshtastic'
        //    gesetzt — sonst weiss die Bruecke nicht, wohin die Antwort soll.
        if (channel === 'meshtastic' || channel.startsWith('meshtastic:')) {
            const koerper = JSON.stringify({
                methode: 'ablegen', from: myId, text: msg.text,
                msg_id: msg.msg_id, channel,
            });
            for (const sigUrl of alleServer()) {
                fetch(`${sigUrl}?action=bruecke_raus`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: koerper,
                })
                    .then(r => r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)))
                    // Das Ergebnis werten, nicht die HTTP-Antwort (Bug 19a).
                    .then(a => { if (!a || a.ok !== true) vermerkeFunkFehler(sigUrl, a, null); })
                    .catch(e => vermerkeFunkFehler(sigUrl, null, e));
            }
        }

        // 4. Überregionale Kanäle: Signaling-Server übernimmt Gateway-Routing.
        //    Der Server liest registry.json → findet Stick mit bestem Uplink
        //    (Starlink/LoRa/HF) → leitet weiter. Funktioniert auch mit
        //    1 Stick allein: dann nur lokale Verteilung, kein Routing-Fehler.
        if (GLOBAL_CHANNELS.has(channel)) {
            const routePayload = { msg, channel };
            for (const sigUrl of alleServer()) {
                signalTo(sigUrl, 'channel_route', routePayload)
                    .then(antwort => {
                        // Nicht die HTTP-Antwort zaehlen, sondern das Ergebnis:
                        // 'Unbekannte Aktion' kommt mit Status 200 zurueck.
                        if (!antwort || antwort.ok !== true) {
                            vermerkeRouteFehler(sigUrl, antwort, null);
                        }
                    })
                    .catch(e => vermerkeRouteFehler(sigUrl, null, e));
            }
        }
        // Wie bei sendChatDirect: Die msg_id zurueckgeben, damit die
        // Oberflaeche ihre eigene Nachricht wiederfindet.
        return msg.msg_id;
    }

    // Verbleibende Sprünge einer Broadcast-Nachricht. Der Wert 8 stammt
    // aus der Spec (§13.4, "ttl": 8). Er begrenzt die Reichweite eines
    // einzelnen Flutvorgangs — fuer weiter entfernte Netze traegt das
    // Postfach die Nachricht, nicht das Fluten.
    const MAX_TTL = 8;
    // Hoechstzahl Knoten, die zusaetzlich ueber die Rueckfallebene bedient
    // werden. Ohne diese Grenze waechst der Aufwand mit der Netzgroesse.
    const RELAY_FANOUT = 6;
    // Kanäle, die über lokales Flooding hinaus an Uplink-Gateways geroutet
    // werden. signaling.php leitet sie an den Stick mit dem besten Außenkanal
    // (Starlink/LoRa/HF) weiter — unabhängig davon, ob wir ihn kennen.
    const GLOBAL_CHANNELS = new Set(['national', 'global']);

    /**
     * Reicht eine empfangene Broadcast-Nachricht an die eigenen Nachbarn
     * weiter — ausser an den, von dem sie kam.
     *
     * Das ist der Kern der Entlastung: Der Aufwand jedes Knotens haengt an
     * der Zahl seiner Nachbarn (hoechstens acht), nicht an der Zahl der
     * Teilnehmer im Netz.
     */
    function weiterreichen(msg, vonPeerId, ttlDeckel = null) {
        // TTL bestimmen. Schmalband-Nachrichten kommen OHNE ttl an — der
        // Umschlag, den der Server im Bruecken-Endpunkt baut, hat kein
        // solches Feld. Ohne Deckel waere das Ergebnis 0 und die Nachricht
        // bliebe liegen; mit Deckel startet sie bei genau diesem Wert.
        let ttl = Number(msg.ttl);
        if (!Number.isFinite(ttl) || ttl <= 0) ttl = ttlDeckel ?? 0;
        if (ttlDeckel !== null) ttl = Math.min(ttl, ttlDeckel);
        if (ttl <= 0) return 0;
        const weiter = { ...msg, ttl: ttl - 1 };
        const daten = JSON.stringify(weiter);
        let anzahl = 0;
        for (const [id, p] of peers) {
            if (id === vonPeerId) continue;               // nicht zurueckschicken
            if (p.channel?.readyState !== 'open') continue;
            try { p.channel.send(daten); anzahl++; } catch (e) {}
        }
        return anzahl;
    }

    // --- A10: Funknachrichten weiterreichen (Entscheidung 2026-08-04) ---
    //
    // Eine Schmalband-Nachricht ist per Konstruktion nie signiert (Nachtrag E:
    // in 228 Byte passt keine 64-Byte-Signatur). Die Weitergabe unten war an
    // `msg.verifiziert` geknuepft — eine LoRa-Meldung endete damit beim ersten
    // Browser, der sie empfing. Ein Nachbar, der ueber WebRTC an ihm hing, aber
    // einen anderen Signaling-Server abfragte, sah sie nie.
    //
    // Sie wird jetzt weitergereicht, aber eng begrenzt:
    //
    //   1. nur mit dem Herkunftsvermerk link:"narrowband" (§3.1),
    //   2. nur auf Kanaelen aus dieser Liste,
    //   3. mit gedeckelter TTL (SCHMALBAND_TTL), damit die Reichweite endlich
    //      bleibt und aus einer eingespeisten Nachricht keine Netzflut wird.
    //
    // POSITIVLISTE, aus demselben Grund wie bei `helpableChannel` im Widget:
    // Eine Ausschlussliste macht aus jedem Tippfehler und jeder Umbenennung
    // eine offene Tuer. Was hier nicht steht, wird nicht weitergereicht.
    //
    // Der Kompromiss ist bewusst und wurde so entschieden: Unsigniertes
    // weiterzugeben vergroessert die Reichweite eines Missbrauchs. Dagegen
    // steht, dass eine Notfallmeldung, die einen Empfaenger nicht erreicht, in
    // einer Krise realer Schaden ist — und dass die Nachricht seit §3.1 auf
    // JEDEM Weg sichtbar als unbestaetigt gekennzeichnet ankommt. Der alte
    // Grund ("so traegt niemand unwissentlich Faelschungen weiter") ist damit
    // entfallen: unwissentlich traegt sie niemand mehr weiter.
    const SCHMALBAND_KANAELE = new Set([
        'notfall',
        'emergency',        // Name bis 08/2026 — beim Empfang weiter angenommen
        'meshtastic',
    ]);
    const SCHMALBAND_TTL = 3;

    /**
     * Darf diese unsignierte Nachricht weitergereicht werden?
     *
     * Bewusst eine eigene Funktion: Die Bedingung wird an zwei Stellen
     * gebraucht (WebRTC-Kanal und Relay-Abholung), und zwei Kopien einer
     * Sicherheitsbedingung driften auseinander — genau daran ist heute schon
     * die H8-Schranke in signaling.php gescheitert.
     */
    function schmalbandWeitergabeErlaubt(msg) {
        if (msg.type !== 'chat_broadcast') return false;
        if (msg.link !== 'narrowband') return false;
        const kanal = String(msg.channel || '');
        // Meshtastic-Unterkanaele heissen 'meshtastic:LongFast' o.ae.
        return SCHMALBAND_KANAELE.has(kanal) || kanal.startsWith('meshtastic:');
    }

    // Registriert den Chat-Handler unabhängig von join() — das Chat-
    // Widget muss so nicht die bestehende join()-Aufrufstelle im
    // Seiten-Code finden und anfassen.
    function onChat(handler) {
        onChatMessage = handler;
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
        // Eine gemeinsame Liste aus WebRTC- und Relay-Knoten. Vorher zaehlte
        // total_connected beide Gruppen, peers[] enthielt aber nur die
        // WebRTC-Knoten — die Anzeige zeigte dadurch weniger Teilnehmer, als
        // der Zaehler versprach ("nicht alle Nutzer werden gefunden").
        const allIds = new Set([...knownPeerIds, ...peers.keys()]);
        allIds.delete(myId);
        allIds.delete(null);

        const list = [...allIds].map(id => {
            const p      = peers.get(id);
            const direct = p?.state === 'connected';
            const caps   = (direct && p.capabilities?.length)
                ? p.capabilities
                : (knownPeerCapabilities.get(id) || p?.capabilities || []);
            return {
                id,
                state:        direct ? 'connected' : (p?.state || 'relay'),
                via:          direct ? 'p2p' : 'relay',
                capabilities: caps,
                nickname:     knownPeerNicknames.get(id) || ''
            };
        });

        // Stabile Sortierung — ohne sie springen die Chips bei jedem Update,
        // weil Set/Map-Reihenfolge sich mit jedem Verbindungswechsel aendert.
        list.sort((a, b) => {
            if (a.via !== b.via) return a.via === 'p2p' ? -1 : 1;
            return (a.nickname || a.id).localeCompare(b.nickname || b.id);
        });

        return {
            my_id:           myId,
            my_nickname:     myNickname,
            total_connected: list.length,
            compute_nodes:   list.filter(p => p.capabilities.includes('compute')).length,
            peers:           list,
            // Zaehler verworfener Faelschungsversuche — steigt er im Betrieb,
            // manipuliert jemand auf dem Uebertragungsweg.
            verworfen:       verworfeneNachrichten,
            // Rueckfall-Nachrichten, die ankamen aber unlesbar waren. Muss im
            // gesunden Betrieb 0 bleiben. Stand er vor dem 13.08.2026 hoch,
            // sah es niemand — er existierte nicht.
            rueckfall_unlesbar: rueckfallUnlesbar,
            // Steigt, wenn kein Server die Funknachricht angenommen hat.
            funk_nicht_abgelegt: funkNichtAbgelegt,
            // Steigt, wenn ein Server 'channel_route' nicht kennt oder ablehnt.
            // Im gesunden Betrieb 0. Steht er hoch, erreichen national/global
            // nur die eigene Insel.
            ueberregional_ungeroutet: ueberregionalUngeroutet,
        };
    }

    // Nickname setzen und sofort an alle verbundenen Peers weitersagen
    function setNickname(name) {
        myNickname = (name || '').trim().slice(0, 20);
        localStorage.setItem('ilija_nickname', myNickname);
        if (!myId) return;
        // Zwei Wege, damit der Name auch dort ankommt, wo kein WebRTC-Kanal
        // steht: direkt an alle offenen Peers und an den Signaling-Server,
        // ueber den ihn auch reine Relay-Peers im naechsten poll() sehen.
        broadcast({ type: 'hello', capabilities, node_id: myId, nickname: myNickname });
        heartbeat().catch(() => {});
        notifyUpdate();
    }

    // Eigene Capabilities nachträglich ändern (z.B. wenn Modell geladen wurde)
    function updateCapabilities(newCaps) {
        capabilities = newCaps;
        // Signaling-Server informieren
        if (myId) heartbeat().catch(() => {});
        // Allen verbundenen Peers sofort mitteilen
        broadcast({ type: 'hello', capabilities, node_id: myId, nickname: myNickname });
        notifyUpdate();
    }

    // --- Internes Polling & Signaling ---

    async function poll() {
        if (!myId) return;

        try {
            // 1. Neue Peers entdecken + Capabilities bekannter Peers aktualisieren
            const peersRes = await signal('peers', null, `peer_id=${myId}`);
            if (peersRes.peers) {
                let changed = false;
                for (const peer of peersRes.peers) {
                    if (peer.id === myId) continue;
                    // Der Signaling-Server ist nicht vertrauenswuerdig — auch
                    // der eigene nicht, denn 'heartbeat' war lange ohne
                    // Nachweis aufrufbar. Was hier nicht durchkommt, taucht
                    // auch nirgends in der Oberflaeche auf.
                    if (!registerKnownPeer(peer.id)) continue;
                    knownPeerCapabilities.set(peer.id, peer.capabilities || []);

                    // Nickname aus dem Signaling uebernehmen — das ist der
                    // einzige Weg, auf dem der Name von Peers ankommt, zu
                    // denen kein WebRTC-Kanal steht.
                    if (typeof peer.nickname === 'string') {
                        const n = peer.nickname.trim().slice(0, 20);
                        const old = knownPeerNicknames.get(peer.id) || '';
                        if (n !== old) {
                            if (n) knownPeerNicknames.set(peer.id, n);
                            else   knownPeerNicknames.delete(peer.id);
                            changed = true;
                        }
                    }

                    const existing = peers.get(peer.id);
                    if (existing) {
                        // Capabilities aus Signaling aktualisieren (Fallback falls P2P-hello verloren ging)
                        const newCaps = peer.capabilities || [];
                        if (JSON.stringify(existing.capabilities) !== JSON.stringify(newCaps)) {
                            existing.capabilities = newCaps;
                            changed = true;
                        }
                    } else if (!pendingOffers.has(peer.id) && peers.size < MAX_PEERS) {
                        const failedAt = lastFailure.get(peer.id);
                        if (!failedAt || Date.now() - failedAt > RECONNECT_COOLDOWN) {
                            await connectToPeer(peer.id, peer.capabilities || []);
                        }
                    }
                }
                if (pruneStalePeers()) changed = true;
                if (changed) notifyUpdate();
            }

            // 2. Eigene Signaling-Nachrichten abholen
            const msgs = await signal('poll', { peer_id: myId, session: sitzung });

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

            // Verschluesselte Rueckfall-Ebene: Schluesselaustausch und
            // ankommende verschluesselte Nachrichten verarbeiten
            for (const pk of msgs.relay_pubkeys || []) {
                await handleRelayPubkey(pk.from, pk.pubkey);
            }
            for (const c of msgs.relay_ciphers || []) {
                await handleRelayCipher(c.from, c.iv, c.ciphertext);
            }

            // Plaintext-Relay (fuer Browser ohne crypto.subtle, z.B. HTTP auf LAN-IP)
            if ((msgs.relay_messages || []).length > 0) {
                console.log('[Ilija Network] relay_plain empfangen:', msgs.relay_messages.length, 'Nachricht(en) von', [...new Set(msgs.relay_messages.map(r => r.from.slice(0,8)))].join(', '));
            }
            for (const rm of msgs.relay_messages || []) {
                try {
                    registerKnownPeer(rm.from);
                    const msg = JSON.parse(rm.payload);
                    if ((msg.type === 'chat_direct' || msg.type === 'chat_broadcast') && onChatMessage) {
                        if (seenOrAdd(msg.msg_id)) continue;  // Belt-and-Suspenders-Dedup
                        // Das Schmalband-Kennzeichen aus dem UMSCHLAG (rm) —
                        // nicht aus der Nutzlast. Bis 04.08.2026 stand hier
                        // nur `nachrichtAnnehmen(msg)`: Dieser Weg warf den
                        // vertrauenswuerdigen Server-Vermerk weg, waehrend der
                        // Zwilling in pollExternal() ihn auswertete. Dieselbe
                        // Funknachricht wurde dadurch je nach Server anders
                        // beschriftet — genau die Ungereimtheit aus §3.1, hier
                        // ist ihre Ursache.
                        if (!nachrichtAnnehmen(msg, rm.schmalband === true)) continue;
                        // A10: Weitergabe an die eigenen Nachbarn. Muss in
                        // JEDEM relay_messages-Handler stehen — die Bruecke
                        // speist in den LOKALEN Server ein, und der wird von
                        // dieser Schleife abgefragt, nicht von pollExternal().
                        if (schmalbandWeitergabeErlaubt(msg)) {
                            weiterreichen(msg, rm.from, SCHMALBAND_TTL);
                        }
                        if (learnNickname(rm.from, msg.sender_name)) notifyUpdate();
                        onChatMessage(rm.from, msg);
                    } else if (onPeerMessage) {
                        onPeerMessage(rm.from, msg);
                    }
                } catch(e) {
                    console.warn('[Ilija Network] relay_plain-Nachricht konnte nicht verarbeitet werden:', e);
                }
            }

        } catch (e) {
            // Netzwerkfehler beim Polling — still ignorieren
        }

        // Externe Server ebenfalls pollen — hält Registrierung lebendig und
        // entdeckt Peers die nach dem Start beigetreten sind.
        for (const [sigUrl] of externalPeerIds) {
            pollExternal(sigUrl).catch(() => {});
        }

        // Alle 30s nach neu erschienenen Sticks im lokalen Netz suchen.
        // So werden Sticks die nach dem Start auftauchen automatisch eingebunden.
        const now = Date.now();
        if (now - _nearbyLastCheck > 30000) {
            _nearbyLastCheck = now;
            loadNearby().catch(() => {});
        }
    }

    async function heartbeat() {
        if (!myId) return;
        try {
            await signal('heartbeat', { peer_id: myId, capabilities,
                                        nickname: myNickname, session: sitzung });
        } catch (e) {}

        // Registrierung bei externen Servern erneuern (läuft sonst nach 60s ab)
        for (const [sigUrl, myExternalId] of externalPeerIds) {
            fetch(`${sigUrl}?action=heartbeat`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ peer_id: myExternalId, capabilities,
                                       nickname: myNickname,
                                       session: externalSessions.get(sigUrl) || '' })
            }).catch(() => {});
        }
    }

    // --- WebRTC Verbindungsaufbau ---

    async function connectToPeer(peerId, peerCapabilities) {
        registerKnownPeer(peerId);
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
        registerKnownPeer(fromId);
        const existing = peers.get(fromId);

        // Dieselbe Wartezeit wie beim eigenen Verbindungsaufbau — sonst
        // umgehen sich zwei Seiten gegenseitig die Bremse: A wartet brav,
        // aber B schickt trotzdem sofort ein neues Angebot, A nimmt es an,
        // und die Schleife geht munter weiter.
        if (!existing) {
            const failedAt = lastFailure.get(fromId);
            if (failedAt && Date.now() - failedAt < RECONNECT_COOLDOWN) {
                log(`Angebot von ${fromId.slice(0,8)} ignoriert — Cooldown laeuft noch.`);
                return;
            }
        }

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
        registerKnownPeer(fromId);
        const p = peers.get(fromId);
        if (!p) return;
        const answer = JSON.parse(sdpJson);
        try {
            await p.conn.setRemoteDescription(new RTCSessionDescription(answer));
        } catch(e) {}
        pendingOffers.delete(fromId);
    }

    async function handleIce(fromId, candidateJson) {
        registerKnownPeer(fromId);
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

            // Capabilities austauschen + bekannte öffentliche Signaling-Server teilen (Gossip)
            const knownServers = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
            channel.send(JSON.stringify({ type: 'hello', capabilities, node_id: myId, nickname: myNickname, known_servers: knownServers }));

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
                    // Nur uebernehmen wenn das Feld ueberhaupt mitkam: ein
                    // hello ohne nickname (alter Peer, oder updateCapabilities
                    // vor dem Setzen des Namens) darf einen bereits bekannten
                    // Namen nicht auf leer zuruecksetzen.
                    if (typeof msg.nickname === 'string') {
                        const n = msg.nickname.trim().slice(0, 20);
                        if (n) knownPeerNicknames.set(peerId, n);
                        else   knownPeerNicknames.delete(peerId);
                    }
                    // Gossip: neue öffentliche Signaling-Server in den eigenen Cache mergen
                    if (msg.known_servers?.length) {
                        const cached = JSON.parse(localStorage.getItem(BOOTSTRAP_CACHE_KEY) || '[]');
                        const merged = [...new Set([...cached, ...msg.known_servers])];
                        localStorage.setItem(BOOTSTRAP_CACHE_KEY, JSON.stringify(merged));
                    }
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

                // OWLP v13-kompatible Chat-Nachrichten (Mensch-zu-Mensch, §13)
                // Feldnamen bewusst wie im übrigen v1-Code flach gehalten
                // (from/to statt src/dst), damit alte Peers, die diesen
                // Codepfad noch nicht kennen, die Nachricht einfach über
                // onPeerMessage sehen und ignorieren können.
                if (msg.type === 'chat_direct' || msg.type === 'chat_broadcast') {
                    if (msg.type === 'chat_direct' && msg.to && msg.to !== myId) {
                        // nicht für uns — nur relevant, falls wir künftig
                        // selbst als Zwischenknoten weiterleiten (aktuell:
                        // v1 verbindet sich direkt, kein Multi-Hop nötig)
                        return;
                    }
                    // Schon gesehen: weder anzeigen noch weiterreichen. Diese
                    // eine Zeile verhindert, dass Nachrichten im Netz kreisen —
                    // sie ist der eigentliche Schutz gegen Endlosschleifen,
                    // nicht der Hop-Zaehler.
                    if (seenOrAdd(msg.msg_id)) return;
                    if (!nachrichtAnnehmen(msg)) return;

                    // Weiterreichen, bevor wir uns mit der Anzeige aufhalten:
                    // Nachbarn sollen die Nachricht so frueh wie moeglich
                    // bekommen.
                    if (msg.type === 'chat_broadcast' && msg.verifiziert) {
                        weiterreichen(msg, peerId);
                    } else if (schmalbandWeitergabeErlaubt(msg)) {
                        // A10: Funknachrichten kommen ohne Signatur an und
                        // duerfen trotzdem weiter — eng begrenzt, mit Deckel.
                        weiterreichen(msg, peerId, SCHMALBAND_TTL);
                    }

                    if (learnNickname(msg.from || peerId, msg.sender_name)) notifyUpdate();
                    if (onChatMessage) onChatMessage(peerId, msg);
                    return;
                }

                if (onPeerMessage) onPeerMessage(peerId, msg);
            } catch(e) {}
        };
    }

    const RECONNECT_COOLDOWN = 15000;  // Mindestabstand zwischen Verbindungsversuchen zum selben Peer
    const lastFailure = new Map();     // peerId -> Zeitpunkt des letzten Fehlschlags

    function setupConnection(conn, peerId) {
        conn.onconnectionstatechange = () => {
            if (conn.connectionState === 'failed' || conn.connectionState === 'disconnected') {
                peers.delete(peerId);
                pendingOffers.delete(peerId);
                lastFailure.set(peerId, Date.now());
                log(`Verbindung zu ${peerId.slice(0,8)} getrennt (${conn.connectionState}) — ` +
                    `naechster Versuch fruehestens in ${RECONNECT_COOLDOWN/1000}s`);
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
        sendChatDirect,
        broadcastChat,
        onChat,
        requestCompute,
        requestComputePublic,
        requestComputePrivate,
        setPrivateSharing,
        getPrivateSharing,
        getStats,
        updateCapabilities,
        setNickname,
        TASK_TYPE,
        // Zustellung: Wer eine Nachricht abschickt, soll erfahren, wenn sie
        // nirgends angekommen ist — nicht nur in der Konsole.
        onUnzustellbar: (handler) => { onUnzustellbar = handler; },
        istUnzustellbar: (msgId) => unzustellbar.has(msgId),
        onComputeRequest: null,
        // Transport-Schicht: alternative Übertragungswege registrieren
        // Beispiel: IlijaNetwork.registriereTransport(new MeshtasticTransport(...))
        registriereTransport: (t) => transportBus.registriere(t),
        transportBus,
    };

})();

export default IlijaNetwork;
