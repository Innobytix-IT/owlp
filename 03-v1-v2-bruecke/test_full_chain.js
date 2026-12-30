const { Gateway } = require('./gateway.js');
const { RealV1Transport } = require('./v1_webrtc_gateway.js');

async function main() {
    require('./mock_signaling.js');
    await new Promise(r => setTimeout(r, 500));

    console.log('--- v1<->v2-Gateway startet (echtes WebRTC + echtes OWLP-v2-TCP) ---');
    const v1 = new RealV1Transport('http://127.0.0.1:15980', ['meshbridge']);
    const gw = new Gateway('127.0.0.1', 15962, 'node-fullchain-gw', v1);
    await gw.start();     // v2-Seite: TCP zu owlp2d.py
    await v1.start();     // v1-Seite: Anmeldung bei (Mock-)signaling.php

    console.log('\n--- Simulierter Browser-Besucher verbindet sich (echtes WebRTC) ---');
    const browser = new RealV1Transport('http://127.0.0.1:15980', ['viewer']);
    let browserSawChat = null;
    browser.onV1Message((peerId, msg) => {
        if (msg.type === 'chat_broadcast') browserSawChat = msg;
    });
    await browser.start();

    console.log('\n--- Warte auf echten WebRTC-Verbindungsaufbau ---');
    for (let i = 0; i < 20; i++) {
        await new Promise(r => setTimeout(r, 1000));
        const bp = [...browser.peers.values()][0];
        if (bp?.channel?.readyState === 'open') { console.log(`  verbunden nach ${i + 1}s`); break; }
    }

    console.log('\n--- Simuliere: Nachricht kommt aus dem LoRa/Meshtastic-Netz an owlp2d.py an ---');
    // Direkt eine chat_broadcast-Umschlag ins v2-Mesh einspeisen, wie es
    // meshtastic_bridge.py tun wuerde — der Gateway soll sie automatisch
    // zum Browser durchreichen.
    gw._fromV2({
        v: 2, type: 'chat_broadcast', msg_id: 'test123',
        src: 'node-meshbridge-simuliert', dst: '*', ttl: 8,
        body: { channel: 'meshtastic', sender_name: '!7efeee00', text: 'Hilfe benoetigt am Sammelpunkt' },
    });

    await new Promise(r => setTimeout(r, 1500));

    console.log('\n--- Ergebnis ---');
    console.log('Browser hat empfangen:', browserSawChat);
    const ok = browserSawChat && browserSawChat.text === 'Hilfe benoetigt am Sammelpunkt';
    console.log(ok
        ? '\nBESTANDEN: LoRa-Nachricht -> v2-Mesh -> Gateway -> echtes WebRTC -> Browser-Besucher'
        : '\nFEHLGESCHLAGEN');
    process.exit(ok ? 0 : 1);
}

main().catch(e => { console.error('FEHLER:', e); process.exit(1); });
