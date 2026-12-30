<?php
/**
 * tunnel.php -- Durchreiche zu einem Knoten ohne eingehende Erreichbarkeit
 * SPDX-License-Identifier: AGPL-3.0-or-later
 * Copyright (C) 2026 Manuel Person, InnoBytix-IT
 *
 * WOZU
 * ----
 * Ein Heimknoten hinter DS-Lite ist von aussen nicht erreichbar: keine
 * eigene IPv4, kein offener Port, kein Zertifikat. Sein Wikipedia-Archiv
 * ist damit fuer Besucher der oeffentlichen Seite unerreichbar -- und selbst
 * mit Portfreigabe duerfte eine HTTPS-Seite kein http:// abrufen
 * (Mixed Content).
 *
 * Diese Datei macht den Webspace zum Treffpunkt. Der Besucher legt eine
 * Frage ab, der Heimknoten holt sie und legt die Antwort ab. Der Heimknoten
 * baut die Verbindung IMMER selbst auf, nach draussen. Er nimmt nie eine an.
 *
 * DAS KOSTENMODELL -- der Grund fuer den Aufbau
 * ---------------------------------------------
 * Gemessen am 01.09.2026 gegen die Live-Instanz:
 *
 *   12 gleichzeitige Aufrufe von signaling.php  ->  7x 200, 5x 503
 *   20 gleichzeitige Abrufe einer statischen Datei mit If-None-Match
 *                                               -> 20x 304, keine Grenze
 *   Laufzeit 304 vom Heimknoten aus             -> 265 ms
 *   Laufzeit PHP                                -> 123-1638 ms
 *
 * Die Grenze dieses Webspace ist die Zahl GLEICHZEITIG LAUFENDER PHP-
 * Prozesse (etwa sechs), nicht die Zahl der Anfragen: der Zaehler
 * X-WS-RateLimit-Remaining stand die ganze Messung ueber auf 999. Statische
 * Dateien laufen daran vorbei.
 *
 * Daraus folgt der ganze Aufbau -- nur das SCHREIBEN geht durch PHP:
 *
 *   Besucher legt Frage ab      -> PHP      (schreibt)
 *   Knoten holt sie ab          -> statisch (kein PHP)
 *   Knoten legt Antwort ab      -> PHP      (schreibt)
 *   Besucher holt sie ab        -> statisch (kein PHP)
 *
 * Zwei PHP-Aufrufe je Abfrage, beide kurz. Alles Warten ist umsonst.
 *
 * Diese Asymmetrie ist keine IONOS-Eigenheit -- Strato, Netcup und Hetzner
 * Webhosting deckeln ebenso die Ausfuehrung und nicht das Lesen. Was hier
 * IONOS-spezifisch ist, steht in den Konstanten, nicht im Ablauf.
 *
 * NEBEN DER BESTEHENDEN ARCHITEKTUR
 * ----------------------------------
 * Diese Datei fasst `signaling.php` nicht an, teilt keinen Zustand mit ihr
 * und fuegt dem Mesh-Protokoll keine Aktion hinzu (`pruefe_aktionen.js`
 * sieht sie deshalb zu Recht nicht). Faellt sie aus, ist der Zustand exakt
 * der heutige: kein Archiv fuer Fremde, sonst alles wie gehabt.
 *
 * WAS DIESER WEG NICHT LEISTET -- zuerst lesen
 * ---------------------------------------------
 * ER IST OEFFENTLICH, UND ZWAR ZWANGSLAEUFIG. Der Heimknoten muss die Frage
 * ohne PHP lesen koennen, sonst gibt es keinen Kostenvorteil und keinen
 * Grund fuer diese Datei. Also liegt sie in einer statischen Datei, also
 * kann sie jeder lesen, der die Marke aus der Warteschlange nimmt. Dasselbe
 * gilt fuer die Antwort.
 *
 * Ein fruehrer Entwurf behauptete hier, ein Leser der Warteschlange sehe
 * "DASS gefragt wird, nicht WAS". Das war falsch: die Marke steht in der
 * Schlange, und die Fragedatei ist nach ihr benannt.
 *
 * Deshalb gilt: ueber diesen Weg reisen ausschliesslich Nachschlagefragen
 * an ein oeffentliches Lexikon. Niemals eine Direktnachricht, niemals ein
 * Schluessel, niemals etwas aus `notfall`. Dieselbe Grenze wie bei
 * kanal_fanout (CLAUDE.md Nr. 24): oeffentliche Inhalte darf der Vermittler
 * sehen, weil er sie ohnehin sieht -- private nicht, nie.
 *
 * Das eine, was sich schuetzen laesst, ist WER fragt. Der Absender steht
 * deshalb nicht in der oeffentlichen Warteschlange, sondern gesalzen in
 * `tunnel_state.php` -- einer Datei, die der Server ausfuehrt statt
 * ausliefert (Begruendung unten bei den Konstanten).
 *
 * SICHERHEIT -- die vier tragenden Entscheidungen
 * ------------------------------------------------
 * 1. ES REIST NIEMALS EINE URL. Eine Frage ist {typ, archiv, begriff}. Der
 *    Agent baut die kiwix-Adresse selbst aus einer festen Liste. Wuerde hier
 *    eine URL durchgereicht, waere der Agent ein offener Proxy ins Heimnetz
 *    -- Drucker, Paperless, osTicket, Router. Das ist der eine Fehler, der
 *    alles kaputtmacht, und er ist hier baulich ausgeschlossen: es gibt kein
 *    Feld, in dem eine URL Platz haette.
 * 2. DER AGENT WEIST SICH AUS. Ohne das koennte jeder eine Antwort
 *    einschleusen, und sie erschiene beim Besucher als Archivinhalt --
 *    schlimmer als gar keine Antwort, weil sie geglaubt wird (dieselbe
 *    Ueberlegung wie beim verbotenen Mini-Archiv). Geteiltes Geheimnis in
 *    `tunnel_token.php`.
 * 3. DECKEL AN JEDER STELLE. Ohne Begrenzung beschaeftigt ein Fremder den
 *    Heimknoten und braucht nebenbei das PHP-Kontingent auf -- er koennte
 *    also ueber diese Datei das SIGNALING lahmlegen. Deshalb sind die
 *    Grenzen hier straffer, als es fuer den Tunnel allein noetig waere.
 * 4. NUR SCHREIBEN, NIE LESEN. Diese Datei hat bewusst keine Abhol-Aktion.
 *    Wer eine einbaut, hat den Aufbau nicht verstanden und verlegt das
 *    Warten zurueck auf den teuren Weg.
 *
 * ZWEI SCHRANKEN FUER DIE ZWEI EMPFINDLICHEN DATEIEN
 * ---------------------------------------------------
 * `tunnel_token.php` (das Geheimnis) und `tunnel_state.php` (die Absender)
 * duerfen nie ausgeliefert werden.
 *
 *   1. Beide sind .php und beginnen mit `<?php exit; ?>`. Der Server
 *      fuehrt sie aus und gibt nichts aus. Das traegt allein.
 *   2. Zusaetzlich sperrt sie Block 4 der `.htaccess`.
 *
 * Die erste Schranke steckt IN der Datei und kann beim Hochladen nicht
 * verlorengehen. Die zweite kann es -- und tat es am 02.09.2026 auch,
 * zweimal in Folge. Deshalb ist die Reihenfolge beim Ausliefern.
 *
 * ZUM AUFRAEUMEN: Liegen aus einer aelteren Fassung noch
 * `tunnel_state.json` oder `tunnel_token.txt` auf dem Server, muessen sie
 * WEG. Sie werden nicht mehr gelesen, aber sie stehen weiter offen da.
 */

declare(strict_types=1);

header('Content-Type: application/json; charset=utf-8');
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: GET, POST, OPTIONS');
header('Access-Control-Allow-Headers: Content-Type, X-OWLP-Tunnel');
header('Cache-Control: no-store');

if (($_SERVER['REQUEST_METHOD'] ?? '') === 'OPTIONS') { http_response_code(204); exit; }

// -- Ablage ---------------------------------------------------------------
// ZUSTAND liegt oben (gesperrt), die PROJEKTION unten (oeffentlich lesbar).
// Wer beides in eine Datei legt, veroeffentlicht die Absender.
define('TUNNEL_DIR',   __DIR__ . '/tunnel');
define('SCHLANGE',     TUNNEL_DIR . '/warteschlange.json');
// BEIDE tragen die Endung .php und beginnen mit einer Zeile, die PHP
// sofort beendet (siehe PHP_SCHUTZ unten).
//
// ACHTUNG, hier NIE die Zeichenfolge Fragezeichen-Groesserzeichen in
// einen //-Kommentar schreiben: Sie beendet den PHP-Modus AUCH im
// Kommentar. Am 02.09.2026 passiert -- alles danach ging als HTML
// hinaus, die Kopfzeilen waren damit gesendet, und
// http_response_code() blieb wirkungslos. Folge: JEDE Antwort kam
// mit HTTP 200, auch die Ablehnungen. 17 von 21 Pruefungen fielen um.
// In Blockkommentaren wie dem oben ist es harmlos.
//
// WARUM NICHT .txt/.json MIT .htaccess-SPERRE: Am 02.09.2026 beim ersten
// Hochladen gemessen -- der IONOS-Uploader meldete die neue .htaccess mit
// gruenem Haken und 7,41 KB, auf dem Server lag weiter die alte. Nachweis:
// `peers_data.json` 403, `tunnel_state.json` 200, beide Namen in DERSELBEN
// FilesMatch-Regel. Dieselbe Runde hatte schon tunnel.php verschluckt
// (LIVETEST.md kennt das Muster seit dem 01.09.).
//
// Ein Schutz, der davon abhaengt, dass eine Konfigurationsdatei ankommt,
// ist genau der Fehlertyp dieses Projekts: etwas meldet Erfolg, wo keiner
// ist -- und niemand merkt es, weil ein ungeschuetztes Geheimnis genauso
// gut funktioniert wie ein geschuetztes.
//
// Eine .php-Datei kann der Server nicht ausliefern, er fuehrt sie aus. Sie
// endet in der ersten Zeile und gibt nichts aus. Das gilt auf Apache wie
// auf nginx, mit und ohne .htaccess, und es kann beim Hochladen nicht
// verlorengehen -- der Schutz IST die Datei.
//
// Die .htaccess-Regel bleibt trotzdem: zwei Schranken, nicht eine.
define('ZUSTAND',      __DIR__ . '/tunnel_state.php');
define('TOKEN_DATEI',  __DIR__ . '/tunnel_token.php');
define('PHP_SCHUTZ',   "<?php exit; ?>
");

/** Liest eine geschuetzte Datei und wirft die Schutzzeile weg. */
function lies_geschuetzt(string $pfad): string {
    $roh = @file_get_contents($pfad);
    if ($roh === false) return '';
    // Byte-Order-Mark wegwerfen. Kein Editor sollte einen setzen, aber wenn
    // doch, schlaegt der Vergleich unten fehl und die Datei gilt als leer --
    // ein Fehlschlag, dem man nichts ansieht.
    if (strncmp($roh, "ï»¿", 3) === 0) $roh = substr($roh, 3);
    if (strncmp($roh, '<?php', 5) === 0) {
        // Zeilenende beliebig: LF, CRLF oder CR. Ein Uploader, der eine
        // .php-Datei als Text behandelt, wandelt sie um -- und wer nur nach
        // LF sucht, findet dann gar keines und liefert eine leere
        // Zeichenkette zurueck. Das Geheimnis waere still unbrauchbar.
        $nl = strcspn($roh, "
");
        if ($nl >= strlen($roh)) return '';
        $rest = substr($roh, $nl);
        return ltrim($rest, "
");
    }
    return $roh;          // Altbestand ohne Schutzzeile
}

// -- Deckel ---------------------------------------------------------------
define('MARKE_TTL',   120);    // s -- danach gilt eine Frage als verfallen
define('MAX_OFFEN',    40);    // gleichzeitig offene Fragen insgesamt
define('MAX_JE_IP',     5);    // gleichzeitig offene Fragen je Absender
define('MAX_BEGRIFF', 400);    // Bytes
define('MAX_ANTWORT', 65536);  // Bytes -- Text, keine Bilder
define('ERLAUBTE_ARCHIVE', 'allgemein,medizin');
define('ERLAUBTE_TYPEN',   'suche,artikel');

function antwort(array $d, int $code = 200): void {
    http_response_code($code);
    echo json_encode($d, JSON_UNESCAPED_UNICODE);
    exit;
}

/**
 * Geheimnis pruefen. Loopback zaehlt hier bewusst NICHT: Der Agent kommt
 * per Definition von aussen -- eine Loopback-Ausnahme waere eine Tuer ohne
 * Nutzen. (Bei den Bruecken-Endpunkten ist das anders, dort laeuft die
 * Bruecke auch mal auf demselben Rechner.)
 */
function agent_erlaubt(array $eingabe): bool {
    if (!is_file(TOKEN_DATEI)) return false;         // kein Geheimnis -> zu
    $soll = trim(lies_geschuetzt(TOKEN_DATEI));
    if ($soll === '' || strlen($soll) < 16) return false;
    $kopf = (string)($_SERVER['HTTP_X_OWLP_TUNNEL'] ?? '');
    if ($kopf !== '' && hash_equals($soll, $kopf)) return true;
    return hash_equals($soll, (string)($eingabe['token'] ?? ''));
}

function schreibe_atomar(string $ziel, string $inhalt): bool {
    $tmp = $ziel . '.' . bin2hex(random_bytes(4)) . '.tmp';
    if (@file_put_contents($tmp, $inhalt) === false) return false;
    if (!@rename($tmp, $ziel)) { @unlink($tmp); return false; }
    return true;
}

/**
 * Zustand unter Sperre aendern, verfallene Marken raeumen, danach die
 * oeffentliche Warteschlange neu schreiben.
 *
 * Beide Dateien werden ueber eine Temporaerdatei umbenannt. `rename()` ist
 * auf demselben Dateisystem atomar -- ohne das liest der Agent frueher oder
 * spaeter eine halb geschriebene Datei und wirft sie weg, ohne dass es
 * jemand merkt. (Bug-Klasse 19: ein Fehlschlag ohne Empfaenger.)
 */
function zustand_aendern(callable $fn) {
    if (!is_dir(TUNNEL_DIR)) @mkdir(TUNNEL_DIR, 0755, true);
    if (!is_dir(TUNNEL_DIR)) return null;

    $sperre = @fopen(ZUSTAND . '.lock', 'c');
    if (!$sperre) return null;
    flock($sperre, LOCK_EX);

    $d = json_decode(lies_geschuetzt(ZUSTAND), true);
    if (!is_array($d) || !isset($d['offen']) || !is_array($d['offen'])) {
        $d = ['offen' => [], 'stand' => 0, 'salz' => ''];
    }
    // Salz einmal je Installation. Ohne es waere der Absender-Hash eine
    // IPv4 in Verkleidung: 2^32 Moeglichkeiten sind in Sekunden durch.
    if (empty($d['salz'])) $d['salz'] = bin2hex(random_bytes(16));

    $jetzt = time();
    $behalten = [];
    foreach ($d['offen'] as $e) {
        if (!is_array($e) || !isset($e['marke'], $e['ts'])) continue;
        if (!preg_match('/^[0-9a-f]{32}$/', (string)$e['marke'])) continue;
        if ($jetzt - (int)$e['ts'] > MARKE_TTL) {
            @unlink(TUNNEL_DIR . '/frage_' . $e['marke'] . '.json');
            @unlink(TUNNEL_DIR . '/antwort_' . $e['marke'] . '.json');
            continue;
        }
        $behalten[] = $e;
    }
    $d['offen'] = $behalten;

    $ergebnis = $fn($d);
    $d['stand'] = $jetzt;

    schreibe_atomar(ZUSTAND, PHP_SCHUTZ . json_encode($d, JSON_UNESCAPED_UNICODE));

    // Oeffentliche Projektion: nur Marke und Zeit. Kein Absender.
    $oeffentlich = [];
    foreach ($d['offen'] as $e) {
        $oeffentlich[] = ['marke' => $e['marke'], 'ts' => $e['ts']];
    }
    schreibe_atomar(SCHLANGE, json_encode(
        ['stand' => $jetzt, 'offen' => $oeffentlich], JSON_UNESCAPED_UNICODE));

    flock($sperre, LOCK_UN);
    fclose($sperre);
    return $ergebnis;
}

// -- Eingabe --------------------------------------------------------------
$aktion  = (string)($_GET['action'] ?? '');
$eingabe = json_decode((string)file_get_contents('php://input'), true);
if (!is_array($eingabe)) $eingabe = [];

switch ($aktion) {

// -- Besucher legt eine Frage ab ------------------------------------------
case 'frage':
    $typ     = (string)($eingabe['typ']    ?? '');
    $archiv  = (string)($eingabe['archiv'] ?? '');
    $begriff = trim((string)($eingabe['begriff'] ?? ''));

    // Weissliste, keine Filterung: Was nicht genannt ist, ist nicht erlaubt.
    // Dieselbe Bauart wie SCHMALBAND_KANAELE und helpableChannel -- eine
    // Ausschlussliste waere hier einen Tippfehler von einem offenen Proxy
    // entfernt.
    if (!in_array($typ, explode(',', ERLAUBTE_TYPEN), true)
        || !in_array($archiv, explode(',', ERLAUBTE_ARCHIVE), true)) {
        antwort(['ok' => false, 'fehler' => 'Unbekannter Typ oder Archiv'], 400);
    }
    if ($begriff === '' || strlen($begriff) > MAX_BEGRIFF) {
        antwort(['ok' => false, 'fehler' => 'Begriff fehlt oder ist zu lang'], 400);
    }
    // ALLE Steuerzeichen raus, einschliesslich Tabulator, Zeilenumbruch und
    // Wagenruecklauf.
    //
    // Hier stand zuerst ein Muster, das genau diese drei durchliess -- und
    // damit konnte ein Fremder Zeilen im Log des Heimknotens FAELSCHEN: Ein
    // Begriff wie "Wasser" gefolgt von einem Zeilenumbruch und einer
    // erfundenen Fehlermeldung erschien dort als zwei Zeilen. Am 02.09.2026
    // nachgemessen, nachdem Manuel gefragt hatte, ob ueber eine
    // Archivanfrage nicht doch etwas hereinkommen kann.
    //
    // Ein Suchbegriff enthaelt keine Steuerzeichen. Wer sie schickt, hat
    // etwas anderes vor. Der Wagenruecklauf ist dabei der unangenehmste --
    // er ueberschreibt auf einem Terminal die bereits geschriebene Zeile.
    if (preg_match('/[\x00-\x1f\x7f]/', $begriff)) {
        antwort(['ok' => false, 'fehler' => 'Begriff enthaelt Steuerzeichen'], 400);
    }

    $roh_ip = (string)($_SERVER['REMOTE_ADDR'] ?? '?');
    $ergebnis = zustand_aendern(function (array &$d)
                use ($typ, $archiv, $begriff, $roh_ip) {
        $wer = substr(hash('sha256', $d['salz'] . '|' . $roh_ip), 0, 16);

        if (count($d['offen']) >= MAX_OFFEN) {
            return ['ok' => false, 'fehler' => 'Tunnel ausgelastet', 'code' => 503];
        }
        $meine = 0;
        foreach ($d['offen'] as $e) { if (($e['wer'] ?? '') === $wer) $meine++; }
        if ($meine >= MAX_JE_IP) {
            return ['ok' => false, 'fehler' => 'Zu viele offene Fragen', 'code' => 429];
        }

        $marke = bin2hex(random_bytes(16));    // 128 Bit, nicht erratbar
        $ok = @file_put_contents(TUNNEL_DIR . '/frage_' . $marke . '.json',
                json_encode(['typ' => $typ, 'archiv' => $archiv,
                             'begriff' => $begriff, 'ts' => time()],
                            JSON_UNESCAPED_UNICODE));
        if ($ok === false) {
            return ['ok' => false, 'fehler' => 'Ablage nicht schreibbar', 'code' => 500];
        }
        $d['offen'][] = ['marke' => $marke, 'ts' => time(), 'wer' => $wer];
        return ['ok' => true, 'marke' => $marke];
    });

    if ($ergebnis === null) {
        antwort(['ok' => false, 'fehler' => 'Ablage nicht schreibbar'], 500);
    }
    if (empty($ergebnis['ok'])) {
        antwort($ergebnis, (int)($ergebnis['code'] ?? 400));
    }
    antwort(['ok' => true, 'marke' => $ergebnis['marke'], 'ttl' => MARKE_TTL,
             'abholen' => 'tunnel/antwort_' . $ergebnis['marke'] . '.json']);

// -- Heimknoten legt die Antwort ab ---------------------------------------
case 'antwort':
    if (!agent_erlaubt($eingabe)) {
        antwort(['ok' => false, 'fehler' => 'Tunnel-Endpunkt: Geheimnis noetig'], 403);
    }
    $marke = (string)($eingabe['marke'] ?? '');
    if (!preg_match('/^[0-9a-f]{32}$/', $marke)) {
        antwort(['ok' => false, 'fehler' => 'Ungueltige Marke'], 400);
    }
    $inhalt = (string)($eingabe['inhalt'] ?? '');
    if (strlen($inhalt) > MAX_ANTWORT) {
        antwort(['ok' => false, 'fehler' => 'Antwort zu gross', 'grenze' => MAX_ANTWORT], 413);
    }

    $stand = zustand_aendern(function (array &$d) use ($marke, $inhalt, $eingabe) {
        $neu = []; $treffer = false;
        foreach ($d['offen'] as $e) {
            if (($e['marke'] ?? '') === $marke) { $treffer = true; continue; }
            $neu[] = $e;
        }
        if (!$treffer) return false;          // unbekannt oder verfallen
        $d['offen'] = $neu;
        schreibe_atomar(TUNNEL_DIR . '/antwort_' . $marke . '.json',
            json_encode(['marke'  => $marke,     // damit der Besucher pruefen kann
                         'ok'     => (bool)($eingabe['gefunden'] ?? true),
                         'titel'  => (string)($eingabe['titel']  ?? ''),
                         'inhalt' => $inhalt,
                         'quelle' => (string)($eingabe['quelle'] ?? ''),
                         'ts'     => time()], JSON_UNESCAPED_UNICODE));
        @unlink(TUNNEL_DIR . '/frage_' . $marke . '.json');
        return true;
    });

    if ($stand === null)  antwort(['ok' => false, 'fehler' => 'Ablage nicht schreibbar'], 500);
    if ($stand === false) antwort(['ok' => false, 'fehler' => 'Marke unbekannt oder verfallen'], 404);
    antwort(['ok' => true]);

// -- Diagnose: sagt, OB das Geheimnis lesbar ist, nie WELCHES ------------
// Herausgegeben werden nur Laengen und ein 32-Bit-Fingerabdruck. Aus dem
// laesst sich ein 256-Bit-Zufallswert nicht zurueckrechnen.
//
// Es gibt sie, weil am 02.09.2026 beim ersten Live-Lauf das Geheimnis
// abgewiesen wurde und von aussen nicht zu unterscheiden war, WARUM: Datei
// nicht da? Nicht lesbar? Andere Zeilenenden? Falscher Wert? Ein Fehlschlag,
// der keine Auskunft gibt, kostet mehr als er schuetzt.
case 'selbsttest':
    $roh  = @file_get_contents(TOKEN_DATEI);
    $soll = trim(lies_geschuetzt(TOKEN_DATEI));
    antwort([
        'ok'             => true,
        'datei_da'       => is_file(TOKEN_DATEI),
        'lesbar'         => $roh !== false,
        'roh_bytes'      => $roh === false ? 0 : strlen($roh),
        'beginnt_mit_php'=> $roh !== false && strncmp(ltrim($roh, "ï»¿"), '<?php', 5) === 0,
        'zeilenende'     => $roh === false ? '?'
                            : (strpos($roh, "
") !== false ? 'CRLF'
                            : (strpos($roh, "
")   !== false ? 'LF'
                            : (strpos($roh, "
")   !== false ? 'CR' : 'keines'))),
        'geheim_zeichen' => strlen($soll),
        'geheim_pruef'   => $soll === '' ? '' : substr(hash('sha256', $soll), 0, 16),
        'ablage_da'      => is_dir(TUNNEL_DIR),
        'ablage_schreib' => is_dir(TUNNEL_DIR) && is_writable(TUNNEL_DIR),
    ]);

default:
    antwort(['ok' => false, 'fehler' => 'Unbekannte Aktion: ' . $aktion,
             'hinweis' => 'Abgeholt wird NICHT ueber diese Datei, sondern statisch: '
                        . 'tunnel/warteschlange.json (Knoten) bzw. '
                        . 'tunnel/antwort_<marke>.json (Besucher). Das ist der ganze Sinn.'], 400);
}
