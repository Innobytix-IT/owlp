#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
//
// Vergleicht die beiden Fassungen des Notfall-Merkblatts.
//
//   web/index.html    Konstante MERKBLATT (JavaScript, Overlay im Programm)
//   web/notfall.html  statisches HTML, ohne JavaScript, zum Ausdrucken
//
// WARUM ES ZWEI GIBT
// Das Merkblatt ist die unterste Ebene: Es soll tragen, wenn Modell, Archiv,
// Netz und Server ausgefallen sind. Bis zum 13.08.2026 stand es
// ausschliesslich im JavaScript von index.html — damit hing ausgerechnet der
// wichtigste Text an einer funktionierenden Skript-Maschine und an einer
// Seite von 150 KB. notfall.html braucht nichts davon: kein JavaScript,
// keinen Server, keine Schriftart von aussen. Sie oeffnet sich per
// Doppelklick, ist im Texteditor lesbar und laesst sich ausdrucken.
// Papier braucht keinen Strom.
//
// WARUM DIESE PRUEFUNG
// Zwei Quellen fuer denselben Inhalt laufen auseinander — dieses Projekt hat
// das dreimal erlebt (CLAUDE.md Nr. 8 und Nr. 10, dazu welcome.html in
// download.php). Bei einem Erste-Hilfe-Text waere die Folge kein falscher
// Nickname, sondern ein falscher Handgriff.
//
// WARUM NODE UND NICHT REGEX
// Ein erster Anlauf las die JavaScript-Konstante mit regulaeren Ausdruecken
// und meldete Unterschiede, die keine waren (mehrzeilige Zeichenketten mit
// '+' zerfielen). Ein Pruefwerkzeug, das falsch liest, ist schlechter als
// keines — es erzieht dazu, seine Meldungen zu ignorieren. Node versteht
// JavaScript selbst; hier wird nichts geraten.
//
// Ausgabe bewusst in reinem ASCII: Der Genesis-Stick bringt sein eigenes
// Python und seine eigene Konsole mit, und die laeuft unter Windows mit
// cp1252. Ein Pruefer, der an einem Hakenzeichen abstuerzt, ist keiner.
//
// Aufruf:  node web/pruefe_merkblatt.js
// Rueckgabe: 0 wenn beide uebereinstimmen, sonst 1.

const fs   = require('fs');
const path = require('path');

const HIER = __dirname;

/**
 * Vereinheitlicht, was nur Schreibweise ist und nicht Inhalt: HTML-Auszeichnung,
 * Entities, Leerraum und Typografie (Gedankenstrich, Anfuehrungszeichen).
 * Alles andere bleibt exakt — bei einem Erste-Hilfe-Text darf die Pruefung
 * keine echten Unterschiede wegnormalisieren.
 */
function saeubern(s) {
    return String(s)
        .replace(/<[^>]+>/g, '')
        .replace(/&nbsp;/g, ' ')
        .replace(/&amp;/g, '&')
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/[–—]/g, '-')       // en/em dash
        .replace(/[„“”]/g, '"') // deutsche/englische Anfuehrungszeichen
        .replace(/[‘’]/g, "'")
        .replace(/ /g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
}

/** Karten aus der JavaScript-Konstante MERKBLATT — von Node selbst gelesen. */
function ausIndex() {
    const quelle = fs.readFileSync(path.join(HIER, 'index.html'), 'utf8');
    const m = quelle.match(/const MERKBLATT = (\[[\s\S]*?\n    \]);/);
    if (!m) {
        console.log('  FEHLER  MERKBLATT nicht in index.html gefunden');
        return null;
    }
    // Eigene Datei, eigener Inhalt — hier wird kein fremder Code ausgefuehrt.
    const karten = eval(m[1]);
    return karten.map(k => ({
        titel:   saeubern(k.titel),
        sofort:  (k.sofort  || []).map(saeubern),
        niemals: (k.niemals || []).map(saeubern),
    }));
}

/** Karten aus der statischen Seite. */
function ausNotfall() {
    let quelle = fs.readFileSync(path.join(HIER, 'notfall.html'), 'utf8');
    quelle = quelle.replace(/<!--[\s\S]*?-->/g, '');
    const karten = [];
    // Nicht ueber </div> abgrenzen: Jede Karte enthaelt selbst <div>-Elemente
    // (die SOFORT/NIEMALS-Beschriftungen), ein nicht-gieriges Muster endet
    // deshalb an der falschen Stelle. Also am Kartenanfang trennen.
    const bloecke = quelle.split('<div class="karte">').slice(1);
    for (const block of bloecke) {
        const titel  = (block.match(/<h2>([\s\S]*?)<\/h2>/) || [, '?'])[1];
        const listen = block.match(/<ul[^>]*>[\s\S]*?<\/ul>/g) || [];
        const punkte = i => i >= listen.length ? []
            : (listen[i].match(/<li>[\s\S]*?<\/li>/g) || []).map(saeubern);
        karten.push({ titel: saeubern(titel), sofort: punkte(0), niemals: punkte(1) });
    }
    return karten;
}

function vergleiche() {
    const a = ausIndex();
    const b = ausNotfall();
    if (!a || !b) return 1;

    console.log(`  index.html   : ${a.length} Karten`);
    console.log(`  notfall.html : ${b.length} Karten`);
    let fehler = 0;

    if (a.length !== b.length) {
        console.log('  FEHLER  Unterschiedliche Kartenzahl');
        fehler++;
    }

    for (let i = 0; i < Math.min(a.length, b.length); i++) {
        const ka = a[i], kb = b[i];
        if (ka.titel !== kb.titel) {
            console.log(`  FEHLER  Karte ${i + 1} Titel: "${ka.titel}" != "${kb.titel}"`);
            fehler++;
            continue;
        }
        for (const feld of ['sofort', 'niemals']) {
            const la = ka[feld], lb = kb[feld];
            if (JSON.stringify(la) === JSON.stringify(lb)) continue;
            fehler++;
            console.log(`  FEHLER  "${ka.titel}" - ${feld.toUpperCase()} weicht ab:`);
            for (const x of la) if (!lb.includes(x)) console.log(`       nur in index.html  : ${x}`);
            for (const x of lb) if (!la.includes(x)) console.log(`       nur in notfall.html: ${x}`);
            if (la.length === lb.length && la.every(x => lb.includes(x))) {
                console.log('       (gleiche Punkte, andere Reihenfolge)');
            }
        }
    }

    if (fehler === 0) {
        const punkte = a.reduce((n, k) => n + k.sofort.length + k.niemals.length, 0);
        console.log(`  OK  beide Fassungen stimmen ueberein (${a.length} Karten, ${punkte} Einzelpunkte)`);
    }
    return fehler ? 1 : 0;
}

console.log('Notfall-Merkblatt - Abgleich der beiden Fassungen\n');
process.exit(vergleiche());
