<?php
// Eulennetzwerk ZIP-Download
// Baut die ZIP dynamisch aus den Dateien im selben Verzeichnis

$base = __DIR__;

/**
 * Knoten-Variante hat Vorrang.
 *
 * Diese Instanz ist das oeffentliche Schaufenster und laeuft bewusst
 * gedrosselt: MAX_PEERS fest auf 8, kein channel_route, also keine
 * ueberregionalen Kanaele. Das ist fuer die gehostete Seite richtig — sie
 * soll keine Rechen- und Weiterleitungslast tragen.
 *
 * Wer sich hier ein Paket herunterlaedt, will aber genau das Gegenteil:
 * einen vollwertigen Knoten. Bis 06.08.2026 bekam er trotzdem die
 * gedrosselte Fassung, weil download.php nur aus dem eigenen Verzeichnis
 * packte — nachgewiesen am ausgelieferten ZIP:
 *
 *     network.js im Paket == 01-ionos-webserver/network.js
 *     MAX_PEERS = 8,  channel_route: 0 Treffer
 *
 * Ein Betreiber auf einem starken Rechner war damit auf Schaufenster-
 * Niveau festgenagelt, ohne es zu merken.
 *
 * Liegt eine Datei unter knoten/, wird sie bevorzugt. Fehlt das
 * Verzeichnis, bleibt alles wie zuvor — aber LIES_MICH.txt sagt dann
 * ausdruecklich, dass die gedrosselte Fassung drin ist. Ein stiller
 * Rueckfall waere hier das Schlimmste: Man saehe dem Paket nicht an,
 * was man bekommen hat.
 */
define('KNOTEN_DIR', __DIR__ . DIRECTORY_SEPARATOR . 'knoten');

function quelle_fuer(string $name): ?string {
    $knoten = KNOTEN_DIR . DIRECTORY_SEPARATOR . $name;
    if (is_file($knoten)) return $knoten;
    $hier = __DIR__ . DIRECTORY_SEPARATOR . $name;
    return is_file($hier) ? $hier : null;
}

// Welche Dateien kommen tatsaechlich aus knoten/? Wird unten in
// LIES_MICH.txt benannt, damit die Herkunft im Paket nachlesbar ist.
$aus_knoten = [];

$lies_mich = "EULENNETZWERK — EIGENER KNOTEN\n"
           . "================================\n\n"
           . "Option A — Fertige Programmdatei (empfohlen):\n"
           . "  Windows: Doppelklick auf starten.bat\n"
           . "  Linux:   ./starten.sh\n\n"
           . "Option B — Python vorhanden:\n"
           . "  python signaling_server.py\n"
           . "  (oder: python3 signaling_server.py)\n\n"
           . "Option C — Selbst kompilieren (Go erforderlich):\n"
           . "  go build -o OWLP_Server signaling_server.go\n\n"
           . "Danach im Browser oeffnen:\n"
           . "  http://localhost:8080/welcome.html\n\n"
           . "Das Netz verbindet sich automatisch mit Nachbarn im WLAN.\n";

$starten_bat = "@echo off\n"
             . "echo Starte Eulennetzwerk...\n"
             . "python signaling_server.py 2>nul && goto :done\n"
             . "python3 signaling_server.py 2>nul && goto :done\n"
             . "if exist OWLP_Server.exe ( OWLP_Server.exe && goto :done )\n"
             . "echo FEHLER: Weder Python noch OWLP_Server.exe gefunden.\n"
             . "echo Bitte lies LIES_MICH.txt fuer Anweisungen.\n"
             . "pause\n"
             . ":done\n";

$starten_sh = "#!/bin/bash\n"
            . "echo 'Starte Eulennetzwerk...'\n"
            . "python3 signaling_server.py 2>/dev/null && exit 0\n"
            . "python signaling_server.py 2>/dev/null && exit 0\n"
            . "if [ -f ./owlp_server_arm ]; then chmod +x ./owlp_server_arm && ./owlp_server_arm && exit 0; fi\n"
            . "if [ -f ./owlp_server ]; then chmod +x ./owlp_server && ./owlp_server && exit 0; fi\n"
            . "echo 'FEHLER: Kein startbares Programm gefunden.'\n"
            . "echo 'Bitte lies LIES_MICH.txt'\n";

// Dateien die immer enthalten sind
$web_files = [
    'welcome.html',
    'index.html',
    'network.js',
    // Ohne diese beiden gibt es keine Identität und keine
    // Signaturprüfung — der Knoten wäre nicht lauffähig.
    'identity.js',
    'nacl-fast.js',
    // transport.js ebenso: network.js importiert es in Zeile 16
    // bedingungslos. Fehlt es, scheitert der ES-Modul-Import, und damit
    // lädt network.js überhaupt nicht — window.IlijaNetwork bleibt
    // undefiniert, kein Netz, kein Chat. Bis 08/2026 fehlte die Datei in
    // allen drei ZIP-Bauern; das heruntergeladene Paket ergab einen toten
    // Knoten.
    'transport.js',
    'owlp-chat-widget.js',
    'hilfe.html',
    // welcome.html verlinkt diese Seite. Fehlte sie im Paket, haette jeder
    // Empfaenger einen toten Link an der Stelle, an der erklaert wird, was
    // er da ueberhaupt bekommen hat.
    'was-ist-owlp.html',
    // Das Notfall-Merkblatt als eigenständige Seite: kein JavaScript, kein
    // Server, keine Schriftart von außen. Sie ist die unterste Ebene des
    // Pakets — sie öffnet sich per Doppelklick, ist im Texteditor lesbar
    // und zum Ausdrucken gedacht. Bis 13.08.2026 gab es sie nur als
    // JavaScript-Konstante in index.html; damit hing ausgerechnet der
    // Text, der tragen soll wenn alles andere ausfällt, an einer
    // funktionierenden Skript-Maschine.
    // Beide Fassungen prüft `node web/pruefe_merkblatt.js` gegeneinander.
    'notfall.html',
    // Ohne diese Kennung kann ein Knoten nicht merken, dass er veraltet ist —
    // start.py vergleicht sie mit version.json auf dem Server. Ein Stick von
    // vor drei Monaten haette sonst weder Merkblatt noch Notfall-Zuordnung
    // und wuesste es nicht.
    'VERSION',
    'hotspot.bat',
    'hotspot.ps1',
];

// Optionale Binaerdateien
$optional_bins = [
    'OWLP_Server.exe',
    'owlp_server',
    'owlp_server_arm',
    'signaling_server.py',
    'signaling_server.go',
    'build_go.bat',
    'build_exe.bat',
];

// Erst aufloesen, dann packen. Die Reihenfolge ist Absicht: LIES_MICH.txt
// soll benennen koennen, welche Variante wirklich im Paket liegt — das geht
// nur, wenn die Herkunft jeder Datei vorher feststeht.
$zu_packen = [];
foreach (array_merge($web_files, $optional_bins) as $f) {
    $pfad = quelle_fuer($f);
    if ($pfad === null) continue;              // optional, darf fehlen
    $zu_packen[$f] = $pfad;
    if (strncmp($pfad, KNOTEN_DIR, strlen(KNOTEN_DIR)) === 0) {
        $aus_knoten[] = $f;
    }
}

// Herkunft ins Paket schreiben. Ohne diese Zeilen sieht man dem ZIP nicht
// an, ob es die volle oder die gedrosselte Fassung enthaelt — und genau
// dieser Unterschied entscheidet, wie viele Nachbarn ein Knoten traegt.
// Die Fassungs-Angabe haengt an network.js, nicht daran, ob ueberhaupt
// etwas aus knoten/ kam. Dort stehen MAX_PEERS und channel_route — nur
// mit dieser Datei stimmen die Zusagen darunter.
//
// Die erste Fassung dieser Stelle fragte bloss `if ($aus_knoten)`. Am
// 06.08.2026 lagen kurzzeitig welcome.html und index.html in knoten/,
// network.js aber noch nicht: Das Paket haette "vollwertiger Knoten,
// MAX_PEERS 8/16/32" behauptet und die gedrosselte network.js beigelegt.
// Wer eine Eigenschaft zusagt, muss die Datei pruefen, die sie traegt —
// nicht irgendeine aus derselben Gruppe.
$voll = in_array('network.js', $aus_knoten, true);

if ($voll) {
    $lies_mich .= "\nFassung: vollwertiger Knoten\n"
               .  "  Angepasst gegenueber der gehosteten Seite: "
               .  implode(', ', $aus_knoten) . "\n"
               .  "  MAX_PEERS passt sich dem Geraet an (8 / 16 / 32),\n"
               .  "  ueberregionale Kanaele (national, global) sind moeglich.\n";
} elseif ($aus_knoten) {
    $lies_mich .= "\nFassung: gemischt — bitte pruefen\n"
               .  "  Angepasst: " . implode(', ', $aus_knoten) . "\n"
               .  "  ABER network.js stammt aus der gehosteten Seite:\n"
               .  "  MAX_PEERS bleibt fest auf 8, ueberregionale Kanaele fehlen.\n"
               .  "  Wer dieses Paket bereitstellt, sollte web/network.js\n"
               .  "  nach knoten/ legen.\n";
} else {
    $lies_mich .= "\nFassung: gedrosselt (wie die gehostete Seite)\n"
               .  "  ACHTUNG: Dieses Paket enthaelt die Schaufenster-Fassung.\n"
               .  "  MAX_PEERS ist fest auf 8, ueberregionale Kanaele fehlen.\n"
               .  "  Auf dem Server fehlt das Verzeichnis knoten/ — wer das\n"
               .  "  Paket bereitstellt, sollte die Knoten-Variante dorthin\n"
               .  "  legen (network.js, index.html aus web/).\n";
}

// ZIP in Memory aufbauen
$zip_path = tempnam(sys_get_temp_dir(), 'owlp_') . '.zip';
$zip = new ZipArchive();
if ($zip->open($zip_path, ZipArchive::CREATE) !== true) {
    http_response_code(500);
    echo 'ZIP konnte nicht erstellt werden.';
    exit;
}

$zip->addFromString('LIES_MICH.txt', $lies_mich);
$zip->addFromString('starten.bat', $starten_bat);
$zip->addFromString('starten.sh', $starten_sh);

// Der Name im Archiv bleibt immer der schlichte Dateiname — ob die Datei
// aus knoten/ stammt, darf der Empfaenger nicht merken muessen. Sein Paket
// soll sich entpacken und starten lassen, ohne Unterverzeichnisse.
foreach ($zu_packen as $name => $pfad) {
    $zip->addFile($pfad, $name);
}

$zip->close();

// Ausliefern
header('Content-Type: application/zip');
header('Content-Disposition: attachment; filename="Eulennetzwerk.zip"');
header('Content-Length: ' . filesize($zip_path));
header('Cache-Control: no-cache');
readfile($zip_path);
unlink($zip_path);
exit;
