const { RealV1Transport } = require('./v1_webrtc_gateway.js');

async function main() {
    require('./mock_signaling.js');
    await new Promise(r => setTimeout(r, 500));

    console.log('\n--- Gateway startet (registriert sich, wie ein echter Peer) ---');
    const gateway = new RealV1Transport('http://127.0.0.1:15980', ['meshbridge']);
    let gatewayGotMessage = null;
    gateway.onV1Message((peerId, msg) => { gatewayGotMessage = { peerId, msg }; });
    await gateway.start();

    console.log('\n--- Simulierter "Browser" startet (dieselbe Klasse, andere Rolle) ---');
    const browser = new RealV1Transport('http://127.0.0.1:15980', ['viewer']);
    let browserGotMessage = null;
    browser.onV1Message((peerId, msg) => { browserGotMessage = { peerId, msg }; });
    await browser.start();

    console.log('\n--- Warte auf automatische Verbindungsaufnahme (wie echte network.js) ---');
    let channelOpen = false;
    for (let i = 0; i < 20; i++) {
        await new Promise(r => setTimeout(r, 1000));
        const gp = [...gateway.peers.values()][0];
        const bp = [...browser.peers.values()][0];
        console.log(`  t=${i + 1}s  Gateway-Peer-Status: ${gp?.state || '—'} (channel: ${gp?.channel?.readyState || '—'})   Browser-Peer-Status: ${bp?.state || '—'} (channel: ${bp?.channel?.readyState || '—'})`);
        if (gp?.channel?.readyState === 'open' && bp?.channel?.readyState === 'open') {
            channelOpen = true;
            break;
        }
    }
    if (!channelOpen) {
        console.log('\nKanal ist nach 20s nicht auf "open" gegangen — echtes ICE/ Verbindungsproblem, kein Test-Skript-Fehler.');
    }

    console.log(`Gateway kennt ${gateway.peers.size} Peer(s), Browser kennt ${browser.peers.size} Peer(s)`);

    console.log('\n--- Gateway sendet eine Nachricht an den Browser-Peer (broadcastToV1) ---');
    gateway.broadcastToV1({ type: 'chat_broadcast', from: 'gateway-test', channel: 'meshtastic', text: 'Nachricht aus dem LoRa-Netz' });

    await new Promise(r => setTimeout(r, 1500));

    console.log('\n--- Ergebnis ---');
    console.log('Browser empfangen:', browserGotMessage);

    const ok = browserGotMessage && browserGotMessage.msg.text === 'Nachricht aus dem LoRa-Netz';
    console.log(ok ? '\nBESTANDEN: echte WebRTC-Verbindung ueber Signaling-Vertrag, Nachricht kam an'
                    : '\nFEHLGESCHLAGEN');
    process.exit(ok ? 0 : 1);
}

main().catch(e => { console.error('FEHLER:', e); process.exit(1); });
