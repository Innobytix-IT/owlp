<?php
/**
 * Ilija Network Crawler — OWLP Node Discovery
 *
 * Sucht zweimal täglich automatisch nach WebLLM-Knoten im Internet:
 *   1. GitHub API → Repos mit "webllm" Tag
 *   2. npm Registry → Pakete die @mlc-ai/web-llm verwenden
 *   3. Well-Known URL → /.well-known/webllm-node.json prüfen
 *   4. Direkte Signaling-Endpunkte validieren
 *
 * Wird entweder per Cron aufgerufen oder automatisch alle 12h
 * beim nächsten Seitenaufruf ausgelöst (Pseudo-Cron).
 */

define('REGISTRY_FILE',     __DIR__ . '/registry.json');
define('STATE_FILE',        __DIR__ . '/crawler_state.json');
define('CRAWL_INTERVAL',    43200);   // 12 Stunden in Sekunden
define('REQUEST_TIMEOUT',   8);       // Sekunden pro HTTP-Request
define('MAX_NODES',         200);     // Maximale Knoten in der Registry
define('GITHUB_API',        'https://api.github.com');
define('NPM_API',           'https://registry.npmjs.org');

// Optionaler GitHub Token für höhere Rate-Limits (in .env eintragen)
$github_token = getenv('GITHUB_TOKEN') ?: '';

// --- Modus bestimmen ---

$force  = isset($_GET['force'])  && $_GET['force']  === '1';
$status = isset($_GET['status']) && $_GET['status'] === '1';
$cron   = isset($_GET['cron'])   && $_GET['cron']   === '1';

header('Content-Type: application/json');

// Status-Abfrage (für network.js)
if ($status) {
    echo json_encode(load_registry());
    exit();
}

// Pseudo-Cron: automatisch wenn Intervall abgelaufen
if (!$force && !$cron) {
    $state = load_state();
    $last  = $state['last_crawl'] ?? 0;
    if ((time() - $last) < CRAWL_INTERVAL) {
        echo json_encode([
            'ok'         => true,
            'skipped'    => true,
            'next_crawl' => date('Y-m-d H:i:s', $last + CRAWL_INTERVAL),
            'message'    => 'Letzter Crawl vor ' . round((time() - $last) / 3600, 1) . 'h — nächster in ' . round((CRAWL_INTERVAL - (time() - $last)) / 3600, 1) . 'h'
        ]);
        exit();
    }
}

// --- Crawl starten ---

$log     = [];
$nodes   = [];

log_msg('Crawl gestartet: ' . date('Y-m-d H:i:s'));

// 1. GitHub durchsuchen
$github_nodes = crawl_github($github_token, $log);
$nodes = array_merge($nodes, $github_nodes);
log_msg('GitHub: ' . count($github_nodes) . ' potenzielle Knoten gefunden');

// 2. npm Registry durchsuchen
$npm_nodes = crawl_npm($log);
$nodes = array_merge($nodes, $npm_nodes);
log_msg('npm: ' . count($npm_nodes) . ' potenzielle Knoten gefunden');

// 3. Bekannte Community-Einträge aus bestehender Registry übernehmen
$existing = load_registry();
foreach ($existing['nodes'] ?? [] as $node) {
    if ($node['source'] === 'manual') {
        $nodes[] = $node['signaling_base'];
    }
}

// 4. Jeden gefundenen Knoten validieren
$valid_nodes = [];
$seen        = [];

foreach (array_unique($nodes) as $base_url) {
    if (isset($seen[$base_url])) continue;
    $seen[$base_url] = true;

    $node = validate_node($base_url, $log);
    if ($node) {
        $valid_nodes[] = $node;
        log_msg('✅ Gültig: ' . $base_url);
    }

    if (count($valid_nodes) >= MAX_NODES) break;
}

log_msg('Validierung abgeschlossen: ' . count($valid_nodes) . ' gültige Knoten');

// 5. Registry speichern
$registry = [
    'protocol'    => 'owlp-1.0',
    'updated'     => date('Y-m-d\TH:i:s\Z'),
    'crawled_at'  => date('Y-m-d H:i:s'),
    'total_nodes' => count($valid_nodes),
    'nodes'       => $valid_nodes,
    'log'         => array_slice($log, -50)  // Letzte 50 Log-Einträge
];

file_put_contents(REGISTRY_FILE, json_encode($registry, JSON_PRETTY_PRINT), LOCK_EX);

// 6. State aktualisieren
save_state(['last_crawl' => time(), 'last_count' => count($valid_nodes)]);

log_msg('Registry gespeichert mit ' . count($valid_nodes) . ' Knoten');

echo json_encode([
    'ok'          => true,
    'crawled_at'  => $registry['crawled_at'],
    'total_nodes' => count($valid_nodes),
    'log'         => $log
], JSON_PRETTY_PRINT);


// ============================================================
// CRAWLER-FUNKTIONEN
// ============================================================

function crawl_github($token, &$log) {
    $urls  = [];
    $page  = 1;
    $pages = 3; // Maximal 3 Seiten = ~90 Repos

    $headers = [
        'User-Agent: Ilija-OWLP-Crawler/1.0',
        'Accept: application/vnd.github.v3+json'
    ];
    if ($token) $headers[] = 'Authorization: Bearer ' . $token;

    while ($page <= $pages) {
        $query = urlencode('webllm in:name,description,topics');
        $url   = GITHUB_API . "/search/repositories?q={$query}&sort=updated&per_page=30&page={$page}";
        $data  = http_get($url, $headers);

        if (!$data) break;
        $json = json_decode($data, true);
        if (!isset($json['items'])) break;
        if (empty($json['items'])) break;

        foreach ($json['items'] as $repo) {
            // Homepage des Repos prüfen
            if (!empty($repo['homepage'])) {
                $urls[] = normalize_url($repo['homepage']);
            }
            // GitHub Pages URL ableiten
            $owner = $repo['owner']['login'] ?? '';
            $name  = $repo['name'] ?? '';
            if ($owner && $name) {
                $urls[] = "https://{$owner}.github.io/{$name}";
            }
        }

        $page++;
        usleep(500000); // 0.5s Pause zwischen Anfragen
    }

    return array_filter(array_unique($urls));
}

function crawl_npm(&$log) {
    $urls = [];

    // WebLLM-Pakete suchen
    $searches = ['webllm', '@mlc-ai/web-llm', 'web-llm'];

    foreach ($searches as $term) {
        $url  = NPM_API . '/-/v1/search?text=' . urlencode($term) . '&size=50';
        $data = http_get($url, ['User-Agent: Ilija-OWLP-Crawler/1.0']);
        if (!$data) continue;

        $json = json_decode($data, true);
        foreach ($json['objects'] ?? [] as $pkg) {
            $homepage = $pkg['package']['links']['homepage'] ?? '';
            $repo     = $pkg['package']['links']['repository'] ?? '';
            if ($homepage) $urls[] = normalize_url($homepage);
            // GitHub Repo → GitHub Pages
            if (preg_match('#github\.com/([^/]+)/([^/]+)#', $repo, $m)) {
                $urls[] = "https://{$m[1]}.github.io/{$m[2]}";
            }
        }

        usleep(300000);
    }

    return array_filter(array_unique($urls));
}

function validate_node($base_url, &$log) {
    if (empty($base_url) || !filter_var($base_url, FILTER_VALIDATE_URL)) return null;

    $base_url = rtrim($base_url, '/');

    // Mögliche Pfade für den Signaling-Server prüfen
    $signaling_candidates = [
        $base_url . '/.well-known/webllm-node.json',     // OWLP Well-Known
        $base_url . '/signaling.php',                     // Ilija Standard
        $base_url . '/ilija/signaling.php',               // Ilija in Unterordner
        $base_url . '/webllm/signaling.php',
        $base_url . '/signal',
        $base_url . '/signal.php'
    ];

    // Zuerst Well-Known prüfen
    $well_known_url = $base_url . '/.well-known/webllm-node.json';
    $wk_data = http_get($well_known_url, ['User-Agent: Ilija-OWLP-Crawler/1.0']);

    $signaling_url = null;
    $node_name     = null;
    $source        = 'discovered';

    if ($wk_data) {
        $wk = json_decode($wk_data, true);
        if (isset($wk['protocol']) && str_starts_with($wk['protocol'], 'owlp')) {
            $signaling_url = $wk['signaling'] ?? null;
            $node_name     = $wk['name'] ?? null;
            $source        = 'well-known';
        }
    }

    // Direkte Signaling-Kandidaten testen
    if (!$signaling_url) {
        foreach ($signaling_candidates as $candidate) {
            if (str_ends_with($candidate, '.json')) continue; // Well-Known schon geprüft
            $test = http_get($candidate . '?action=stats', ['User-Agent: Ilija-OWLP-Crawler/1.0']);
            if ($test) {
                $json = json_decode($test, true);
                if (isset($json['ok']) && $json['ok'] === true) {
                    $signaling_url = $candidate;
                    break;
                }
            }
        }
    }

    if (!$signaling_url) return null;

    return [
        'signaling_base' => $base_url,
        'signaling'      => $signaling_url,
        'name'           => $node_name,
        'source'         => $source,
        'discovered'     => date('Y-m-d'),
        'active'         => true,
        'last_checked'   => date('Y-m-d H:i:s')
    ];
}

// ============================================================
// HILFSFUNKTIONEN
// ============================================================

function http_get($url, $headers = []) {
    $ch = curl_init($url);
    curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
    curl_setopt($ch, CURLOPT_TIMEOUT, REQUEST_TIMEOUT);
    curl_setopt($ch, CURLOPT_FOLLOWLOCATION, true);
    curl_setopt($ch, CURLOPT_MAXREDIRS, 3);
    curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, true);
    curl_setopt($ch, CURLOPT_HTTPHEADER, $headers);
    $result = curl_exec($ch);
    $code   = curl_getinfo($ch, CURLINFO_HTTP_CODE);
    curl_close($ch);
    return ($code >= 200 && $code < 300) ? $result : null;
}

function normalize_url($url) {
    if (!str_starts_with($url, 'http')) $url = 'https://' . $url;
    return rtrim($url, '/');
}

function load_registry() {
    if (!file_exists(REGISTRY_FILE)) return ['nodes' => []];
    return json_decode(file_get_contents(REGISTRY_FILE), true) ?? ['nodes' => []];
}

function load_state() {
    if (!file_exists(STATE_FILE)) return [];
    return json_decode(file_get_contents(STATE_FILE), true) ?? [];
}

function save_state($data) {
    if (!is_dir(dirname(STATE_FILE))) mkdir(dirname(STATE_FILE), 0755, true);
    file_put_contents(STATE_FILE, json_encode($data), LOCK_EX);
}

function log_msg($msg) {
    global $log;
    $log[] = '[' . date('H:i:s') . '] ' . $msg;
}
