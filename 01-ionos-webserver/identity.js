// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
//
// OWLP — Schluesselbasierte Identitaet
//
// Bis hierher vergab der Signaling-Server die Peer-ID: Der Client wuenschte
// sich eine Zufallszahl, der Server nickte sie ab, sofern sie frei war. Wer
// wusste, welche ID jemand benutzt, konnte sie nach dessen Abmeldung selbst
// beanspruchen und trat fuer alle anderen als diese Person auf.
//
// Hier kehrt sich das um: Jeder Knoten erzeugt einmalig ein Ed25519-
// Schluesselpaar, und die Peer-ID ist der Fingerabdruck des oeffentlichen
// Schluessels. Eine ID laesst sich damit nicht mehr aussuchen — sie faellt
// aus dem Schluessel heraus. Wer eine fremde ID fuehren will, muesste den
// zugehoerigen privaten Schluessel besitzen.
//
// Verwendet wird tweetnacl (nacl-fast.js), weil der Browser seine eigene
// Krypto (crypto.subtle) nur ueber HTTPS oder localhost freigibt. OWLP
// laeuft im Normalfall aber ueber http://192.168.x.x — dort gaebe es sonst
// gar keine Signaturen.

const IDENT_SPEICHER = 'owlp_identity_v1';
const BC_KANAL       = 'owlp_identity_v1';
const QUERY_TIMEOUT  = 80; // ms — genug fuer Browser-Antwort, kurz genug fuer Startup

// ── Hilfsfunktionen ────────────────────────────────────────────────────────

function bytesZuHex(bytes) {
    return Array.from(bytes).map(b => b.toString(16).padStart(2, '0')).join('');
}

function hexZuBytes(hex) {
    const out = new Uint8Array(hex.length / 2);
    for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.substr(i * 2, 2), 16);
    return out;
}

function bytesZuB64(bytes) {
    let s = '';
    for (const b of bytes) s += String.fromCharCode(b);
    return btoa(s);
}

function b64ZuBytes(b64) {
    const s = atob(b64);
    const out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
}

function nacl() {
    const n = (typeof window !== 'undefined' && window.nacl) || (typeof self !== 'undefined' && self.nacl);
    if (!n) throw new Error('nacl-fast.js wurde nicht geladen — ohne die Krypto-Bibliothek gibt es keine Identitaet.');
    return n;
}

// ── Fingerabdruck ──────────────────────────────────────────────────────────

// 16 Byte = 128 Bit. Kuerzere Fingerabdruecke (etwa die frueheren 64 Bit)
// waeren angreifbar: Ein Gegner koennte so lange Schluessel erzeugen, bis
// einer denselben Fingerabdruck ergibt wie sein Opfer. Bei 128 Bit ist das
// ausser Reichweite.
const ID_BYTES = 16;

export function idAusPubkey(pubkey) {
    // nacl.hash ist SHA-512; die vorderen 16 Byte ergeben die ID.
    return bytesZuHex(nacl().hash(pubkey).slice(0, ID_BYTES));
}

// ── Identitaet laden oder erzeugen ─────────────────────────────────────────

let _identitaet = null;
let _bcKanal    = null; // BroadcastChannel des Tabs, der die PKS haelt (bleibt offen)

/**
 * Async-Initialisierung — einmalig in join() aufrufen, bevor identitaet()
 * genutzt wird.
 *
 * Koordination via BroadcastChannel:
 *   - Tab 1 fragt: "Nutzt jemand die PKS?" — keine Antwort → Tab 1 beansprucht sie.
 *   - Tab 2 fragt spaeter — Tab 1 antwortet "belegt" → Tab 2 bekommt Session-ID.
 *   - Browser-Neustart: kein Tab antwortet → erstes Tab beansprucht PKS erneut.
 *
 * Damit bleibt die persistente Geraete-Identitaet (PKS, wichtig fuer THW/
 * Einsatzkraefte-Szenarien) erhalten, waehrend mehrere gleichzeitige Tabs
 * keine ID-Kollision mehr erzeugen.
 */
export async function initialisiereIdentitaet() {
    if (_identitaet) return;

    let seed = null;
    let neu  = false;

    // 1. Gleicher Tab, Page-Reload — sessionStorage enthaelt bereits den Seed.
    try {
        const roh = sessionStorage.getItem(IDENT_SPEICHER);
        if (roh) {
            const daten = JSON.parse(roh);
            if (daten?.seed) {
                const k = b64ZuBytes(daten.seed);
                if (k.length === 32) {
                    seed = k;
                    // Stimmt der Seed mit der localStorage-PKS ueberein, ist
                    // dieser Tab der PKS-Halter — Listener muss auch nach Reload
                    // wieder aktiv sein, sonst kann ein neuer Tab die PKS stehlen.
                    try {
                        const lokalRoh = localStorage.getItem(IDENT_SPEICHER);
                        if (lokalRoh && JSON.parse(lokalRoh).seed === daten.seed) {
                            _starteLauschen();
                        }
                    } catch (_) {}
                }
            }
        }
    } catch (e) {
        console.warn('[OWLP Identitaet] sessionStorage unlesbar:', e);
    }

    // 2. Neuer Tab: BroadcastChannel-Koordination fuer die Geraete-PKS.
    if (!seed) seed = await _beanspruche();

    // 3. Erste Inbetriebnahme dieses Geraets: noch kein localStorage-Eintrag.
    //    Wichtig: nur wenn localStorage LEER ist — nicht wenn die PKS bloss
    //    von einem anderen Tab gehalten wird (_beanspruche gibt in beiden
    //    Faellen null zurueck, aber nur im Leer-Fall darf eine neue PKS
    //    entstehen).
    if (!seed) {
        let pksVorhanden = false;
        try { pksVorhanden = !!localStorage.getItem(IDENT_SPEICHER); } catch (_) {}
        if (!pksVorhanden) seed = _erzeugePKS();
    }

    // 4. Letzter Ausweg: reine Session-Identitaet (z.B. privater Modus oder
    //    PKS bereits von einem anderen Tab gehalten).
    if (!seed) {
        seed = nacl().randomBytes(32);
        neu  = true;
        try { sessionStorage.setItem(IDENT_SPEICHER, JSON.stringify({ seed: bytesZuB64(seed), erstellt: new Date().toISOString() })); } catch (_) {}
        console.warn('[OWLP Identitaet] Nur Session-Identitaet moeglich (privater Modus?).');
    }

    const keyPair = nacl().sign.keyPair.fromSeed(seed);
    _identitaet = {
        id:        idAusPubkey(keyPair.publicKey),
        pubkey:    keyPair.publicKey,
        pubkeyHex: bytesZuHex(keyPair.publicKey),
        keyPair,
        neu,
    };
}

/** Prueft per BroadcastChannel ob die localStorage-PKS frei ist. */
async function _beanspruche() {
    let lokalRoh;
    try { lokalRoh = localStorage.getItem(IDENT_SPEICHER); } catch (_) { return null; }
    if (!lokalRoh) return null; // noch keine PKS → _erzeugePKS() uebernimmt

    return new Promise(resolve => {
        const kanal = new BroadcastChannel(BC_KANAL);
        let belegt = false;

        kanal.onmessage = e => { if (e.data?.typ === 'pks_belegt') belegt = true; };
        kanal.postMessage({ typ: 'pks_anfrage' });

        setTimeout(() => {
            kanal.close();
            if (belegt) { resolve(null); return; } // anderer Tab haelt PKS

            try {
                const daten = JSON.parse(lokalRoh);
                const kandidat = b64ZuBytes(daten.seed);
                if (kandidat.length === 32) {
                    try { sessionStorage.setItem(IDENT_SPEICHER, lokalRoh); } catch (_) {}
                    _starteLauschen();
                    resolve(kandidat);
                    return;
                }
            } catch (_) {}
            resolve(null);
        }, QUERY_TIMEOUT);
    });
}

/** Erzeugt eine neue PKS, speichert sie in localStorage + sessionStorage. */
function _erzeugePKS() {
    try {
        const seed   = nacl().randomBytes(32);
        const eintrag = JSON.stringify({ seed: bytesZuB64(seed), erstellt: new Date().toISOString() });
        try { localStorage.setItem(IDENT_SPEICHER, eintrag); } catch (_) {}
        try { sessionStorage.setItem(IDENT_SPEICHER, eintrag); } catch (_) {}
        _starteLauschen();
        return seed;
    } catch (e) {
        console.warn('[OWLP Identitaet] PKS-Erzeugung fehlgeschlagen:', e);
        return null;
    }
}

/** Oeffnet den BroadcastChannel dauerhaft — antwortet auf Anfragen anderer Tabs. */
function _starteLauschen() {
    if (_bcKanal) return;
    _bcKanal = new BroadcastChannel(BC_KANAL);
    _bcKanal.onmessage = e => {
        if (e.data?.typ === 'pks_anfrage') _bcKanal.postMessage({ typ: 'pks_belegt' });
    };
}

/**
 * Liefert die (bereits initialisierte) Identitaet — synchron, schnell.
 * Setzt voraus dass initialisiereIdentitaet() abgewartet wurde.
 *
 * @returns {{ id: string, pubkey: Uint8Array, pubkeyHex: string, keyPair: object, neu: boolean }}
 */
export function identitaet() {
    if (!_identitaet) throw new Error('[OWLP] identitaet() vor initialisiereIdentitaet() aufgerufen');
    return _identitaet;
}

// ── Signieren und Pruefen ──────────────────────────────────────────────────
//
// Schluessel und Signaturen werden hexadezimal uebertragen, nicht als
// Base64. Base64 waere kuerzer, aber OWLP soll sich von einem Papier-
// ausdruck neu bauen lassen (Spec §13.5, "printability"): Hex kennt nur
// 0-9 und a-f, laesst sich in Vierergruppen vorlesen und abtippen und
// verwechselt kein grosses O mit einer Null. Base64 unterscheidet Gross-
// und Kleinschreibung und enthaelt +, / und = — beim Abschreiben von
// Papier eine Fehlerquelle.

/**
 * Signiert beliebige Daten mit dem privaten Schluessel dieses Geraets.
 * @returns {string} Signatur als 128 Hex-Zeichen (Spec §13.3)
 */
export function signiere(text) {
    const daten = new TextEncoder().encode(text);
    return bytesZuHex(nacl().sign.detached(daten, identitaet().keyPair.secretKey));
}

/**
 * Prueft eine Signatur gegen einen oeffentlichen Schluessel.
 * @param {string} text      die signierten Daten
 * @param {string} sigHex    Signatur, 128 Hex-Zeichen
 * @param {string} pubkeyHex oeffentlicher Schluessel, 64 Hex-Zeichen
 */
export function pruefe(text, sigHex, pubkeyHex) {
    try {
        if (!text || !sigHex || !pubkeyHex) return false;
        const daten  = new TextEncoder().encode(text);
        const sig    = hexZuBytes(sigHex);
        const pubkey = hexZuBytes(pubkeyHex);
        if (sig.length !== 64 || pubkey.length !== 32) return false;
        return nacl().sign.detached.verify(daten, sig, pubkey);
    } catch (e) {
        return false;
    }
}

/**
 * Prueft, ob ein oeffentlicher Schluessel wirklich zu einer Peer-ID gehoert.
 * Ohne diese Pruefung koennte ein Server einen fremden Schluessel unter
 * einer beliebigen ID ausliefern.
 */
export function pubkeyPasstZuId(pubkeyHex, id) {
    try {
        const pubkey = hexZuBytes(pubkeyHex);
        if (pubkey.length !== 32) return false;
        return idAusPubkey(pubkey) === id;
    } catch (e) {
        return false;
    }
}

// ── Kanonische Form signierter Nachrichten ─────────────────────────────────

/**
 * Bringt eine Nachricht in genau die Zeichenfolge, ueber die signiert wird.
 *
 * Wichtig ist die feste Feldreihenfolge: Wuerde man das Objekt einfach per
 * JSON.stringify serialisieren, haenge das Ergebnis von der zufaelligen
 * Schluesselreihenfolge ab und dieselbe Nachricht ergaebe je nach Absender
 * eine andere Signatur. Ebenso wichtig ist, dass jedes Feld enthalten ist,
 * das den Sinn der Nachricht traegt — was hier fehlt, koennte unterwegs
 * unbemerkt veraendert werden.
 */
function feld(wert) {
    const s = String(wert ?? '');
    // Laenge in Bytes, nicht in Zeichen: Sonst rechnen JavaScript und die
    // Server-Sprachen bei Umlauten oder Emoji unterschiedlich, und eine
    // gueltige Signatur wuerde faelschlich abgelehnt.
    return new TextEncoder().encode(s).length + ':' + s;
}

export function signaturBasis(msg) {
    // Jedes Feld traegt seine Laenge vor sich her. Damit ist die Zerlegung
    // eindeutig — ein Text, der selbst wie ein Feldtrenner aussieht, kann
    // die Struktur nicht verschieben. Ein unsichtbares Trennzeichen waere
    // hier fragil: Dieselbe Berechnung muss in JavaScript, Go, Python und
    // PHP Zeichen fuer Zeichen dasselbe ergeben, und was man nicht sieht,
    // geht beim Uebertragen verloren.
    // Das Praefix trennt die Anwendungsfaelle: Eine Signatur aus der
    // Anmeldung kann so nicht als Chat-Nachricht durchgehen.
    return 'owlp-msg-v1' + [
        msg.type, msg.from, msg.to, msg.channel,
        msg.text, msg.timestamp, msg.msg_id,
        // Kettenfelder: laufende Nummer und Fingerabdruck der vorherigen
        // Nachricht desselben Absenders. Sie muessen mitsigniert werden,
        // sonst koennte ein Zwischenknoten die Kette umhaengen und das
        // Unterschlagen einzelner Nachrichten bliebe unsichtbar.
        msg.seq, msg.prev,
    ].map(feld).join('');
}

// ── Kette je Absender ──────────────────────────────────────────────────────
//
// Jeder Absender fuehrt seine eigene, fortlaufende Kette: Nachricht 5 nennt
// den Fingerabdruck von Nachricht 4. Wer 4 und 6 hat, aber nicht 5, sieht
// die Luecke und kann gezielt danach fragen.
//
// Bewusst keine gemeinsame Kette ueber alle Teilnehmer: Die muesste
// staendig abgestimmt werden (der teure Teil einer Blockchain), waere auf
// Akkugeraeten unbezahlbar und braeuchte gleichzeitig erreichbare Knoten —
// im Krisenfall gerade nicht gegeben. Zwei Nachrichten verschiedener
// Absender widersprechen sich ohnehin nie, es gibt also nichts zu einigen.

const KETTE_SPEICHER = 'owlp_kette_v1';

let _kette = null;

function ketteLaden() {
    if (_kette) return _kette;
    _kette = { seq: 0, letzterHash: '' };
    try {
        const roh = localStorage.getItem(KETTE_SPEICHER);
        if (roh) {
            const d = JSON.parse(roh);
            if (Number.isInteger(d?.seq) && d.seq >= 0) {
                _kette = { seq: d.seq, letzterHash: String(d.letzterHash || '') };
            }
        }
    } catch (e) {
        console.warn('[OWLP Kette] Stand unlesbar, beginne neu:', e);
    }
    return _kette;
}

function ketteSpeichern() {
    try {
        localStorage.setItem(KETTE_SPEICHER, JSON.stringify(_kette));
    } catch (e) { /* privater Modus — Kette gilt nur fuer diese Sitzung */ }
}

/**
 * Fingerabdruck einer Nachricht: die vorderen 16 Byte des SHA-512 ueber
 * ihre Signaturbasis. Gekuerzt, weil die Kette bei jeder Nachricht
 * mitgeschickt wird und ueber Funk jedes Byte zaehlt — 128 Bit sind
 * gegen gezieltes Faelschen weit ausreichend.
 */
export function nachrichtHash(msg) {
    const daten = new TextEncoder().encode(signaturBasis(msg));
    return bytesZuHex(nacl().hash(daten).slice(0, 16));
}

/** Aktueller Kettenstand dieses Geraets. */
export function ketteStand() {
    const k = ketteLaden();
    return { seq: k.seq, letzterHash: k.letzterHash };
}

/** Zu signierende Zeichenfolge bei der Anmeldung — eigener Namensraum. */
export function anmeldeBasis(pubkeyHex, ts) {
    return 'owlp-reg-v1' + feld(pubkeyHex) + feld(ts);
}

/**
 * Reiht eine Nachricht in die eigene Kette ein, signiert sie und schreibt
 * den Kettenstand fort.
 *
 * Der Stand wird erst nach dem Signieren gespeichert: Bricht etwas dazwischen
 * ab, bleibt lieber eine Nummer ungenutzt, als dass zwei Nachrichten dieselbe
 * Nummer tragen — eine doppelt vergebene Nummer sähe für Empfänger aus wie
 * ein Fälschungsversuch.
 */
export function signiereNachricht(msg) {
    const k = ketteLaden();
    msg.seq    = k.seq + 1;
    msg.prev   = k.letzterHash;   // bei der ersten Nachricht leer
    msg.pubkey = identitaet().pubkeyHex;
    msg.sig    = signiere(signaturBasis(msg));

    _kette = { seq: msg.seq, letzterHash: nachrichtHash(msg) };
    ketteSpeichern();
    return msg;
}

/**
 * Prueft eine empfangene Nachricht vollstaendig.
 * @returns {'gueltig'|'ungueltig'|'unsigniert'}
 *   gueltig    — Signatur stimmt und der Schluessel gehoert zur Absender-ID
 *   ungueltig  — Signatur oder Schluessel passen nicht: Nachricht verwerfen
 *   unsigniert — Nachricht ohne Signatur (aelterer Knoten)
 */
export function pruefeNachricht(msg) {
    if (!msg || !msg.sig || !msg.pubkey) return 'unsigniert';
    // Beide Pruefungen sind noetig: Die Signatur allein zeigt nur, dass
    // irgendjemand mit diesem Schluessel unterschrieben hat — erst der
    // Abgleich mit der Absender-ID belegt, dass es der angegebene war.
    if (!pubkeyPasstZuId(msg.pubkey, msg.from)) return 'ungueltig';
    return pruefe(signaturBasis(msg), msg.sig, msg.pubkey) ? 'gueltig' : 'ungueltig';
}

// ── Ketten anderer Knoten verfolgen ────────────────────────────────────────
//
// Fuer jeden Absender wird gemerkt, welche Nummern schon angekommen sind.
// Daraus ergibt sich, was fehlt — und danach laesst sich gezielt fragen.

const fremdeKetten = new Map();  // absenderId → { hoechste, hashVon: Map<seq,hash>, luecken: Set<seq> }

// Wie viele Fingerabdruecke je Absender aufgehoben werden. Fuer die
// Lueckenerkennung genuegt ein Fenster der juengsten Nachrichten — wer
// weiter zurueckliegende Luecken schliessen will, fragt ohnehin gezielt
// nach. Ohne diese Grenze wuchse der Speicher mit jeder je empfangenen
// Nachricht: bei tausend Absendern mit je tausend Nachrichten waeren das
// rund 30 MB, auf einem alten Handy das Ende.
const KETTE_FENSTER = 64;
// Wie viele Absender insgesamt verfolgt werden. In einem internationalen
// Netz kaeme sonst jeder je gehoerte Knoten dauerhaft dazu.
const KETTE_MAX_ABSENDER = 500;

function ketteVon(absenderId) {
    let k = fremdeKetten.get(absenderId);
    if (!k) {
        if (fremdeKetten.size >= KETTE_MAX_ABSENDER) {
            // Aeltesten Eintrag verwerfen (Map behaelt Einfuegereihenfolge)
            fremdeKetten.delete(fremdeKetten.keys().next().value);
        }
        k = { hoechste: 0, hashVon: new Map(), luecken: new Set() };
        fremdeKetten.set(absenderId, k);
    }
    return k;
}

/** Haelt Fingerabdruecke und Lueckenliste eines Absenders im Fenster. */
function ketteBeschneiden(k) {
    if (k.hashVon.size > KETTE_FENSTER) {
        const grenze = k.hoechste - KETTE_FENSTER;
        for (const seq of k.hashVon.keys()) {
            if (seq <= grenze) k.hashVon.delete(seq);
        }
    }
    // Luecken, die aus dem Fenster gefallen sind, lassen sich ohnehin nicht
    // mehr pruefen — sie weiter zu melden waere irrefuehrend.
    for (const seq of k.luecken) {
        if (seq <= k.hoechste - KETTE_FENSTER) k.luecken.delete(seq);
    }
}

/**
 * Traegt eine gepruefte Nachricht in die Kette ihres Absenders ein.
 *
 * @returns {{ position: 'erwartet'|'luecke'|'nachzuegler'|'doppelt'|'bruch',
 *             fehlen: number[] }}
 *   erwartet    — luecklos angeschlossen
 *   luecke      — es fehlen Nachrichten davor (in 'fehlen' aufgelistet)
 *   nachzuegler — schliesst eine bekannte Luecke
 *   doppelt     — schon bekannt
 *   bruch       — der Vorgaenger-Fingerabdruck passt nicht: jemand hat die
 *                 Kette umgehaengt oder eine Nummer doppelt vergeben
 */
export function ketteEintragen(msg) {
    const id  = msg.from;
    const seq = Number(msg.seq);
    if (!id || !Number.isInteger(seq) || seq < 1) return { position: 'erwartet', fehlen: [] };

    const k = ketteVon(id);

    if (k.hashVon.has(seq)) {
        // Gleiche Nummer, anderer Inhalt — der Absender hat seine Kette
        // gespalten. Das ist kein Uebertragungsfehler, sondern nur absichtlich
        // erreichbar; Empfaenger sollten so einem Knoten nicht mehr trauen.
        return { position: k.hashVon.get(seq) === nachrichtHash(msg) ? 'doppelt' : 'bruch', fehlen: [] };
    }

    // Der Vorgaenger ist bekannt: Dann muss sein Fingerabdruck passen.
    const vorher = k.hashVon.get(seq - 1);
    if (seq > 1 && vorher !== undefined && msg.prev !== vorher) {
        return { position: 'bruch', fehlen: [] };
    }

    k.hashVon.set(seq, nachrichtHash(msg));
    k.luecken.delete(seq);

    if (seq <= k.hoechste) {
        ketteBeschneiden(k);
        return { position: 'nachzuegler', fehlen: [...k.luecken].sort((a, b) => a - b) };
    }

    const fehlen = [];
    // Nur Luecken innerhalb des Fensters vermerken. Meldet sich ein Knoten
    // nach langer Abwesenheit mit Nummer 10.000, waeren sonst auf einen
    // Schlag zehntausend Luecken einzutragen.
    const ab = Math.max(k.hoechste + 1, seq - KETTE_FENSTER);
    for (let s = ab; s < seq; s++) {
        k.luecken.add(s);
        fehlen.push(s);
    }
    k.hoechste = seq;
    ketteBeschneiden(k);
    return { position: fehlen.length ? 'luecke' : 'erwartet', fehlen };
}

/** Welche Nachrichten fehlen aktuell — je Absender. */
export function fehlendeNachrichten() {
    const out = [];
    for (const [id, k] of fremdeKetten) {
        if (k.luecken.size) out.push({ von: id, fehlen: [...k.luecken].sort((a, b) => a - b) });
    }
    return out;
}

// ── Registrierungsnachweis ─────────────────────────────────────────────────

/**
 * Erzeugt den Nachweis, dass der Anmeldende den privaten Schluessel
 * tatsaechlich besitzt. Der Zeitstempel begrenzt die Gueltigkeit, damit ein
 * mitgeschnittener Nachweis nicht spaeter wiederverwendet werden kann.
 */
export function registrierungsNachweis() {
    const ident = identitaet();
    const ts    = Date.now();
    return {
        pubkey: ident.pubkeyHex,
        ts,
        sig: signiere(anmeldeBasis(ident.pubkeyHex, ts)),
    };
}

export const hilfen = { bytesZuHex, hexZuBytes, bytesZuB64, b64ZuBytes };
