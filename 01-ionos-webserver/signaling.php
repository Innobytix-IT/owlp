<?php
// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * Ilija Network — WebRTC Signaling Server
 *
 * Transaktionales Dateihandling via flock(LOCK_EX) auf peers_data.json.
 * Cleanup mit 15s Cooldown reduziert I/O auf Shared Hosting.
 * Heartbeat re-registriert Peers die durch Timeout gelöscht wurden.
 */

error_reporting(0);
ini_set('display_errors', '0');

// CLI-Aufruf für Hintergrund-Cache-Refresh
if (PHP_SAPI === 'cli' && ($argv[1] ?? '') === 'fed_cache_refresh') {
    // Konstanten noch nicht definiert — direkt definieren und ausführen
    define('FEDERATION_FILE',     __DIR__ . '/federation_data.json');
    define('FEDERATION_TIMEOUT',  300);
    define('FED_HTTP_TIMEOUT',    3);
    define('FED_PEER_CACHE_FILE', __DIR__ . '/federation_peers_cache.json');
    $partners = file_exists(FEDERATION_FILE)
        ? (json_decode(file_get_contents(FEDERATION_FILE), true) ?: [])
        : [];
    $cutoff = time() - FEDERATION_TIMEOUT;
    $peers  = [];
    foreach ($partners as $url => $p) {
        if (($p['last_seen'] ?? 0) < $cutoff) continue;
        $ctx = stream_context_create(['http' => ['timeout' => FED_HTTP_TIMEOUT, 'ignore_errors' => true]]);
        $raw = @file_get_contents($url . '?action=peers&fed_hop=1', false, $ctx);
        if ($raw) {
            $res = json_decode($raw, true);
            foreach ($res['peers'] ?? [] as $rp) {
                $rp['fed_origin'] = $url;
                $peers[] = $rp;
            }
        }
    }
    file_put_contents(FED_PEER_CACHE_FILE, json_encode(['ts' => time(), 'peers' => $peers]));
    exit(0);
}

header('Content-Type: application/json');
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: POST, GET, OPTIONS');
header('Access-Control-Allow-Headers: Content-Type');

if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') { exit(); }

define('PEERS_FILE',        __DIR__ . '/peers_data.json');
define('PEER_TIMEOUT',      60);   // Sekunden bis Peer als tot gilt
define('CLEANUP_COOLDOWN',  15);  // Cleanup max alle 15s
define('POSTFACH_FILE',     __DIR__ . '/postfach_data.json');
define('REGISTRY_FILE',     __DIR__ . '/registry.json');  // discovery.py schreibt hier Stick-Liste
define('POSTFACH_TTL',      24 * 3600);
define('POSTFACH_JE_PEER',  100);
define('POSTFACH_GESAMT',   5000);

// --- Federation (Stick-zu-Stick) ---
define('FEDERATION_FILE',      __DIR__ . '/federation_data.json');
define('FEDERATION_TIMEOUT',   300);  // Partner gilt nach 5 min als ausgefallen
define('FED_HTTP_TIMEOUT',     3);    // max. Sekunden pro HTTP-Request an Partner
define('FED_PEER_CACHE_FILE',  __DIR__ . '/federation_peers_cache.json');
define('FED_PEER_CACHE_TTL',   30);   // Cache-Peer-Liste 30s, dann im Hintergrund aktualisieren

// Peer-IDs sind der Fingerabdruck eines Ed25519-Schlüssels: die vorderen
// 16 Byte des SHA-512 über den öffentlichen Schlüssel, hexadezimal.
// Früher waren es 8 zufällige Byte, die sich der Client aussuchen durfte —
// damit konnte jeder eine fremde ID beanspruchen, sobald deren Inhaber
// offline war.
define('ID_BYTES', 16);

/**
 * Ist das eine zulässige Peer-ID?
 *
 * Erlaubt sind alle real vorkommenden Formen: 32 Hex-Zeichen (Browser-
 * Fingerabdruck), `node-<hex>` (owlp2d.py) sowie die virtuellen IDs der
 * Brücken (`node-mt-…`, `node-sb-…`, `node-ab-…`, `node-gw-…`).
 *
 * Der Zweck ist nicht Echtheit — dafür gibt es die Signatur — sondern
 * Unschädlichkeit. Bis 08/2026 nahm `heartbeat` jede Zeichenkette als
 * Peer-ID an und legte sie als Schlüssel im Zustand ab. Über `?action=peers`
 * ging sie an alle Clients und landete dort unmaskiert in einem
 * HTML-Datenattribut: ein einzelner unauthentifizierter POST genügte für
 * Skriptausführung im Browser jedes Besuchers.
 */
function ist_gueltige_peer_id($id) {
    return is_string($id) && $id !== '' && preg_match('/^[A-Za-z0-9_-]{1,64}$/', $id) === 1;
}

/**
 * Darf dieser Aufrufer im Namen von $peer_id handeln?
 *
 * `poll` holt die Warteschlange eines Knotens ab **und leert sie**. Ohne
 * Nachweis konnte damit jeder, der eine Peer-ID kennt — und die gibt
 * `?action=peers` an jeden heraus —, fremde Post abgreifen und die
 * Zustellung zuverlässig verhindern, ohne dass es auffällt. Dasselbe galt
 * für `heartbeat`, das Anzeigename und Fähigkeiten eines lebenden Knotens
 * überschreibt.
 *
 * Der Nachweis ist ein Sitzungsgeheimnis, das `register` ausgibt.
 *
 * Übergang: Knoten ohne hinterlegtes Geheimnis (ältere Clients, oder per
 * `heartbeat` neu angelegt) verhalten sich wie bisher. Wer sich einmal mit
 * Geheimnis angemeldet hat, ist ab dann geschützt.
 */
function sitzung_ok($state, $peer_id, $input) {
    if (!isset($state[$peer_id])) return true;          // neu → wird angelegt
    $hinterlegt = (string)($state[$peer_id]['session'] ?? '');
    if ($hinterlegt === '') return true;                // Altbestand
    return hash_equals($hinterlegt, (string)($input['session'] ?? ''));
}

/**
 * Zugang zur Schmalband-Brücke.
 *
 * Zwei Aktionen gehören allein der Brücke (meshtastic_bridge.py), nicht den
 * Browsern:
 *
 *   bruecke               speist Nachrichten ins Netz ein — mit gesetztem
 *                         Schmalband-Kennzeichen, der Empfänger setzt
 *                         daraufhin die Signaturprüfung aus
 *   bruecke_raus abholen  leert die Browser→LoRa-Warteschlange
 *
 * Ausgenommen ist `bruecke_raus ablegen`: Das rufen die Browser selbst auf,
 * wenn sie Richtung Funk senden.
 *
 * Regel: Loopback ist immer erlaubt — so läuft der Genesis-Stick, dort sitzt
 * die Brücke auf demselben Gerät. Für eine entfernte Brücke (der übliche Fall
 * bei Ionos) legt man `bruecke_token.txt` neben diese Datei; dann ist genau
 * dieses Geheimnis nötig, als Kopfzeile X-OWLP-Bruecke oder Feld "token".
 *
 * Ohne diese Schranke konnte jeder die Signaturprüfung aller Empfänger
 * aushebeln, indem er einfach `?action=bruecke` aufrief.
 */
function bruecke_erlaubt($input) {
    $adresse = $_SERVER['REMOTE_ADDR'] ?? '';
    if (in_array($adresse, ['127.0.0.1', '::1'], true)) return true;

    $pfad  = __DIR__ . '/bruecke_token.txt';
    $token = file_exists($pfad) ? trim((string)@file_get_contents($pfad)) : '';
    if ($token === '') return false;   // kein Geheimnis hinterlegt → nur lokal

    $kopf = $_SERVER['HTTP_X_OWLP_BRUECKE'] ?? '';
    if (hash_equals($token, (string)$kopf)) return true;
    return hash_equals($token, (string)($input['token'] ?? ''));
}

function bruecke_ablehnen() {
    http_response_code(403);
    echo json_encode(['ok' => false,
                      'fehler' => 'Bruecken-Endpunkt: nur lokal oder mit Token']);
}

/**
 * Federation-Endpunkte schuetzen -- dieselbe Schranke wie fuer die Bruecke.
 *
 * `fed_register` schrieb bis zum 01.09.2026 OHNE jede Pruefung in die
 * Partnerliste. Wer sich eintrug, bekam ueber `channel_route` jede Nachricht
 * aus `national`/`global` weitergereicht -- mit Absender-ID, Name, Text und
 * Zeitstempel. Oeffentliche Kanaele reisen ueber relay_plain im KLARTEXT, ein
 * Partner liest sie also mit. Mehrere Eintraege waren zugleich ein
 * Verstaerker: eine Anfrage, beliebig viele ausgehende.
 *
 * `fed_peers` gab die Partnerliste zusaetzlich an jeden heraus -- eine
 * Auskunft ueber die Netztopologie.
 *
 * Gemessen am 01.09.2026 gegen die Live-Instanz: Beide Aktionen antworteten
 * ohne Anmeldung, die Partnerliste war LEER. Nie ausgenutzt, aber offen.
 *
 * Die Schranke ist bewusst dieselbe wie bei der Bruecke (`bruecke_erlaubt`):
 * Loopback immer, sonst `bruecke_token.txt`. Federation zwischen zwei Servern
 * ist eine Vertrauensentscheidung -- ein geteiltes Geheimnis ist genau die
 * richtige Form dafuer. Offene Anmeldung war es nicht.
 */
function federation_ablehnen() {
    http_response_code(403);
    echo json_encode(['ok' => false,
                      'fehler' => 'Federation-Endpunkt: nur lokal oder mit Token']);
}


/** Peer-ID aus dem öffentlichen Schlüssel ableiten ('' bei Unsinn). */
function id_aus_pubkey($pubkey_hex) {
    // Schlüssel und Signaturen sind hexadezimal, nicht Base64 — OWLP soll
    // sich von einem Papierausdruck neu bauen lassen (Spec §13.5).
    $roh = @hex2bin((string)$pubkey_hex);
    if ($roh === false || strlen($roh) !== 32) return '';
    return bin2hex(substr(hash('sha512', $roh, true), 0, ID_BYTES));
}

/** Ein Feld der Signaturbasis: Byte-Länge, Doppelpunkt, Inhalt. */
function sig_feld($wert) {
    $s = (string)$wert;
    return strlen($s) . ':' . $s;   // strlen zählt Bytes — passend zu identity.js
}

/**
 * Prüft den Besitznachweis zum Schlüssel. Der Zeitstempel begrenzt die
 * Gültigkeit, damit ein mitgeschnittener Nachweis nicht später
 * wiederverwendet werden kann.
 */
function pruefe_anmeldung($pubkey_hex, $ts, $sig_hex) {
    if (!function_exists('sodium_crypto_sign_verify_detached')) {
        // Ohne libsodium ist der Nachweis nicht prüfbar — dann gilt er als
        // NICHT erbracht.
        //
        // Bis 08/2026 stand hier `return true`. Die Begründung war, die
        // eigentliche Sicherheit liege bei den Empfängern: Eine besetzte ID
        // nütze ohne den privaten Schlüssel nichts, weil sich unter ihr
        // keine gültige Nachricht verschicken lässt. Das greift zu kurz —
        // wer eine fremde ID besetzt, **empfängt deren Post** (jede
        // relay_cipher/relay_message an diese ID landet bei ihm) und sperrt
        // den rechtmäßigen Inhaber aus.
        //
        // PHP bringt libsodium seit 7.2 mit. Fehlt es doch, soll der Dienst
        // das sagen, statt still durchzuwinken.
        error_log('OWLP: sodium_crypto_sign_verify_detached fehlt — '
                . 'Anmeldungen mit Schlüssel werden abgelehnt. '
                . 'PHP-Erweiterung sodium aktivieren.');
        return false;
    }
    $pub = @hex2bin((string)$pubkey_hex);
    $sig = @hex2bin((string)$sig_hex);
    if ($pub === false || strlen($pub) !== 32) return false;
    if ($sig === false || strlen($sig) !== 64) return false;
    if (abs(round(microtime(true) * 1000) - (float)$ts) > 120000) return false;
    $basis = 'owlp-reg-v1' . sig_feld($pubkey_hex) . sig_feld(sprintf('%.0f', (float)$ts));
    try {
        return sodium_crypto_sign_verify_detached($sig, $basis, $pub);
    } catch (Throwable $e) {
        return false;
    }
}

$action = $_GET['action'] ?? '';
$input  = json_decode(file_get_contents('php://input'), true) ?? [];

// Wie `methode` gelesen wird — an EINER Stelle, für Schranke und Handler
// gemeinsam.
//
// Warum das eine eigene Funktion ist: Bis 2026-08-04 las die Schranke unten
// nur `$input['methode']` (den JSON-Body), der Handler bei `bruecke_raus`
// aber `$input['methode'] ?? $_GET['methode']`. Damit ließ sich die
// H8-Absicherung mit einem Query-Parameter umgehen:
//
//     GET signaling.php?action=bruecke_raus&methode=abholen
//
// Die Schranke sah einen leeren Body und ließ durch; der Handler sah den
// Query-Parameter und leerte die Browser→Funk-Warteschlange. Jeder im Netz
// konnte damit ausgehende Funknachrichten abgreifen und verschwinden lassen
// — ohne Fehlermeldung, der Absender sah "gesendet".
//
// Die Lehre ist allgemeiner als der Fall: Prüfung und Ausführung müssen
// dieselbe Quelle lesen. Zwei Stellen, die "dasselbe" Feld auslesen, driften
// auseinander — und die Lücke sitzt genau in der Differenz.
function methode_lesen($input) {
    return (string)($input['methode'] ?? $_GET['methode'] ?? 'ablegen');
}

// Brücken-Aktionen vor dem Verteiler abfangen — an einer Stelle, damit kein
// Zweig sie versehentlich offen lässt.
$ist_bruecke = ($action === 'bruecke')
    || ($action === 'bruecke_raus_abholen')
    || ($action === 'bruecke_raus' && methode_lesen($input) === 'abholen');
if ($ist_bruecke && !bruecke_erlaubt($input)) {
    bruecke_ablehnen();
    exit;
}

// Federation-Aktionen an derselben Stelle abfangen. Siehe federation_ablehnen()
// darueber -- bis 01.09.2026 konnte sich jeder als Partner eintragen und
// bekam damit den ueberregionalen Verkehr im Klartext zugestellt.
$ist_federation = ($action === 'fed_register') || ($action === 'fed_peers');
if ($ist_federation && !bruecke_erlaubt($input)) {
    federation_ablehnen();
    exit;
}


switch ($action) {

    case 'register':
        $capabilities  = $input['capabilities'] ?? [];
        $pubkey  = (string)($input['pubkey'] ?? '');
        $peer_id = id_aus_pubkey($pubkey);

        if ($peer_id !== '') {
            // Die ID wird aus dem Schlüssel berechnet, nicht vom Client
            // übernommen. Eine fremde ID zu beanspruchen setzt damit den
            // passenden privaten Schlüssel voraus.
            if (!pruefe_anmeldung($pubkey, $input['reg_ts'] ?? 0, (string)($input['reg_sig'] ?? ''))) {
                echo json_encode(['ok' => false, 'error' => 'Anmeldenachweis ungueltig']);
                break;
            }
        } else {
            // Älterer Knoten ohne Schlüssel: bekommt eine zufällige ID und
            // darf mitreden, seine Nachrichten gelten bei den anderen aber
            // als ungeprüft.
            $preferred = (string)($input['preferred_id'] ?? '');
            $state_now = json_decode(file_exists(PEERS_FILE) ? file_get_contents(PEERS_FILE) : '{}', true) ?: [];
            $frei = $preferred
                && preg_match('/^[0-9a-f]{' . (ID_BYTES * 2) . '}$/', $preferred)
                && (!isset($state_now[$preferred]) || $state_now[$preferred]['heartbeat'] < time() - PEER_TIMEOUT);
            $peer_id = $frei ? $preferred : bin2hex(random_bytes(ID_BYTES));
        }

        $nickname = mb_substr((string)($input['nickname'] ?? ''), 0, 20);
        $session  = bin2hex(random_bytes(16));
        update_state(function(&$state) use ($peer_id, $capabilities, $nickname, $pubkey, $session) {
            $state[$peer_id] = [
                'id'           => $peer_id,
                'capabilities' => $capabilities,
                'nickname'     => $nickname,
                'pubkey'       => $pubkey,
                'session'      => $session,
                'joined'       => time(),
                'heartbeat'    => time(),
                'offers'        => [],
                'answers'       => [],
                'ice'           => [],
                'relay_pubkeys' => [],
                'relay_ciphers' => [],
                'relay_messages' => []
            ];
        });
        echo json_encode(['ok' => true, 'peer_id' => $peer_id, 'session' => $session]);
        break;

    case 'heartbeat':
        $peer_id      = $input['peer_id'] ?? '';
        $capabilities = $input['capabilities'] ?? [];
        if (!ist_gueltige_peer_id($peer_id)) {
            echo json_encode(['ok' => false, 'error' => 'Ungueltige peer_id']);
            break;
        }
        // Feld-Praesenz merken, nicht Leerheit — sonst liesse sich ein
        // gesetzter Name nie wieder loeschen.
        $nick_set = array_key_exists('nickname', $input);
        $nickname = mb_substr((string)($input['nickname'] ?? ''), 0, 20);
        if (!sitzung_ok(get_state(), $peer_id, $input)) {
            echo json_encode(['ok' => false, 'error' => 'Sitzung ungueltig']);
            break;
        }
        $sess_neu = (string)($input['session'] ?? '');
        update_state(function(&$state) use ($peer_id, $capabilities, $nickname, $nick_set, $sess_neu) {
            if (isset($state[$peer_id])) {
                $state[$peer_id]['heartbeat']    = time();
                $state[$peer_id]['capabilities'] = $capabilities ?: $state[$peer_id]['capabilities'];
                if ($nick_set) { $state[$peer_id]['nickname'] = $nickname; }
            } else {
                // Peer durch Timeout gelöscht — automatisch neu registrieren.
                // Das mitgeschickte Sitzungsgeheimnis wird dabei übernommen,
                // damit der rechtmäßige Knoten nach einem Timeout geschützt
                // bleibt, ohne sich neu anmelden zu müssen.
                $state[$peer_id] = [
                    'id'            => $peer_id,
                    'capabilities'  => $capabilities,
                    'nickname'      => $nickname,
                    'session'       => $sess_neu,
                    'joined'        => time(),
                    'heartbeat'     => time(),
                    'offers'        => [],
                    'answers'       => [],
                    'ice'           => [],
                    'relay_pubkeys' => [],
                    'relay_ciphers' => [],
                    'relay_messages' => []
                ];
            }
        });
        echo json_encode(['ok' => true]);
        break;

    case 'peers':
        $my_id   = $_GET['peer_id'] ?? '';
        $fed_hop = !empty($_GET['fed_hop']);  // verhindert Schleife
        $all     = get_state();
        $result  = [];
        foreach ($all as $id => $p) {
            if ($id !== $my_id) {
                $result[] = [
                    'id'           => $p['id'],
                    'capabilities' => $p['capabilities'],
                    'nickname'     => $p['nickname'] ?? '',
                    'pubkey'       => $p['pubkey'] ?? '',
                    'joined'       => $p['joined'],
                    'fed_origin'   => null,  // lokal
                ];
            }
        }
        // Federation: Peers aus Cache dazuholen (nie live blockieren)
        if (!$fed_hop) {
            $lokale_ids = array_keys($all);
            foreach (fed_peer_cache_laden() as $rp) {
                if (!in_array($rp['id'] ?? '', $lokale_ids, true)) {
                    $result[] = $rp;
                }
            }
            // Cache im Hintergrund auffrischen wenn veraltet
            fed_peer_cache_auffrischen_wenn_noetig();
        }
        echo json_encode(['ok' => true, 'peers' => $result, 'total' => count($result)]);
        break;

    case 'offer':
        $from    = $input['from'] ?? '';
        $to      = $input['to']   ?? '';
        $sdp     = $input['sdp']  ?? '';
        $fed_hop = !empty($input['_fed_hop']);
        if (!$sdp || !ist_gueltige_peer_id($from) || !ist_gueltige_peer_id($to)) {
            echo json_encode(['ok' => false]); break;
        }
        $gefunden = update_state(function(&$state) use ($from, $to, $sdp) {
            if (!isset($state[$to])) return false;
            $state[$to]['offers'][] = ['from' => $from, 'sdp' => $sdp, 'ts' => time()];
            $state[$to]['offers']   = array_slice($state[$to]['offers'], -10);
            return true;
        });
        if (!$gefunden && !$fed_hop) fed_forward('offer', $input);
        echo json_encode(['ok' => true]);
        break;

    case 'answer':
        $from    = $input['from'] ?? '';
        $to      = $input['to']   ?? '';
        $sdp     = $input['sdp']  ?? '';
        $fed_hop = !empty($input['_fed_hop']);
        if (!$sdp || !ist_gueltige_peer_id($from) || !ist_gueltige_peer_id($to)) {
            echo json_encode(['ok' => false]); break;
        }
        $gefunden = update_state(function(&$state) use ($from, $to, $sdp) {
            if (!isset($state[$to])) return false;
            $state[$to]['answers'][] = ['from' => $from, 'sdp' => $sdp, 'ts' => time()];
            $state[$to]['answers']   = array_slice($state[$to]['answers'], -10);
            return true;
        });
        if (!$gefunden && !$fed_hop) fed_forward('answer', $input);
        echo json_encode(['ok' => true]);
        break;

    case 'ice':
        $from      = $input['from']      ?? '';
        $to        = $input['to']        ?? '';
        $candidate = $input['candidate'] ?? '';
        $fed_hop   = !empty($input['_fed_hop']);
        if (!$candidate || !ist_gueltige_peer_id($from) || !ist_gueltige_peer_id($to)) {
            echo json_encode(['ok' => false]); break;
        }
        $gefunden = update_state(function(&$state) use ($from, $to, $candidate) {
            if (!isset($state[$to])) return false;
            $state[$to]['ice'][] = ['from' => $from, 'candidate' => $candidate, 'ts' => time()];
            $state[$to]['ice']   = array_slice($state[$to]['ice'], -50);
            return true;
        });
        if (!$gefunden && !$fed_hop) fed_forward('ice', $input);
        echo json_encode(['ok' => true]);
        break;

    // Verschluesselte Rueckfall-Ebene (nur genutzt, wenn die direkte
    // WebRTC-Verbindung nach einigen Sekunden nicht zustande kommt).
    // Dieser Server sieht bei 'relay_pubkey' nur einen oeffentlichen
    // Diffie-Hellman-Schluesselteil (fuer sich bedeutungslos) und bei
    // 'relay_cipher' nur AES-256-GCM-verschluesselten Text — beides
    // kann er nicht entschluesseln, siehe network.js.
    case 'relay_pubkey':
        $from    = $input['from']   ?? '';
        $to      = $input['to']     ?? '';
        $key     = $input['pubkey'] ?? '';
        $fed_hop = !empty($input['_fed_hop']);
        if (!$key || !ist_gueltige_peer_id($from) || !ist_gueltige_peer_id($to)) {
            echo json_encode(['ok' => false]); break;
        }
        $gefunden = update_state(function(&$state) use ($from, $to, $key) {
            if (!isset($state[$to])) return false;
            $state[$to]['relay_pubkeys'][] = ['from' => $from, 'pubkey' => $key, 'ts' => time()];
            $state[$to]['relay_pubkeys']   = array_slice($state[$to]['relay_pubkeys'], -20);
            return true;
        });
        if (!$gefunden && !$fed_hop) fed_forward('relay_pubkey', $input);
        echo json_encode(['ok' => true]);
        break;

    /*
     * Klartext-Rueckfallebene — das Gegenstueck zu relay_cipher fuer Peers
     * ohne `crypto.subtle`.
     *
     * Der Browser waehlt diesen Weg, wenn er selbst nicht verschluesseln kann
     * (HTTP auf einer LAN-IP ist kein sicherer Kontext) ODER wenn der
     * EMPFAENGER `relay_plain_only` meldet — eine verschluesselte Nachricht
     * koennte der gar nicht oeffnen.
     *
     * Bis 08.08.2026 fehlte dieser Zweig hier, obwohl network.js ihn
     * aufruft und signaling_server.py/.go ihn seit jeher haben. Die
     * gehostete Instanz antwortete `{"ok":false,"error":"Unbekannte Aktion:
     * relay_plain"}` — ein Besucher der oeffentlichen Seite konnte einen
     * Knoten im LAN ueber die Rueckfallebene also nicht erreichen. Gefunden
     * beim Lasttest am 08.08.2026: 0 von 20 Sendungen angenommen.
     *
     * Kein Sicherheitsverlust gegenueber vorher: Der Server sah bei
     * relay_cipher ohnehin nur Geheimtext und sieht hier Klartext, den der
     * Absender bewusst unverschluesselt schickt, weil der Empfaenger nicht
     * anders kann. Die Echtheit haengt weiterhin an der Signatur in der
     * Nutzlast, nicht am Transport — genau wie bei allen anderen Wegen.
     */
    // Kanalverteilung: EIN Aufruf, der Server legt die Rundnachricht in die
    // Postfaecher aller angemeldeten Knoten.
    //
    // WARUM ES DAS GIBT
    // Eine Rundnachricht ging bis 31.08.2026 ueber den Rueckfallweg an
    // hoechstens sechs Empfaenger (RELAY_FANOUT), und weitergereicht wurde sie
    // nur ueber offene WebRTC-Kanaele. Haengen alle ueber Mobilfunk, gibt es
    // kein Mesh, das den Rest traegt. Gemessen mit elf Rueckfall-Knoten:
    // sechs bedient, einer nachweislich angekommen, kein Fehler gemeldet.
    // Wer spaeter dazukam, fiel aus einer willkuerlichen Auswahl heraus.
    //
    // WARUM DER SERVER DAS DARF
    // Er sieht den Inhalt oeffentlicher Kanaele ohnehin: 'relay_plain' legt
    // die Nutzlast im Klartext ins Postfach. Diese Aktion nutzt eine
    // Faehigkeit, die er hat — sie schafft keine neue. Direktnachrichten
    // laufen ueber 'relay_cipher' (ECDH + AES-GCM) und bleiben fuer ihn
    // unlesbar; daran aendert sich nichts.
    //
    // DIE HARTE GRENZE
    // Nur 'chat_broadcast'. Ohne diese Pruefung waere die Aktion ein
    // Verstaerker: Wer eine Direktnachricht hier einreicht, liesse sie der
    // Server in JEDES Postfach legen. Der Typ wird deshalb aus der Nutzlast
    // gelesen und geprueft, nicht geglaubt.
    //
    // Faelschen laesst sich damit nichts: Die Signatur reist in der Nutzlast
    // mit, und jeder Empfaenger prueft sie selbst (pruefeNachricht). Der
    // Server verteilt, er beglaubigt nicht.
    case 'kanal_fanout':
        $from    = $input['from']    ?? '';
        $payload = $input['payload'] ?? '';
        if (!$payload || !ist_gueltige_peer_id($from)) {
            echo json_encode(['ok' => false]); break;
        }
        $nutzlast = json_decode($payload, true);
        if (!is_array($nutzlast) || ($nutzlast['type'] ?? '') !== 'chat_broadcast') {
            echo json_encode(['ok' => false, 'error' => 'Nur chat_broadcast']);
            break;
        }
        $eintrag = ['from' => $from, 'payload' => $payload, 'ts' => time(),
                    'msg_id' => (string)($input['msg_id'] ?? '')];
        // Bewusst OHNE 'schmalband' — wie bei relay_plain setzt dieses
        // Kennzeichen nur der Bruecken-Endpunkt.
        $anzahl = update_state(function(&$state) use ($from, $eintrag) {
            $n = 0;
            foreach (array_keys($state) as $id) {
                if ($id === $from) continue;
                $state[$id]['relay_messages'][] = $eintrag;
                $state[$id]['relay_messages']   = array_slice($state[$id]['relay_messages'], -50);
                $n++;
            }
            return $n;
        });
        echo json_encode(['ok' => true, 'zustellung' => 'kanal', 'empfaenger' => $anzahl]);
        break;

    case 'relay_plain':
        $from    = $input['from']    ?? '';
        $to      = $input['to']      ?? '';
        $payload = $input['payload'] ?? '';
        if (!$payload || !ist_gueltige_peer_id($from) || !ist_gueltige_peer_id($to)) {
            echo json_encode(['ok' => false]); break;
        }
        $eintrag = ['from' => $from, 'payload' => $payload, 'ts' => time(),
                    'msg_id' => (string)($input['msg_id'] ?? '')];
        // Bewusst OHNE 'schmalband' — dieses Kennzeichen setzt nur der
        // Bruecken-Endpunkt, weil es beim Empfaenger die Signaturpruefung
        // aussetzt. Ein beliebiger Peer darf es nicht selbst mitschicken.
        $fed_hop = !empty($input['_fed_hop']);
        $direkt = update_state(function(&$state) use ($to, $eintrag) {
            if (!isset($state[$to])) return false;
            $state[$to]['relay_messages'][] = $eintrag;
            $state[$to]['relay_messages']   = array_slice($state[$to]['relay_messages'], -50);
            return true;
        });
        if ($direkt) { echo json_encode(['ok' => true, 'zustellung' => 'direkt']); break; }
        if (!$fed_hop && fed_forward('relay_plain', $input)) {
            echo json_encode(['ok' => true, 'zustellung' => 'federation']);
            break;
        }
        $abgelegt = postfach_ablegen($to, $eintrag);
        echo json_encode(['ok' => true, 'zustellung' => $abgelegt ? 'postfach' : 'verworfen']);
        break;

    case 'relay_cipher':
        $from = $input['from'] ?? '';
        $to   = $input['to']   ?? '';
        $iv   = $input['iv']   ?? '';
        $ct   = $input['ciphertext'] ?? '';
        if (!$iv || !$ct || !ist_gueltige_peer_id($from) || !ist_gueltige_peer_id($to)) {
            echo json_encode(['ok' => false]); break;
        }
        $eintrag = ['from' => $from, 'iv' => $iv, 'ciphertext' => $ct, 'ts' => time(),
                    'msg_id' => (string)($input['msg_id'] ?? ''), 'cipher' => true];
        $fed_hop = !empty($input['_fed_hop']);
        $direkt = update_state(function(&$state) use ($to, $eintrag) {
            if (!isset($state[$to])) return false;
            $state[$to]['relay_ciphers'][] = $eintrag;
            $state[$to]['relay_ciphers']   = array_slice($state[$to]['relay_ciphers'], -50);
            return true;
        });
        if ($direkt) { echo json_encode(['ok' => true, 'zustellung' => 'direkt']); break; }
        // Zuerst Federation versuchen, dann Postfach als letzten Ausweg.
        if (!$fed_hop && fed_forward('relay_cipher', $input)) {
            echo json_encode(['ok' => true, 'zustellung' => 'federation']);
            break;
        }
        $abgelegt = postfach_ablegen($to, $eintrag);
        echo json_encode(['ok' => true, 'zustellung' => $abgelegt ? 'postfach' : 'verworfen']);
        break;

    case 'poll':
        $peer_id = $input['peer_id'] ?? '';
        if (ist_gueltige_peer_id($peer_id) && !sitzung_ok(get_state(), $peer_id, $input)) {
            echo json_encode(['ok' => false, 'error' => 'Sitzung ungueltig',
                              'offers' => [], 'answers' => [], 'ice' => [],
                              'relay_pubkeys' => [], 'relay_ciphers' => []]);
            break;
        }
        if (!ist_gueltige_peer_id($peer_id)) {
            echo json_encode(['ok' => false, 'offers' => [], 'answers' => [], 'ice' => [],
                               'relay_pubkeys' => [], 'relay_ciphers' => []]);
            break;
        }
        $result = update_state(function(&$state) use ($peer_id) {
            if (!isset($state[$peer_id])) {
                return ['ok' => false, 'offers' => [], 'answers' => [], 'ice' => [],
                         'relay_pubkeys' => [], 'relay_ciphers' => []];
            }
            $offers  = $state[$peer_id]['offers']        ?? [];
            $answers = $state[$peer_id]['answers']       ?? [];
            $ice     = $state[$peer_id]['ice']           ?? [];

            // Abwaertskompatibles flaches messages-Array fuer aeltere widget.js-Versionen
            $messages = [];
            foreach ($offers  as $o) $messages[] = ['action' => 'offer',  'from' => $o['from'], 'sdp' => $o['sdp']];
            foreach ($answers as $a) $messages[] = ['action' => 'answer', 'from' => $a['from'], 'sdp' => $a['sdp']];
            foreach ($ice     as $i) $messages[] = ['action' => 'ice',    'from' => $i['from'], 'candidate' => $i['candidate']];

            $data = [
                'ok'             => true,
                'offers'         => $offers,
                'answers'        => $answers,
                'ice'            => $ice,
                'relay_pubkeys'  => $state[$peer_id]['relay_pubkeys']  ?? [],
                'relay_ciphers'  => $state[$peer_id]['relay_ciphers']  ?? [],
                'relay_messages' => $state[$peer_id]['relay_messages'] ?? [],
                'messages'       => $messages
            ];
            // Platzhalter — wird nach dem Sperrbereich gefüllt. Das Postfach
            // liegt in einer eigenen Datei; es hier zu öffnen, während die
            // Peer-Datei noch gesperrt ist, könnte sich verklemmen.
            $data['__postfach_fuer'] = $peer_id;
            $state[$peer_id]['offers']         = [];
            $state[$peer_id]['answers']        = [];
            $state[$peer_id]['ice']            = [];
            $state[$peer_id]['relay_pubkeys']  = [];
            $state[$peer_id]['relay_ciphers']  = [];
            $state[$peer_id]['relay_messages'] = [];
            $state[$peer_id]['heartbeat']      = time();
            return $data;
        });
        // Erst jetzt, nachdem die Peer-Datei wieder frei ist: Was im
        // Postfach lag, wird zugestellt.
        if (is_array($result) && isset($result['__postfach_fuer'])) {
            $wartend = postfach_abholen($result['__postfach_fuer']);
            unset($result['__postfach_fuer']);
            $aus_postfach_cipher = array_values(array_filter($wartend, fn($m) => !empty($m['cipher'])));
            $aus_postfach_plain  = array_values(array_filter($wartend, fn($m) =>  empty($m['cipher'])));
            $result['relay_ciphers']  = array_merge($result['relay_ciphers']  ?? [], $aus_postfach_cipher);
            $result['relay_messages'] = array_merge($result['relay_messages'] ?? [], $aus_postfach_plain);
            $result['nachgereicht']   = count($wartend);
        }
        echo json_encode($result ?? ['ok' => false, 'offers' => [], 'answers' => [], 'ice' => [],
                                       'relay_pubkeys' => [], 'relay_ciphers' => []]);
        break;

    case 'leave':
        $peer_id = $input['peer_id'] ?? '';
        if ($peer_id) {
            update_state(function(&$state) use ($peer_id) {
                unset($state[$peer_id]);
            });
        }
        echo json_encode(['ok' => true]);
        break;

    // Schmalband-Bruecke eingehend (LoRa → Browser, Nachtrag E §E.3.1)
    // meshtastic_bridge.py postet ?action=bruecke; der Server verteilt die
    // Nachricht als relay_message an alle aktiven Breitband-Peers.
    case 'bruecke':
        $msg     = $input['msg'] ?? [];
        $text    = trim((string)($msg['text'] ?? ''));
        $sender  = trim((string)($msg['from'] ?? ''));
        if (!$text || !$sender) {
            echo json_encode(['ok' => false, 'fehler' => 'from und text erforderlich']);
            break;
        }
        $channel     = $msg['channel']     ?? 'general';
        $sender_name = $msg['sender_name'] ?? $sender;
        $msg_id      = $msg['msg_id']      ?? bin2hex(random_bytes(4));
        $ts_ms       = $msg['timestamp']   ?? (int)(microtime(true) * 1000);

        /*
         * Adressierung vom Funk aus: "[OWLP:kennung] Text".
         *
         * Die Brücke hat das Präfix schon abgetrennt und schickt die Kennung
         * als 'to'. Hier wird sie auf eine vollständige Peer-ID aufgelöst.
         *
         * Das Präfix ist eine ADRESSE, kein Ausweis. Es entscheidet, WOHIN
         * zugestellt wird — niemals, ob geprüft wird. Die Nachricht bleibt
         * unsigniert (über Funk passt keine Signatur ins Paket, §3.1), der
         * Umschlag trägt weiter 'schmalband' => true, und der Empfänger
         * zeigt sie als [LoRa] an. Wer aus dieser Kennung je einen
         * Echtheitsnachweis machen will, hat sie missverstanden.
         *
         * Bei Mehrdeutigkeit wird NICHT geraten: Acht Hex-Zeichen sind
         * 32 Bit, zwei Knoten können denselben Anfang haben, und eine kurz
         * abgetippte Kennung erst recht. Lieber öffentlich zustellen als an
         * den Falschen — im Kanal sieht es der Gemeinte auch.
         */
        $to_praefix = strtolower(trim((string)($msg['to'] ?? '')));
        if ($to_praefix !== '' && !preg_match('/^[0-9a-f]{4,32}$/', $to_praefix)) {
            $to_praefix = '';   // Unsinn im Feld: als Rundruf behandeln
        }

        // Als Feldliste, nicht als fertiges JSON: Ob daraus ein Rundruf oder
        // eine Direktnachricht wird, entscheidet sich erst, wenn feststeht,
        // ob die Kennung genau einen erreichbaren Knoten trifft — und das
        // lässt sich nur im Sperrbereich unten sicher feststellen.
        $felder = [
            'type'        => 'chat_broadcast',
            'from'        => $sender,
            'channel'     => $channel,
            'text'        => $text,
            'sender_name' => $sender_name,
            'timestamp'   => $ts_ms,
            'msg_id'      => $msg_id,
            'schmalband'  => true,
            // Herkunftsvermerk nach §3.1. Er gehört zusätzlich in die Nutzlast,
            // weil nicht jeder Empfänger den Umschlag auswertet: Der
            // v1↔v2-Gateway liest aus 'relay_messages' nur das Feld 'payload'
            // und übersetzt es in einen v2-Umschlag. Stünde der Vermerk nur
            // aussen, verlöre eine Funknachricht beim Eintritt ins native Netz
            // ihre Herkunft und erschiene dort als gewöhnliche unsignierte
            // Nachricht.
            //
            // Das ist KEIN zweiter Weg, die Signaturprüfung abzuschalten: Der
            // Client wertet 'link' erst aus, nachdem er geprüft hat, und nur
            // um zu erklären, warum keine Signatur da war.
            'link'        => 'narrowband',
            'psk_ok'      => !empty($msg['psk_ok']),
            'psk_fehler'  => !empty($msg['psk_fehler']),
        ];
        // 'schmalband' gehört auf den Umschlag, nicht nur in die Nutzlast.
        // Der Client setzt daraufhin die Signaturprüfung aus — diese
        // Entscheidung darf deshalb nicht aus einem Feld stammen, das ein
        // beliebiger Peer über 'relay_plain' selbst mitschicken könnte.
        // Der Umschlag wird nur hier, im Brücken-Endpunkt, so markiert;
        // 'relay_plain' baut seinen Eintrag ohne dieses Feld.
        // In der Nutzlast bleibt es zusätzlich stehen, damit ältere Clients
        // weiterhin das [LoRa]-Kennzeichen anzeigen.
        $verteilt   = 0;
        $zustellung = 'kanal';
        $ziel       = '';

        update_state(function(&$state) use (
            $sender, $msg_id, $felder, $to_praefix,
            &$verteilt, &$zustellung, &$ziel
        ) {
            $jetzt  = time();
            $lebend = [];
            foreach ($state as $pid => $p) {
                if ($pid === '__meta' || !is_array($p)) continue;
                if (($p['heartbeat'] ?? 0) < $jetzt - PEER_TIMEOUT) continue;
                $lebend[] = $pid;
            }

            // Kennung auflösen — nur bei genau einem Treffer wird direkt
            // zugestellt. Kein Treffer (Tippfehler, Empfänger offline) und
            // mehrere Treffer (mehrdeutiges Präfix) fallen beide auf den
            // Kanal zurück. Verworfen wird nie: In einer Krise ist eine
            // öffentlich zugestellte Nachricht besser als eine verschwundene.
            if ($to_praefix !== '') {
                $treffer = [];
                foreach ($lebend as $pid) {
                    if (strncmp($pid, $to_praefix, strlen($to_praefix)) === 0) {
                        $treffer[] = $pid;
                    }
                }
                if (count($treffer) === 1) {
                    $zustellung = 'direkt';
                    $ziel       = $treffer[0];
                }
            }

            $nutz = $felder;
            if ($zustellung === 'direkt') {
                $nutz['type'] = 'chat_direct';
                $nutz['to']   = $ziel;
            }
            $eintrag = ['from' => $sender, 'payload' => json_encode($nutz),
                        'ts'   => time(),  'msg_id'  => $msg_id,
                        // Bleibt in JEDEM Fall gesetzt. Eine Direktnachricht
                        // aus dem Funk ist genauso unsigniert wie ein Rundruf
                        // von dort — sie landet nur in einem privaten Verlauf,
                        // wo die Erwartung an Echtheit höher ist. Gerade
                        // deshalb darf das Kennzeichen hier am wenigsten
                        // fehlen.
                        'schmalband' => true];

            $ziele = ($zustellung === 'direkt') ? [$ziel] : $lebend;
            foreach ($ziele as $pid) {
                $msgs = $state[$pid]['relay_messages'] ?? [];
                $msgs[] = $eintrag;
                $state[$pid]['relay_messages'] = array_slice($msgs, -50);
                $verteilt++;
            }
        });

        echo json_encode(['ok' => true, 'verteilt' => $verteilt,
                          'zustellung' => $zustellung,
                          'ziel' => $ziel]);
        break;

    // Schmalband-Bruecke ausgehend (Browser → LoRa, Nachtrag E §E.3.2)
    // Browser legt ?action=bruecke_raus ab; Bruecke pollt ?action=bruecke_raus&methode=abholen.
    case 'bruecke_raus':
        define('BRUECKE_RAUS_FILE', __DIR__ . '/bruecke_raus.json');
        // Dieselbe Funktion wie die Schranke oben — bitte so lassen.
        // Sobald hier wieder eigenständig gelesen wird, kann die Schranke
        // etwas anderes sehen als der Handler, und genau das war die Lücke.
        $methode = methode_lesen($input);
        if ($methode === 'abholen') {
            // Lesen und leeren — atomar über flock
            $fp = fopen(BRUECKE_RAUS_FILE, 'c+');
            if ($fp && flock($fp, LOCK_EX)) {
                $inhalt = stream_get_contents($fp);
                $msgs   = $inhalt ? (json_decode($inhalt, true) ?? []) : [];
                ftruncate($fp, 0); rewind($fp); fwrite($fp, '[]');
                flock($fp, LOCK_UN); fclose($fp);
            } else {
                $msgs = [];
            }
            echo json_encode(['ok' => true, 'nachrichten' => $msgs]);
        } else {
            $text   = trim((string)($input['text'] ?? ''));
            $sender = trim((string)($input['from'] ?? ''));
            if (!$text || !$sender) { echo json_encode(['ok' => false]); break; }
            $eintrag = ['from' => $sender, 'text' => $text,
                        'msg_id'  => $input['msg_id']  ?? '',
                        'channel' => $input['channel'] ?? 'meshtastic',
                        'ts'      => time()];
            $fp = fopen(BRUECKE_RAUS_FILE, 'c+');
            if ($fp && flock($fp, LOCK_EX)) {
                $inhalt = stream_get_contents($fp);
                $msgs   = $inhalt ? (json_decode($inhalt, true) ?? []) : [];
                $msgs[] = $eintrag;
                if (count($msgs) > 100) $msgs = array_slice($msgs, -100);
                ftruncate($fp, 0); rewind($fp); fwrite($fp, json_encode($msgs));
                flock($fp, LOCK_UN); fclose($fp);
            }
            echo json_encode(['ok' => true]);
        }
        break;

    case 'stats':
        $all           = get_state();
        $compute_nodes = array_filter($all, fn($p) => in_array('compute', $p['capabilities'] ?? []));
        echo json_encode([
            'ok'            => true,
            'total_peers'   => count($all),
            'compute_nodes' => count($compute_nodes),
            'timestamp'     => time()
        ]);
        break;

    // ---- Kanal-Routing: überregionale Nachrichten zum besten Gateway ----
    // Wird von network.js aufgerufen wenn channel='national' oder 'global'.
    // Verteilt die Nachricht lokal an alle Peers und leitet sie an:
    //   a) den Stick mit dem besten Uplink (Starlink/LoRa/HF) aus registry.json
    //   b) alle bekannten Federation-Partner
    // _route_hop=true verhindert Routing-Schleifen.
    case 'channel_route':
        $msg       = $input['msg'] ?? [];
        $channel   = (string)($msg['channel'] ?? $input['channel'] ?? 'general');
        $text      = trim((string)($msg['text'] ?? ''));
        $sender    = trim((string)($msg['from'] ?? ''));
        $msg_id    = (string)($msg['msg_id'] ?? bin2hex(random_bytes(4)));
        $is_hop    = !empty($input['_route_hop']);
        if (!$text || !$sender) {
            echo json_encode(['ok' => false, 'fehler' => 'from und text erforderlich']);
            break;
        }

        // 1. Alle aktiven lokalen Peers informieren (relay_messages)
        $sender_name = (string)($msg['sender_name'] ?? $sender);
        $ts_ms       = (int)($msg['timestamp'] ?? (microtime(true) * 1000));
        $payload_str = json_encode([
            'type'        => 'chat_broadcast',
            'from'        => $sender,
            'channel'     => $channel,
            'text'        => $text,
            'sender_name' => $sender_name,
            'timestamp'   => $ts_ms,
            'msg_id'      => $msg_id,
            'routed'      => true,
        ]);
        $route_eintrag = ['from' => $sender, 'payload' => $payload_str,
                          'ts' => time(), 'msg_id' => $msg_id];
        $verteilt = 0;
        update_state(function(&$state) use ($route_eintrag, &$verteilt) {
            $jetzt = time();
            foreach ($state as $pid => &$p) {
                if (!is_array($p)) continue;
                if (($p['heartbeat'] ?? 0) >= $jetzt - PEER_TIMEOUT) {
                    $msgs   = $p['relay_messages'] ?? [];
                    $msgs[] = $route_eintrag;
                    $p['relay_messages'] = array_slice($msgs, -50);
                    $verteilt++;
                }
            }
        });

        // 2. Weiterleitung (nur wenn kein Hop — verhindert Schleifen)
        $weitergeleitet = false;
        if (!$is_hop) {
            $hop_payload = json_encode(['msg' => $msg, 'channel' => $channel, '_route_hop' => true]);
            $hop_ctx = stream_context_create(['http' => [
                'method'        => 'POST',
                'header'        => 'Content-Type: application/json',
                'content'       => $hop_payload,
                'timeout'       => FED_HTTP_TIMEOUT,
                'ignore_errors' => true,
            ]]);

            // a) Uplink-Gateways aus registry.json (lokale Sticks).
            //    Mehrere statt nur des besten — siehe channel_gateways_suchen().
            //    Der Empfänger verwirft Doppelte über die msg_id (§6.2), das
            //    kostet also nichts außer etwas Verkehr.
            foreach (channel_gateways_suchen($channel) as $gateway) {
                $raw = @file_get_contents($gateway . '?action=channel_route', false, $hop_ctx);
                if ($raw) $weitergeleitet = true;
            }

            // b) Alle Federation-Partner (könnten ihrerseits Uplinks haben)
            foreach (fed_partner_laden() as $partner) {
                $url = rtrim($partner['url'], '/') . '?action=channel_route';
                // Ergebnis auswerten statt es anzunehmen: Bis 01.09.2026
                // stand hier `$weitergeleitet = true;` unbedingt -- also
                // auch dann, wenn KEIN Partner erreichbar war. Die
                // Gateway-Schleife darueber prueft laengst mit `if ($raw)`;
                // hier fehlte es. Das ist Bug 19a im Kleinen.
                $raw = @file_get_contents($url, false, $hop_ctx);
                if ($raw) $weitergeleitet = true;
            }
        }

        echo json_encode(['ok' => true, 'verteilt' => $verteilt, 'weitergeleitet' => $weitergeleitet]);
        break;

    // ---- Federation: anderer Stick meldet sich an ----
    case 'fed_register':
        $fed_url  = trim((string)($input['url']  ?? ''));
        $fed_name = mb_substr((string)($input['name'] ?? 'Unbekannt'), 0, 60);
        if (!$fed_url || !filter_var($fed_url, FILTER_VALIDATE_URL)) {
            echo json_encode(['ok' => false, 'error' => 'Ungueltige URL']);
            break;
        }
        fed_partner_speichern($fed_url, $fed_name);
        echo json_encode(['ok' => true]);
        break;

    // ---- Federation: eigene Partner-Liste herausgeben ----
    case 'fed_peers':
        $partners = fed_partner_laden();
        echo json_encode(['ok' => true, 'partners' => array_values($partners)]);
        break;

    default:
        echo json_encode(['ok' => false, 'error' => 'Unbekannte Aktion: ' . $action]);
}

// ============================================================
// Datei-I/O mit exklusivem Lock
// ============================================================

/**
 * Liest den State, führt Callback aus (kann State verändern und Wert zurückgeben),
 * schreibt den State zurück. Cleanup läuft mit Cooldown.
 */
/**
 * Postfach: Nachrichten an gerade nicht erreichbare Empfänger werden hier
 * verwahrt, statt sie zu verwerfen. Bis hierher verlor jeder, der länger
 * als eine Minute weg war, alles was in der Zeit ankam — ohne dass der
 * Absender davon erfuhr.
 *
 * Unbedenklich ist das nur, weil Nachrichten signiert sind: Der Verwahrer
 * kann sie nicht verändern und keine erfinden. Zurückhalten könnte er sie —
 * und genau das fällt durch die Kettennummern auf.
 *
 * Eigene Datei, damit das Postfach die kurze Lebensdauer der Peer-Liste
 * überdauert.
 */
function postfach_bearbeiten(callable $callback): mixed {
    if (!file_exists(POSTFACH_FILE)) file_put_contents(POSTFACH_FILE, '{}');
    $fp = fopen(POSTFACH_FILE, 'c+');
    if (!$fp) return null;
    $ergebnis = null;
    if (flock($fp, LOCK_EX)) {
        clearstatcache(true, POSTFACH_FILE);
        $size = filesize(POSTFACH_FILE);
        $fach = json_decode($size > 0 ? fread($fp, $size) : '{}', true) ?: [];

        // Abgelaufenes entfernen
        $grenze = time() - POSTFACH_TTL;
        foreach ($fach as $eid => $liste) {
            $rest = array_values(array_filter($liste, fn($e) => ($e['ts'] ?? 0) >= $grenze));
            if ($rest) { $fach[$eid] = $rest; } else { unset($fach[$eid]); }
        }

        $ergebnis = $callback($fach);

        ftruncate($fp, 0); rewind($fp);
        fwrite($fp, json_encode($fach));
        fflush($fp);
        flock($fp, LOCK_UN);
    }
    fclose($fp);
    return $ergebnis;
}

/** Legt eine Nachricht ins Postfach. false = kein Platz mehr. */
function postfach_ablegen(string $empfaenger, array $eintrag): bool {
    return (bool)postfach_bearbeiten(function (&$fach) use ($empfaenger, $eintrag) {
        $liste = $fach[$empfaenger] ?? [];

        // Schon vorhanden? Dieselbe Nachricht kommt über mehrere Wege an.
        $mid = $eintrag['msg_id'] ?? '';
        if ($mid !== '') {
            foreach ($liste as $e) { if (($e['msg_id'] ?? '') === $mid) return true; }
        }

        $gesamt = 0;
        foreach ($fach as $l) $gesamt += count($l);
        if ($gesamt >= POSTFACH_GESAMT) {
            // Voll: die älteste Nachricht im größten Fach weicht. So trifft
            // es den Vielschreiber und nicht den, der eine einzelne wichtige
            // Nachricht erwartet.
            $groesstes = null; $max = 0;
            foreach ($fach as $id => $l) { if (count($l) > $max) { $groesstes = $id; $max = count($l); } }
            if ($groesstes === null || $max === 0) return false;
            array_shift($fach[$groesstes]);
        }

        $liste[] = $eintrag;
        if (count($liste) > POSTFACH_JE_PEER) {
            $liste = array_slice($liste, -POSTFACH_JE_PEER);
        }
        $fach[$empfaenger] = $liste;
        return true;
    });
}

/** Gibt wartende Nachrichten heraus und leert das Fach. */
function postfach_abholen(string $empfaenger): array {
    return (array)postfach_bearbeiten(function (&$fach) use ($empfaenger) {
        $liste = $fach[$empfaenger] ?? [];
        unset($fach[$empfaenger]);
        return $liste;
    });
}

// ============================================================
// Federation-Hilfsfunktionen
// ============================================================

/** Lädt die Partner-Liste (ohne abgelaufene Einträge). */
function fed_partner_laden(): array {
    if (!file_exists(FEDERATION_FILE)) return [];
    $raw      = file_get_contents(FEDERATION_FILE);
    $data     = json_decode($raw, true) ?: [];
    $cutoff   = time() - FEDERATION_TIMEOUT;
    $gefiltert = [];
    foreach ($data as $url => $p) {
        if (($p['last_seen'] ?? 0) >= $cutoff) {
            $gefiltert[$url] = $p;
        }
    }
    return $gefiltert;
}

/** Speichert oder aktualisiert einen Federation-Partner. */
function fed_partner_speichern(string $url, string $name): void {
    $fp = fopen(FEDERATION_FILE, 'c+');
    if (!$fp) return;
    if (flock($fp, LOCK_EX)) {
        $size = filesize(FEDERATION_FILE);
        $data = $size > 0 ? (json_decode(fread($fp, $size), true) ?: []) : [];
        $data[$url] = ['url' => $url, 'name' => $name, 'last_seen' => time()];
        // Abgelaufene bereinigen
        $cutoff = time() - FEDERATION_TIMEOUT * 2;
        foreach ($data as $u => $p) {
            if (($p['last_seen'] ?? 0) < $cutoff) unset($data[$u]);
        }
        ftruncate($fp, 0); rewind($fp);
        fwrite($fp, json_encode($data));
        fflush($fp); flock($fp, LOCK_UN);
    }
    fclose($fp);
}

/** Gibt gecachte Federation-Peers zurück (sofort, ohne Netzwerkzugriff). */
function fed_peer_cache_laden(): array {
    if (!file_exists(FED_PEER_CACHE_FILE)) return [];
    $raw = @file_get_contents(FED_PEER_CACHE_FILE);
    $data = $raw ? (json_decode($raw, true) ?: []) : [];
    return $data['peers'] ?? [];
}

/** Aktualisiert den Cache im Hintergrund wenn er älter als TTL ist. */
function fed_peer_cache_auffrischen_wenn_noetig(): void {
    $meta_ts = 0;
    if (file_exists(FED_PEER_CACHE_FILE)) {
        $raw  = @file_get_contents(FED_PEER_CACHE_FILE);
        $data = $raw ? (json_decode($raw, true) ?: []) : [];
        $meta_ts = $data['ts'] ?? 0;
    }
    if (time() - $meta_ts < FED_PEER_CACHE_TTL) return;  // noch frisch

    // PHP-Hintergrundprozess starten — gibt sofort zurück, blockiert nicht
    $php = PHP_BINARY;
    $script = __FILE__;
    if (PHP_OS_FAMILY === 'Windows') {
        pclose(popen("start /B {$php} {$script} fed_cache_refresh 2>NUL", 'r'));
    } else {
        exec("{$php} {$script} fed_cache_refresh > /dev/null 2>&1 &");
    }
}

/** Holt JSON von einer fremden signaling.php via GET. */
function fed_http_get(string $url): array {
    $ctx = stream_context_create(['http' => [
        'timeout' => FED_HTTP_TIMEOUT,
        'ignore_errors' => true,
    ]]);
    $raw = @file_get_contents($url, false, $ctx);
    return $raw ? (json_decode($raw, true) ?: []) : [];
}

/** Leitet eine Aktion per POST an alle bekannten Partner weiter.
 *  Gibt true zurück wenn mindestens ein Partner 'ok' meldet. */
function fed_forward(string $action, array $payload): bool {
    $payload['_fed_hop'] = true;  // Schleife verhindern
    $body = json_encode($payload);
    $ctx  = stream_context_create(['http' => [
        'method'        => 'POST',
        'header'        => 'Content-Type: application/json',
        'content'       => $body,
        'timeout'       => FED_HTTP_TIMEOUT,
        'ignore_errors' => true,
    ]]);
    $erfolg = false;
    foreach (fed_partner_laden() as $partner) {
        $url = $partner['url'] . '?action=' . urlencode($action);
        $raw = @file_get_contents($url, false, $ctx);
        if ($raw) {
            $res = json_decode($raw, true);
            if (!empty($res['ok'])) $erfolg = true;
        }
    }
    return $erfolg;
}

/**
 * Sucht den besten Uplink-Gateway aus der lokalen registry.json.
 * Gibt die signaling-URL des Knotens mit dem höchsten Score+Uplink zurück,
 * oder null wenn keiner mit Außenkanal bekannt ist.
 * Nur für überregionale Kanäle sinnvoll (national, global).
 */
// Wie viele Uplink-Gateways eine überregionale Nachricht bekommt.
//
// Vorher war es genau eines: das mit der höchsten Punktzahl. Diese Punktzahl
// berechnet aber jeder Knoten für sich selbst und kündigt sie an — niemand
// kann sie nachprüfen. Wer `score: 999999` behauptet, wurde damit für alle
// zum alleinigen Ausgang, und wer die Post trägt, kann sie wegwerfen.
// Dagegen hilft keine Verschlüsselung.
//
// Redundanz ist die billige Hälfte der Antwort: Geht dieselbe Nachricht über
// mehrere Wege hinaus, bringt es dem Übertreiber nichts, ganz oben zu stehen.
// Die eigentliche Lösung — nach beobachtetem Verhalten sortieren statt nach
// Behauptung, wie §6.5 es für Routen tut — steht als Aufgabe A9 an.
define('GATEWAY_ANZAHL', 3);

/**
 * Die besten Uplink-Gateways für einen überregionalen Kanal.
 *
 * @return string[] bis zu GATEWAY_ANZAHL signaling-URLs, beste zuerst
 */
function channel_gateways_suchen(string $channel): array {
    if (!in_array($channel, ['national', 'global'], true)) return [];
    if (!file_exists(REGISTRY_FILE)) return [];
    $daten = json_decode(@file_get_contents(REGISTRY_FILE), true);
    if (!is_array($daten)) return [];

    $kandidaten = [];
    foreach ($daten['nodes'] ?? [] as $node) {
        if (!($node['active'] ?? false)) continue;
        if (empty($node['uplinks'])) continue;  // nur Knoten mit Außenkanal
        $url = rtrim((string)($node['signaling'] ?? ''), '/');
        if ($url === '') continue;
        $kandidaten[] = ['score' => (int)($node['score'] ?? 0),
                         'url'   => $url . '/signaling.php'];
    }
    // Absteigend nach Punktzahl — die bleibt ein Hinweis, ist aber nicht
    // mehr allein entscheidend.
    usort($kandidaten, fn($a, $b) => $b['score'] <=> $a['score']);
    return array_column(array_slice($kandidaten, 0, GATEWAY_ANZAHL), 'url');
}

function update_state(callable $callback): mixed {
    if (!file_exists(PEERS_FILE)) {
        file_put_contents(PEERS_FILE, '{}');
    }
    $fp = fopen(PEERS_FILE, 'c+');
    if (!$fp) return null;

    $result = null;
    if (flock($fp, LOCK_EX)) {
        clearstatcache(true, PEERS_FILE);
        $size  = filesize(PEERS_FILE);
        $raw   = $size > 0 ? fread($fp, $size) : '{}';
        $state = json_decode($raw, true) ?? [];

        // Bereinigung mit Cooldown
        $now         = time();
        $lastCleanup = $state['__meta']['last_cleanup'] ?? 0;
        if ($now - $lastCleanup > CLEANUP_COOLDOWN) {
            $cutoff = $now - PEER_TIMEOUT;
            foreach ($state as $id => $data) {
                if ($id === '__meta') continue;
                if (!is_array($data) || ($data['heartbeat'] ?? 0) < $cutoff) {
                    unset($state[$id]);
                }
            }
            $state['__meta'] = ['last_cleanup' => $now];
        }

        $result = $callback($state);

        ftruncate($fp, 0);
        rewind($fp);
        fwrite($fp, json_encode($state));
        fflush($fp);
        flock($fp, LOCK_UN);
    }
    fclose($fp);
    return $result;
}

/**
 * Liest den State mit Shared Lock (kein Schreiben).
 * Gibt Array ohne __meta-Eintrag zurück.
 */
function get_state(): array {
    if (!file_exists(PEERS_FILE)) return [];
    $fp = fopen(PEERS_FILE, 'r');
    if (!$fp) return [];
    $state = [];
    if (flock($fp, LOCK_SH)) {
        clearstatcache(true, PEERS_FILE);
        $size  = filesize(PEERS_FILE);
        $raw   = $size > 0 ? fread($fp, $size) : '{}';
        $state = json_decode($raw, true) ?? [];
        flock($fp, LOCK_UN);
    }
    fclose($fp);

    // Timeout-Filter für Read-only Operationen
    $cutoff = time() - PEER_TIMEOUT;
    foreach ($state as $id => $data) {
        if ($id === '__meta') { unset($state[$id]); continue; }
        if (!is_array($data) || ($data['heartbeat'] ?? 0) < $cutoff) {
            unset($state[$id]);
        }
    }
    return $state;
}
