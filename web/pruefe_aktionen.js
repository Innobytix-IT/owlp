#!/usr/bin/env node
/* SPDX-License-Identifier: AGPL-3.0-or-later
 * Copyright (C) 2026 Manuel Person, InnoBytix-IT
 *
 * pruefe_aktionen.js -- zaehlt jede Signaling-Aktion, die network.js benutzt,
 * gegen alle DREI Server-Fassungen durch.
 *
 * WARUM ES DAS GIBT
 * -----------------
 * Bug 10 (CLAUDE.md): `relay_plain` fehlte in signaling.php, waehrend Python
 * und Go es hatten. Ein Besucher der oeffentlichen Seite konnte einen Knoten
 * im LAN nicht erreichen -- ohne Fehler, ohne Hinweis.
 *
 * Bug 26: dasselbe spiegelverkehrt. `channel_route` gibt es NUR in
 * signaling.php, nicht in Python und nicht in Go. Auf Stick und Pi blieben
 * ueberregionale Nachrichten lautlos auf der eigenen Insel.
 *
 * Beide haetten in einer Minute auffallen koennen. Genau diese Minute ist
 * dieses Skript. Es gehoert vor jede Auslieferung.
 *
 * WAS ES NICHT PRUEFT -- und warum das wichtig ist
 * ------------------------------------------------
 * Nachrichten-TYPEN (relay_sdp, relay_ice, chat_broadcast ...) reisen
 * Ende-zu-Ende in der Nutzlast. Kein Server muss sie kennen. Wer Typen und
 * Aktionen in einem Suchmuster vermischt, bekommt Fehlalarme -- mir selbst
 * ist das am 01.09.2026 passiert.
 *
 * ZWEITE SCHNITTSTELLE -- von diesem Skript NICHT geprueft
 * ---------------------------------------------------------
 * Der HTTP-Uplink in meshtastic_bridge.py spricht NICHT ueber ?action=,
 * sondern ueber PFADE: `base_url + "/bruecke"` und `+ "/bruecke_raus"`.
 * Das deckt dieses Skript bewusst nicht ab -- wer es fuer vollstaendig
 * haelt, uebersieht die Haelfte.
 *
 * Dabei gemessen am 01.09.2026: Gegen signaling.php funktionieren diese
 * Pfade NICHT.
 *     https://innobytix-it.de/eulennetzwerk/bruecke        -> HTTP 404
 *     https://innobytix-it.de/eulennetzwerk/bruecke_raus   -> HTTP 404
 *     ?action=bruecke                                      -> HTTP 403 (Token noetig)
 * Der Docstring der Bruecke behauptet "spricht direkt mit
 * signaling_server.py (oder signaling.php auf Ionos)". Der Klammerzusatz
 * stimmt fuer den HTTP-Uplink nicht.
 *
 * Aufruf:  node web/pruefe_aktionen.js        (aus dem Projektstamm)
 * Rueckgabe: 0 = alles gedeckt, 1 = Luecke
 *
 * Ausgabe bewusst reines ASCII: Die Python-Konsole auf dem Stick laeuft
 * unter cp1252 (Lehre aus pruefe_merkblatt.js).
 */
'use strict';

const fs   = require('fs');
const path = require('path');

const STAMM = path.resolve(__dirname, '..');
const L = (...t) => console.log(...t);

const KLIENTEN = [
    { datei: '01-ionos-webserver/network.js', name: 'IONOS-Fassung' },
    { datei: 'web/network.js',                name: 'Knotenfassung' },
];

/* Jede Fassung kennt ZWEI Formen, eine Aktion zu behandeln: den Zweig im
 * Verteiler und -- seltener -- ein Abfangen davor. `channel_route` wird in
 * Python und Go bewusst VOR der globalen Sperre abgefangen, weil es
 * blockierendes HTTP macht.
 *
 * Am 01.09.2026 kannte dieses Skript nur die Verteiler-Form und meldete
 * deshalb eine Luecke in Go, die keine war. Ein Pruefwerkzeug, das
 * Fehlalarme erzeugt, wird nach dem zweiten Mal ignoriert -- und dann
 * findet es auch die echten nicht mehr.
 *
 * Die Abfang-Form verlangt die oeffnende Klammer bzw. den Doppelpunkt.
 * Ohne sie wuerde auch eine blosse SCHRANKE mitgezaehlt
 * (`action == "fed_register" || ...`), und die behandelt nichts. */
const SERVER = [
    { datei: '01-ionos-webserver/signaling.php', kurz: 'PHP',
      muster: [/^\s*case\s+'([a-z_]+)'\s*:/gm] },
    { datei: 'web/signaling_server.py',          kurz: 'Python',
      muster: [/^\s*(?:el)?if\s+action\s*==\s*"([a-z_]+)"\s*:/gm] },
    { datei: 'web/signaling_server.go',          kurz: 'Go',
      muster: [/^\s*case\s+"([a-z_]+)"\s*:/gm,
               /^\s*if\s+action\s*==\s*"([a-z_]+)"\s*\{/gm] },
];

/* Bewusst einseitige Aktionen. Jede braucht einen Grund -- sonst ist die
 * Ausnahmeliste nur eine bequemere Form des Wegsehens. */
const AUSNAHMEN = {
    nearby: {
        fehlt_in: ['PHP'],
        grund: 'LAN-Umgebungssuche per Multicast. Nur die Knotenfassung ruft sie, ' +
               'und nur lokale Server koennen sie beantworten. Auf der gehosteten ' +
               'Instanz waere sie sinnlos.',
    },
};

function lies(rel) {
    const p = path.join(STAMM, rel);
    if (!fs.existsSync(p)) return null;
    return fs.readFileSync(p, 'utf8');
}

/* Aktionen aus einer network.js ziehen: ?action=NAME und signal[To](..., 'NAME') */
function aktionenAusKlient(text) {
    const gefunden = new Set();
    for (const m of text.matchAll(/\?action=([a-z_]+)/g))                gefunden.add(m[1]);
    for (const m of text.matchAll(/\bsignal\(\s*'([a-z_]+)'/g))          gefunden.add(m[1]);
    for (const m of text.matchAll(/\bsignalTo\([^,]+,\s*'([a-z_]+)'/g))  gefunden.add(m[1]);
    return gefunden;
}

function handlerAusServer(text, muster) {
    const gefunden = new Set();
    for (const rx of muster) {
        for (const m of text.matchAll(rx)) gefunden.add(m[1]);
    }
    return gefunden;
}

// ---------------------------------------------------------------- einlesen
const benutzt = new Map();          // aktion -> Set von Klientennamen
let fehlend = false;

for (const k of KLIENTEN) {
    const t = lies(k.datei);
    if (t === null) { L('FEHLT: ' + k.datei); fehlend = true; continue; }
    for (const a of aktionenAusKlient(t)) {
        if (!benutzt.has(a)) benutzt.set(a, new Set());
        benutzt.get(a).add(k.name);
    }
}

const handler = new Map();          // kurz -> Set von Aktionen
for (const s of SERVER) {
    const t = lies(s.datei);
    if (t === null) { L('FEHLT: ' + s.datei); fehlend = true; continue; }
    handler.set(s.kurz, handlerAusServer(t, s.muster));
}

if (fehlend) { L(''); L('ABBRUCH: Dateien fehlen.'); process.exit(1); }

// ------------------------------------------------------------------ pruefen
L('');
L('  Signaling-Aktionen gegen alle drei Server-Fassungen');
L('  ' + '='.repeat(72));
L('  ' + 'Aktion'.padEnd(18) + 'PHP    Python Go     benutzt von');
L('  ' + '-'.repeat(72));

const luecken = [];
const geduldet = [];

for (const aktion of [...benutzt.keys()].sort()) {
    const zeile = [];
    const fehlt = [];
    for (const s of SERVER) {
        const da = handler.get(s.kurz).has(aktion);
        zeile.push(da ? 'ja' : 'NEIN');
        if (!da) fehlt.push(s.kurz);
    }
    const wer = [...benutzt.get(aktion)].map(n => n.replace('-Fassung', '')).join(', ');
    L('  ' + aktion.padEnd(18) + zeile.map(z => z.padEnd(7)).join('') + wer);

    if (fehlt.length === 0) continue;
    const aus = AUSNAHMEN[aktion];
    if (aus && fehlt.length === aus.fehlt_in.length
            && fehlt.every(f => aus.fehlt_in.includes(f))) {
        geduldet.push({ aktion, fehlt, grund: aus.grund });
    } else {
        luecken.push({ aktion, fehlt });
    }
}

// -------------------------------------------------------------- Handler ohne Klient
const verwaist = [];
for (const s of SERVER) {
    for (const a of handler.get(s.kurz)) {
        if (!benutzt.has(a)) verwaist.push(s.kurz + ': ' + a);
    }
}

L('');
if (geduldet.length) {
    L('  Bewusst einseitig (mit Begruendung):');
    for (const g of geduldet) {
        L('    ' + g.aktion + ' -- fehlt in ' + g.fehlt.join(', '));
        L('      ' + g.grund.replace(/(.{1,66})(\s|$)/g, '$1\n      ').trim());
    }
    L('');
}

if (verwaist.length) {
    L('  Server kann etwas, das kein Klient ruft (kein Fehler, nur zur Kenntnis):');
    for (const v of [...new Set(verwaist)].sort()) L('    ' + v);
    L('');
}

if (luecken.length === 0) {
    L('  ERGEBNIS: Jede benutzte Aktion ist in allen drei Fassungen gedeckt.');
    L('');
    process.exit(0);
}

L('  ERGEBNIS: ' + luecken.length + ' LUECKE(N) -- das ist die Bug-10/26-Falle:');
for (const l of luecken) {
    L('    ' + l.aktion + ' wird benutzt, fehlt aber in: ' + l.fehlt.join(', '));
}
L('');
L('  Eine Aktion, die ein Klient ruft und ein Server nicht kennt, antwortet');
L('  "Unbekannte Aktion" -- mit HTTP 200. Ein catch sieht das nicht.');
L('');
process.exit(1);
