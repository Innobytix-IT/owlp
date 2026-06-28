<?php
/**
 * Ilija Network — WebRTC Signaling Server
 *
 * Transaktionales Dateihandling via flock(LOCK_EX) auf peers_data.json.
 * Cleanup mit 15s Cooldown reduziert I/O auf Shared Hosting.
 * Heartbeat re-registriert Peers die durch Timeout gelöscht wurden.
 */

error_reporting(0);
ini_set('display_errors', '0');

header('Content-Type: application/json');
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: POST, GET, OPTIONS');
header('Access-Control-Allow-Headers: Content-Type');

if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') { exit(); }

define('PEERS_FILE',      __DIR__ . '/peers_data.json');
define('PEER_TIMEOUT',    60);   // Sekunden bis Peer als tot gilt
define('CLEANUP_COOLDOWN', 15);  // Cleanup max alle 15s

$action = $_GET['action'] ?? '';
$input  = json_decode(file_get_contents('php://input'), true) ?? [];

switch ($action) {

    case 'register':
        $peer_id      = bin2hex(random_bytes(8));
        $capabilities = $input['capabilities'] ?? [];
        update_state(function(&$state) use ($peer_id, $capabilities) {
            $state[$peer_id] = [
                'id'           => $peer_id,
                'capabilities' => $capabilities,
                'joined'       => time(),
                'heartbeat'    => time(),
                'offers'       => [],
                'answers'      => [],
                'ice'          => []
            ];
        });
        echo json_encode(['ok' => true, 'peer_id' => $peer_id]);
        break;

    case 'heartbeat':
        $peer_id      = $input['peer_id'] ?? '';
        $capabilities = $input['capabilities'] ?? [];
        if (!$peer_id) { echo json_encode(['ok' => false]); break; }
        update_state(function(&$state) use ($peer_id, $capabilities) {
            if (isset($state[$peer_id])) {
                $state[$peer_id]['heartbeat']    = time();
                $state[$peer_id]['capabilities'] = $capabilities ?: $state[$peer_id]['capabilities'];
            } else {
                // Peer durch Timeout gelöscht — automatisch neu registrieren
                $state[$peer_id] = [
                    'id'           => $peer_id,
                    'capabilities' => $capabilities,
                    'joined'       => time(),
                    'heartbeat'    => time(),
                    'offers'       => [],
                    'answers'      => [],
                    'ice'          => []
                ];
            }
        });
        echo json_encode(['ok' => true]);
        break;

    case 'peers':
        $my_id  = $_GET['peer_id'] ?? '';
        $all    = get_state();
        $result = [];
        foreach ($all as $id => $p) {
            if ($id !== $my_id) {
                $result[] = [
                    'id'           => $p['id'],
                    'capabilities' => $p['capabilities'],
                    'joined'       => $p['joined']
                ];
            }
        }
        echo json_encode(['ok' => true, 'peers' => $result, 'total' => count($result)]);
        break;

    case 'offer':
        $from = $input['from'] ?? '';
        $to   = $input['to']   ?? '';
        $sdp  = $input['sdp']  ?? '';
        if (!$from || !$to || !$sdp) { echo json_encode(['ok' => false]); break; }
        update_state(function(&$state) use ($from, $to, $sdp) {
            if (!isset($state[$to])) return;
            $state[$to]['offers'][] = ['from' => $from, 'sdp' => $sdp, 'ts' => time()];
            $state[$to]['offers']   = array_slice($state[$to]['offers'], -10);
        });
        echo json_encode(['ok' => true]);
        break;

    case 'answer':
        $from = $input['from'] ?? '';
        $to   = $input['to']   ?? '';
        $sdp  = $input['sdp']  ?? '';
        if (!$from || !$to || !$sdp) { echo json_encode(['ok' => false]); break; }
        update_state(function(&$state) use ($from, $to, $sdp) {
            if (!isset($state[$to])) return;
            $state[$to]['answers'][] = ['from' => $from, 'sdp' => $sdp, 'ts' => time()];
            $state[$to]['answers']   = array_slice($state[$to]['answers'], -10);
        });
        echo json_encode(['ok' => true]);
        break;

    case 'ice':
        $from      = $input['from']      ?? '';
        $to        = $input['to']        ?? '';
        $candidate = $input['candidate'] ?? '';
        if (!$from || !$to || !$candidate) { echo json_encode(['ok' => false]); break; }
        update_state(function(&$state) use ($from, $to, $candidate) {
            if (!isset($state[$to])) return;
            $state[$to]['ice'][] = ['from' => $from, 'candidate' => $candidate, 'ts' => time()];
            $state[$to]['ice']   = array_slice($state[$to]['ice'], -50);
        });
        echo json_encode(['ok' => true]);
        break;

    case 'poll':
        $peer_id = $input['peer_id'] ?? '';
        if (!$peer_id) {
            echo json_encode(['ok' => false, 'offers' => [], 'answers' => [], 'ice' => []]);
            break;
        }
        $result = update_state(function(&$state) use ($peer_id) {
            if (!isset($state[$peer_id])) {
                return ['ok' => false, 'offers' => [], 'answers' => [], 'ice' => []];
            }
            $data = [
                'ok'      => true,
                'offers'  => $state[$peer_id]['offers']  ?? [],
                'answers' => $state[$peer_id]['answers'] ?? [],
                'ice'     => $state[$peer_id]['ice']     ?? []
            ];
            $state[$peer_id]['offers']    = [];
            $state[$peer_id]['answers']   = [];
            $state[$peer_id]['ice']       = [];
            $state[$peer_id]['heartbeat'] = time();
            return $data;
        });
        echo json_encode($result ?? ['ok' => false, 'offers' => [], 'answers' => [], 'ice' => []]);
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
