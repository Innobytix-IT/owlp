// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * test_nachricht_annehmen.js — Wachhund fuer die Reihenfolge in
 * nachrichtAnnehmen() (network.js).
 *
 * Warum es diesen Test gibt
 * -------------------------
 * Im August 2026 hatte network.js eine Luecke: Die Funktion las
 * `msg.schmalband` direkt aus der empfangenen Nachricht und uebersprang
 * daraufhin die Signaturpruefung. Ein einziges Feld im JSON reichte damit,
 * um beliebige Absender-IDs zu faelschen — auch auf dem Notfall-Kanal.
 *
 * Der Fehler war nicht schwer zu finden, aber leicht wieder einzubauen: Er
 * sieht harmlos aus. Deshalb prueft dieser Test nicht das Verhalten, sondern
 * die STRUKTUR — er liest den Quelltext und stellt sicher, dass
 *
 *   1. nur das Aufruf-Argument (der Transport) die Pruefung ueberspringen darf,
 *   2. kein Feld AUS der Nachricht vor der Pruefung gelesen wird,
 *   3. der Herkunftsvermerk `link` (§3.1) erst danach ausgewertet wird.
 *
 * Ein Verhaltenstest ginge hier nicht ohne Browser: nachrichtAnnehmen() liegt
 * in einem ES-Modul mit crypto.subtle-Abhaengigkeiten. Der Strukturtest fasst
 * genau die Eigenschaft, die damals kaputt war, und kostet keine Testumgebung.
 *
 * Aufruf:  node web/test_nachricht_annehmen.js
 *
 * PRUEFE-DEN-TEST
 * ---------------
 * Ein Wachhund, der nie anschlaegt, ist von einem schlafenden nicht zu
 * unterscheiden. Deshalb nimmt der Test optional eine Datei als Argument —
 * damit laesst er sich gegen eine absichtlich kaputte Kopie laufen:
 *
 *   node web/test_nachricht_annehmen.js /pfad/zur/kaputten/network.js
 *
 * Am 04.08.2026 gegen drei eingebaute Rueckfaelle geprueft, alle erkannt:
 *
 *   A  `if (istSchmalband || msg.schmalband)`  → der Fehler von 08/2026
 *      schlaegt an bei: "Feld AUS der Nachricht gelesen" + "nur das
 *      Transport-Argument darf die Pruefung ueberspringen"
 *   B  `if (msg.link === 'narrowband') return true;` vor der Pruefung
 *      schlaegt an bei: "Feld AUS der Nachricht gelesen" + "link wird erst
 *      NACH der Pruefung gelesen"
 *   C  `msg.verifiziert = true;` im link-Zweig
 *      schlaegt an bei: "link setzt nur das Anzeigefeld"
 */

const fs   = require('fs');
const path = require('path');

// Ohne Argument werden beide ausgelieferten Fassungen geprueft. Mit Argument
// eine beliebige Datei — so laesst sich der Wachhund selbst pruefen, indem man
// ihm eine absichtlich kaputte Kopie vorlegt (siehe PRUEFE-DEN-TEST unten).
const DATEIEN = process.argv[2]
    ? [path.resolve(process.argv[2])]
    : [
        path.join(__dirname, 'network.js'),
        path.join(__dirname, '..', '01-ionos-webserver', 'network.js'),
    ];

let bestanden = 0, fehlgeschlagen = 0;
function pruefe(name, fn) {
    try { fn(); console.log(`  OK  ${name}`); bestanden++; }
    catch (e) { console.log(`FAIL  ${name}\n      ${e.message}`); fehlgeschlagen++; }
}

/** Schneidet den Rumpf von nachrichtAnnehmen() heraus (Klammern zaehlen). */
function rumpfLesen(quelle) {
    const start = quelle.indexOf('function nachrichtAnnehmen(');
    if (start < 0) throw new Error('nachrichtAnnehmen() nicht gefunden');
    let i = quelle.indexOf('{', start), tiefe = 0;
    for (let j = i; j < quelle.length; j++) {
        if (quelle[j] === '{') tiefe++;
        else if (quelle[j] === '}' && --tiefe === 0) return quelle.slice(i, j + 1);
    }
    throw new Error('Funktionsende nicht gefunden');
}

/**
 * Alle Bloecke, deren Kopfzeile `muster` enthaelt — Klammern gezaehlt statt
 * per Regex geraten. Ein Muster mit `[\s\S]{0,N}?` bricht still ab, sobald
 * der Block laenger wird als geschaetzt, und meldet dann "nicht gefunden"
 * statt "nicht erfuellt". Genau das ist hier einmal passiert.
 */
function bloeckeAb(quelle, muster) {
    const treffer = [];
    let von = 0;
    for (;;) {
        const i = quelle.indexOf(muster, von);
        if (i < 0) return treffer;
        von = i + muster.length;
        const auf = quelle.indexOf('{', i);
        if (auf < 0) continue;
        let tiefe = 0;
        for (let j = auf; j < quelle.length; j++) {
            if (quelle[j] === '{') tiefe++;
            else if (quelle[j] === '}' && --tiefe === 0) {
                treffer.push([quelle.slice(i, j + 1)]);
                break;
            }
        }
    }
}

/** Entfernt Kommentare — sonst zaehlen Erklaerungen als Code. */
function ohneKommentare(s) {
    return s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/[^\n]*/g, '');
}

for (const datei of DATEIEN) {
    const kurz = path.relative(path.join(__dirname, '..'), datei);
    console.log(`\n--- ${kurz} ---`);

    const rumpf = ohneKommentare(rumpfLesen(fs.readFileSync(datei, 'utf8')));
    const iPruefung = rumpf.indexOf('Ident.pruefeNachricht');

    pruefe('die Signaturpruefung wird ueberhaupt aufgerufen', () => {
        if (iPruefung < 0) throw new Error('Ident.pruefeNachricht(...) fehlt komplett');
    });

    pruefe('vor der Pruefung wird kein Feld AUS der Nachricht gelesen', () => {
        const davor = rumpf.slice(0, iPruefung);
        // Zuweisungen an msg.* sind erlaubt (msg.schmalband = false), Lesen nicht.
        // Ein Lesezugriff ist alles, was NICHT von einem einzelnen '=' gefolgt wird.
        const treffer = [...davor.matchAll(/msg\.(\w+)\s*(=+|[^=\s])/g)]
            .filter(m => !(m[2] === '=' ))          // '=' allein → Zuweisung, ok
            .map(m => m[0].trim());
        if (treffer.length) {
            throw new Error('Lesezugriff vor der Pruefung: ' + treffer.join(', ') +
                ' — genau so entstand die Luecke von 08/2026');
        }
    });

    pruefe('nur das Transport-Argument darf die Pruefung ueberspringen', () => {
        const davor = rumpf.slice(0, iPruefung);
        const returns = [...davor.matchAll(/return\s+(true|false)/g)];
        if (!returns.length) throw new Error('kein frueher return gefunden — Test veraltet?');
        // Jeder fruehe Ausstieg muss im istSchmalband-Zweig liegen.
        const zweig = davor.indexOf('if (istSchmalband)');
        if (zweig < 0) throw new Error('if (istSchmalband) nicht gefunden');
        for (const r of returns) {
            if (r.index < zweig) {
                throw new Error(`frueher "${r[0]}" VOR if (istSchmalband) — ` +
                    'ein zweiter Weg an der Pruefung vorbei');
            }
        }
    });

    pruefe('der Herkunftsvermerk link (§3.1) wird erst NACH der Pruefung gelesen', () => {
        // Schreiben und Lesen auseinanderhalten: Im Schmalband-Zweig wird
        // msg.link GESETZT (der Vermerk soll die Nachricht begleiten, wenn sie
        // dieses Fenster wieder verlaesst). Erlaubt ist das, weil ein
        // geschriebener Wert nichts entscheidet. Verboten ist nur, ihn vor der
        // Pruefung zu LESEN.
        const lesen = [...rumpf.matchAll(/msg\.link\s*(=+|[^=\s])/g)]
            .filter(m => m[1] !== '=');
        if (!/msg\.link/.test(rumpf)) throw new Error('msg.link kommt nicht vor — §3.1 nicht umgesetzt');
        if (!lesen.length) throw new Error('msg.link wird nirgends ausgewertet');
        const iLink = lesen[0].index;
        if (iLink < iPruefung) {
            throw new Error('msg.link wird vor Ident.pruefeNachricht gelesen — ' +
                'damit waere link ein Sicherheitsfeld statt eines Anzeigehinweises');
        }
    });

    pruefe('link setzt nur das Anzeigefeld, niemals "verifiziert"', () => {
        // Die Zeile, die auf link reagiert, darf msg.verifiziert nicht anfassen.
        const m = rumpf.match(/if\s*\([^)]*msg\.link[^)]*\)\s*\{([^}]*)\}/);
        if (!m) throw new Error('erwartete if-Abfrage auf msg.link nicht gefunden');
        if (/verifiziert/.test(m[1])) {
            throw new Error('link veraendert msg.verifiziert — das macht aus einem ' +
                'Anzeigehinweis eine Vertrauensaussage');
        }
        if (!/msg\.schmalband\s*=\s*true/.test(m[1])) {
            throw new Error('erwartet: msg.schmalband = true');
        }
    });

    pruefe('link greift nur bei unbestaetigten Nachrichten', () => {
        if (!/if\s*\(\s*!msg\.verifiziert\s*&&\s*msg\.link/.test(rumpf)) {
            throw new Error('Bedingung "!msg.verifiziert && msg.link" fehlt — sonst ' +
                'bekaeme auch eine korrekt signierte Nachricht das [LoRa]-Kennzeichen');
        }
    });
}

// ---------------------------------------------------------------------------
// A10 — Weitergabe von Funknachrichten
//
// Anders als oben wird hier das VERHALTEN geprueft, nicht nur die Struktur:
// `schmalbandWeitergabeErlaubt()` haengt an nichts ausser der Nachricht, laesst
// sich also aus dem echten Quelltext herausloesen und ausfuehren. Getestet wird
// damit der ausgelieferte Code, keine Nachbildung.
// ---------------------------------------------------------------------------

/** Holt die A10-Entscheidungsfunktion samt Liste aus der Datei und fuehrt sie aus. */
function a10Laden(quelle) {
    const teile = [];
    for (const anker of ['const SCHMALBAND_KANAELE', 'const SCHMALBAND_TTL',
                         'function schmalbandWeitergabeErlaubt']) {
        const start = quelle.indexOf(anker);
        if (start < 0) throw new Error(`${anker} nicht gefunden`);
        let i = quelle.indexOf(anker.startsWith('function') ? '{' : '', start);
        if (!anker.startsWith('function')) {
            // Deklaration bis zum abschliessenden Semikolon der Zeile/Gruppe
            let tiefe = 0, j = start;
            for (; j < quelle.length; j++) {
                const c = quelle[j];
                if (c === '(' || c === '[') tiefe++;
                else if (c === ')' || c === ']') tiefe--;
                else if (c === ';' && tiefe === 0) break;
            }
            teile.push(quelle.slice(start, j + 1));
            continue;
        }
        let tiefe = 0;
        for (let j = i; j < quelle.length; j++) {
            if (quelle[j] === '{') tiefe++;
            else if (quelle[j] === '}' && --tiefe === 0) {
                teile.push(quelle.slice(start, j + 1));
                break;
            }
        }
    }
    // eslint-disable-next-line no-new-func
    return new Function(`${teile.join('\n')}
        return { erlaubt: schmalbandWeitergabeErlaubt,
                 kanaele: SCHMALBAND_KANAELE, ttl: SCHMALBAND_TTL };`)();
}

for (const datei of DATEIEN) {
    const kurz = path.relative(path.join(__dirname, '..'), datei);
    console.log(`\n--- ${kurz}: A10-Weitergabe ---`);

    const quelle = fs.readFileSync(datei, 'utf8');
    const a10 = a10Laden(quelle);
    const nachricht = (extra) => Object.assign(
        { type: 'chat_broadcast', channel: 'notfall', link: 'narrowband' }, extra);

    pruefe('Notfall ueber Funk wird weitergereicht', () => {
        if (!a10.erlaubt(nachricht({}))) throw new Error('abgelehnt, obwohl es der Kernfall ist');
    });

    pruefe('Meshtastic-Unterkanaele zaehlen mit', () => {
        for (const k of ['meshtastic', 'meshtastic:LongFast']) {
            if (!a10.erlaubt(nachricht({ channel: k }))) throw new Error(`${k} abgelehnt`);
        }
    });

    pruefe('ohne den Vermerk link:"narrowband" wird NICHT weitergereicht', () => {
        if (a10.erlaubt(nachricht({ link: undefined }))) {
            throw new Error('eine beliebige unsignierte Nachricht wuerde geflutet');
        }
        if (a10.erlaubt(nachricht({ link: 'irgendwas' }))) throw new Error('fremder Wert akzeptiert');
    });

    pruefe('andere Kanaele bleiben aussen vor', () => {
        for (const k of ['general', 'ki', 'lagebericht', 'national', 'global', '']) {
            if (a10.erlaubt(nachricht({ channel: k }))) {
                throw new Error(`'${k}' wird weitergereicht — die Entscheidung galt ` +
                    'nur Notfall und Meshtastic');
            }
        }
    });

    pruefe('nur Broadcasts — eine Direktnachricht wird nie geflutet', () => {
        if (a10.erlaubt(nachricht({ type: 'chat_direct' }))) {
            throw new Error('chat_direct an alle Nachbarn waere ein Vertraulichkeitsbruch');
        }
    });

    pruefe('die Kanalliste ist eine Positivliste ohne "general"', () => {
        if (!(a10.kanaele instanceof Set)) throw new Error('kein Set');
        if (a10.kanaele.has('general')) {
            throw new Error('general steht drin — damit flutet jede unsignierte ' +
                'Nachricht im Hauptkanal das Netz');
        }
        if (!a10.kanaele.has('notfall')) throw new Error('notfall fehlt');
    });

    pruefe('die TTL ist gedeckelt und kleiner als die Vorgabe 8 (§3)', () => {
        if (!(a10.ttl > 0 && a10.ttl < 8)) {
            throw new Error(`SCHMALBAND_TTL = ${a10.ttl} — ohne echten Deckel ` +
                'ist die Reichweitenbegrenzung wirkungslos');
        }
    });

    pruefe('JEDER relay_messages-Handler reicht weiter, nicht nur einer', () => {
        // Die erste Fassung dieses Tests fragte nur, ob der Aufruf IRGENDWO
        // steht. Er stand — aber im falschen von zwei Handlern: in
        // pollExternal() statt im Haupt-Poll. Die Bruecke speist in den
        // LOKALEN Server ein, also lief A10 im Livetest ins Leere, obwohl
        // alle Tests gruen waren. Deshalb wird jetzt jede Schleife einzeln
        // geprueft.
        const schleifen = bloeckeAb(quelle, 'of msgs.relay_messages');
        if (schleifen.length < 2) {
            throw new Error(`nur ${schleifen.length} relay_messages-Schleife(n) gefunden — ` +
                'Test veraltet, bitte Muster pruefen');
        }
        schleifen.forEach((s, i) => {
            if (!/weiterreichen\(msg,\s*rm\.from,\s*SCHMALBAND_TTL\)/.test(s[0])) {
                throw new Error(`relay_messages-Schleife ${i + 1} von ${schleifen.length} ` +
                    'reicht nicht weiter — dort kommt Funk aber an');
            }
            if (!/nachrichtAnnehmen\(msg,\s*rm\.schmalband === true\)/.test(s[0])) {
                throw new Error(`relay_messages-Schleife ${i + 1} wertet das ` +
                    'Umschlag-Kennzeichen nicht aus — dieselbe Funknachricht ' +
                    'bekaeme je nach Server eine andere Beschriftung');
            }
        });
    });

    pruefe('der WebRTC-Kanal reicht ebenfalls weiter', () => {
        if (!/weiterreichen\(msg,\s*peerId,\s*SCHMALBAND_TTL\)/.test(quelle)) {
            throw new Error('WebRTC-Weg reicht nicht weiter — dann endet die ' +
                'Nachricht nach einem Sprung');
        }
    });

    pruefe('der TTL-Deckel wird auch ohne ttl-Feld wirksam', () => {
        // Schmalband-Nachrichten kommen ohne ttl an. Faellt der Deckel nicht
        // als Startwert ein, ergibt sich 0 und nichts wird weitergereicht.
        const start = quelle.indexOf('function weiterreichen(');
        const rumpf = quelle.slice(start, quelle.indexOf('return anzahl;', start));
        if (!/ttl\s*=\s*ttlDeckel/.test(rumpf)) {
            throw new Error('ohne ttl-Feld bliebe die TTL 0 — die Nachricht bliebe liegen');
        }
        if (!/Math\.min\(ttl,\s*ttlDeckel\)/.test(rumpf)) {
            throw new Error('ein mitgeschicktes hohes ttl wuerde den Deckel aushebeln');
        }
    });
}

console.log(`\n${bestanden} bestanden, ${fehlgeschlagen} fehlgeschlagen`);
process.exit(fehlgeschlagen > 0 ? 1 : 0);
