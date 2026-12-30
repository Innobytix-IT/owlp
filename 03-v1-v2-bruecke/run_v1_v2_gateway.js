/**
 * run_v1_v2_gateway.js — startet die echte v1<->v2-Bruecke
 *
 * Voraussetzung: owlp2d.py laeuft bereits (z.B. neben meshtastic_bridge.py,
 * beide am selben oder verbundenen v2-Mesh).
 *
 * Verwendung:
 *   node run_v1_v2_gateway.js \
 *       --signaling https://innobytix-it.de/eulennetzwerk/signaling.php \
 *       --owlp-port 4712
 *
 * Dieser Prozess braucht KEINEN eigenen Platz auf deinem Webserver —
 * er läuft auf demselben Rechner wie owlp2d.py (dein PC, ein Pi, ein
 * separater kleiner Server) und meldet sich bei deiner echten
 * signaling.php einfach wie ein ganz normaler Browser-Besucher an.
 */

const { Gateway } = require('./gateway.js');
const { RealV1Transport } = require('./v1_webrtc_gateway.js');

function arg(name, fallback) {
    const i = process.argv.indexOf(`--${name}`);
    return i !== -1 ? process.argv[i + 1] : fallback;
}

async function main() {
    const signalingUrl = arg('signaling');
    if (!signalingUrl) {
        console.error('Fehlt: --signaling <URL zu deiner signaling.php>');
        process.exit(1);
    }
    const owlpHost = arg('owlp-host', '127.0.0.1');
    const owlpPort = parseInt(arg('owlp-port', '4712'), 10);

    const nickname = arg('nickname', '');

    // Stabile Kennung ueber Neustarts hinweg (CLAUDE.md §5). Liegt neben dem
    // Skript, damit mehrere Bruecken auf einer Maschine sich nicht ins
    // Gehege kommen — jede in ihrem eigenen Verzeichnis.
    const fs      = require('fs');
    const path    = require('path');
    const idDatei = arg('id-datei', path.join(__dirname, '.owlp_node_id'));
    let stabileId = '';
    try {
        stabileId = fs.readFileSync(idDatei, 'utf8').trim();
    } catch (e) { /* erste Ausfuehrung */ }
    if (!/^[0-9a-f]{32}$/.test(stabileId)) {
        stabileId = require('crypto').randomBytes(16).toString('hex');
        try {
            fs.writeFileSync(idDatei, stabileId + String.fromCharCode(10), { mode: 0o600 });
            console.log(`[v1-Gateway] Neue stabile Kennung angelegt: ${idDatei}`);
        } catch (e) {
            console.error(`[v1-Gateway] Kennung nicht speicherbar (${e.message}) — ` +
                          `der Knoten bekommt nach jedem Neustart eine neue ID.`);
            stabileId = '';
        }
    }

    const nodeId = stabileId ? `node-gw-${stabileId.slice(0, 6)}`
                             : `node-gw-${require('crypto').randomBytes(3).toString('hex')}`;

    const v1 = new RealV1Transport(signalingUrl, ['meshbridge'], nickname, stabileId);
    const gw = new Gateway(owlpHost, owlpPort, nodeId, v1);

    console.log(`Verbinde v2-Seite mit owlp2d.py auf ${owlpHost}:${owlpPort}...`);
    await gw.start();
    console.log(`Verbinde v1-Seite mit ${signalingUrl}...`);
    await v1.start();
    console.log('\nBrücke läuft. Website-Besucher, die dem Mesh beitreten, ' +
                'verbinden sich automatisch — genau wie mit jedem anderen Peer.');

    process.on('SIGINT', () => { console.log('\nBeende...'); process.exit(0); });
}

main().catch(e => { console.error('Fehler beim Start:', e); process.exit(1); });
