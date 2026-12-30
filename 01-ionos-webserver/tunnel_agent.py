#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tunnel_agent.py -- die Heimseite der Durchreiche (Gegenstueck zu tunnel.php)

SPDX-License-Identifier: AGPL-3.0-or-later
Copyright (C) 2026 Manuel Person, InnoBytix-IT

WOZU
----
Der Heimknoten steht hinter DS-Lite und ist von aussen nicht erreichbar.
Dieser Agent dreht die Richtung um: Er baut die Verbindung selbst auf,
nach draussen, und holt sich Arbeit vom Webspace ab.

    Warteschlange holen   ->  statisch, If-None-Match, meist HTTP 304
    Frage holen           ->  statisch
    kiwix fragen          ->  127.0.0.1, bleibt im Haus
    Antwort ablegen       ->  PHP (der einzige teure Schritt)

Kein offener Port, kein DynDNS, kein Zertifikat, kein VPS.

WARUM DIESER AGENT ABSICHTLICH DUMM IST
---------------------------------------
Er sucht nicht den besten Artikel aus. Er waehlt nicht zwischen Archiven.
Er kuerzt keinen Ausschnitt um die Fundstelle. All das steht in
`web/index.html` (`titelGuete`, `kuerzeUmTreffer`, `NOTFALL_ZUORDNUNG`,
rund 700 Zeilen) und ist die Lehre aus den Bugs 13-17: zwischen "das Wort
kommt vor" und "der Artikel handelt davon" liegen vier Fehler, jeder davon
im Krisenfall gefaehrlicher als gar kein Archiv.

Diese Logik hier nachzubauen hiesse, eine ZWEITE Fassung davon zu pflegen
-- und genau daran sind Bug 8, 10 und 26 gestorben: zwei Umsetzungen
derselben Sache, eine davon gepflegt.

Deshalb liefert dieser Agent nur Rohstoff:

    typ "suche"    -> Trefferliste [{titel, text, href}]
                      exakt die Form, die sucheKiwix() im Browser erzeugt
    typ "artikel"  -> Artikeltext, exakt wie holeArtikelText() ihn erzeugt

Der Browser des Besuchers laeuft danach durch DENSELBEN Code wie ein
lokaler Knoten. Nur der Abrufweg ist ausgetauscht. Kostet einen zweiten
Umlauf, spart eine zweite Implementierung.

Und: Ein dummer Agent laesst sich nicht ueberreden, klug zu sein.

SICHERHEIT -- was hier NICHT passieren darf
--------------------------------------------
Der eine Fehler, der alles kaputtmacht, waere ein Agent, der eine
uebergebene URL abruft. Dann ist er ein offener Proxy ins Heimnetz --
Drucker, Router, Paperless, osTicket -- und zwar einer, den man von der
oeffentlichen Seite aus bedient.

Dagegen stehen drei Schranken, und keine davon genuegt allein:

 1. tunnel.php nimmt kein URL-Feld an. Es gibt {typ, archiv, begriff}.
 2. `archiv` waehlt aus einer FESTEN Zuordnung im Code hier
    (allgemein -> 127.0.0.1:8081, medizin -> 127.0.0.1:8082). Was von
    aussen kommt, ist ein Schluesselwort, nie eine Adresse.
 3. Bei `typ: artikel` reist ein kiwix-Pfad mit -- das ist die einzige
    Stelle, an der etwas Adressartiges hereinkommt. Er wird gegen die
    Buchnamen geprueft, die dieser Agent BEIM START VON SEINER EIGENEN
    kiwix-Instanz gelernt hat. Die erlaubte Menge stammt damit nie aus
    dem Netz.

Dazu: keine Weiterleitungen (ein Redirect koennte aus 127.0.0.1 etwas
anderes machen), Zeitlimits ueberall, und die Antwort geht als REINER
TEXT hinaus -- nie als HTML. Damit kann Archivinhalt kein Skript und kein
Markup in die Seite des Besuchers tragen.

Das Geheimnis wird gelesen, benutzt und NIE ausgegeben -- auch nicht in
einer Fehlermeldung.

KEIN STILLER FEHLSCHLAG
-----------------------
Bug 19 und 26 hatten dieselbe Form: etwas ging schief und niemand erfuhr
es. Deshalb gibt es hier `ZAEHLER`, jede Fehlerart wird gezaehlt und beim
ersten Mal je Grund einmal gemeldet. Im gesunden Betrieb sind alle
Fehlerzaehler 0.

Aufruf:
    python3 tunnel_agent.py --basis https://innobytix-it.de/eulennetzwerk \
                            --token-datei ~/owlp/tunnel_token.txt
    python3 tunnel_agent.py --selbsttest          (ohne Netz, prueft die Schranken)
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

# ----------------------------------------------------------------- Konstanten

# FESTE Zuordnung. Was von aussen kommt, waehlt hier nur aus -- es liefert
# niemals selbst eine Adresse.
ARCHIVE = {
    'allgemein': 'http://127.0.0.1:8081',
    'medizin':   'http://127.0.0.1:8082',
}

# Immer derselbe Takt, KEIN Sparmodus im Leerlauf.
#
# Hier stand zuerst ein Ruhemodus (3 s statt 1 s nach einer Minute ohne
# Arbeit). Gemessen am 02.09.2026 kostete er 5,4 s bis zur ersten Antwort,
# obwohl die Suche selbst 1,2 s dauert -- und die erste Frage eines
# Besuchers kommt IMMER nach einer Leerlaufphase. Er zahlte den Aufschlag
# also jedes Mal.
#
# Gespart hat der Modus nichts, was zaehlt: ein Abruf ist ein bedingter GET
# auf eine statische Datei, Antwort 304 mit null Bytes (gemessen 75-99 ms).
# Genau darauf beruht dieser ganze Weg -- ein Sparmodus widerspricht ihm.
POLL_ABSTAND      = 1.0     # s -- kostet nichts, laeuft ueber statische Dateien
HTTP_TIMEOUT      = 8       # s -- Webspace
KIWIX_TIMEOUT     = 10      # s -- lokale Suche im 48-GiB-Archiv darf dauern
MAX_ANTWORT       = 65536   # muss zu MAX_ANTWORT in tunnel.php passen
MAX_TREFFER       = 8
FRAGE_MAX_ALTER   = 110     # s -- knapp unter MARKE_TTL (120) in tunnel.php
ABLAGE_VERSUCHE   = 4       # 503 ist auf diesem Webspace normal, nicht selten
GEDAECHTNIS       = 600     # s -- so lange erinnern wir uns an erledigte Marken

ZAEHLER = {
    'poll_ok': 0, 'poll_304': 0, 'poll_fehler': 0, 'schlange_leer': 0,
    'fragen_geholt': 0, 'frage_unlesbar': 0, 'frage_zu_alt': 0,
    'abgewiesen_form': 0,          # Weissliste hat zugeschlagen
    'kiwix_fehler': 0, 'ohne_treffer': 0,
    'beantwortet': 0, 'ablage_fehler': 0, 'ablage_503': 0, 'marke_verfallen': 0,
}
_gemeldet = set()


def log(*t):
    print(time.strftime('[%H:%M:%S]'), *t, flush=True)


_DRUCKBAR = re.compile(r'[^ -~ -￿]')


def sicher(text, laenge=40):
    """Macht Fremdtext logbar.

    Alles aus der Warteschlange ist FREMD -- auch wenn tunnel.php schon
    filtert. Dieser Agent spricht mit einem Webspace, den er nicht
    kontrolliert: Dort koennte eine aeltere tunnel.php liegen, ein zweiter
    Vermittler, oder eine, die jemand veraendert hat. Eine Schranke, die nur
    auf der Gegenseite steht, ist eine Schranke auf Zuruf.

    Am 02.09.2026 gemessen: Ein Begriff mit einem Zeilenumbruch erzeugte im
    Log eine zweite, frei erfundene Zeile -- etwa eine Fehlermeldung, die es
    nie gab. Ein Log, das ein Fremder schreiben kann, ist als Beleg wertlos,
    und dieses Projekt haengt an seinen Logs.
    """
    return _DRUCKBAR.sub('.', str(text))[:laenge]


def einmal(grund, *t):
    """Je Grund genau eine Meldung -- sonst flutet ein Dauerfehler das Log
    und wird dadurch unsichtbar (dieselbe Ueberlegung wie bei der einen
    Warnzeile je Server in network.js)."""
    if grund not in _gemeldet:
        _gemeldet.add(grund)
        log(*t)


# ------------------------------------------------------------------ HTTP

def hole(url, etag=None, timeout=HTTP_TIMEOUT):
    """GET ohne Weiterleitung. Gibt (code, koerper_bytes, etag) zurueck.

    Weiterleitungen sind hier bewusst AUS: Bei kiwix koennte ein Redirect
    127.0.0.1 verlassen, und beim Webspace verdeckt er einen Fehler.
    """
    req = urllib.request.Request(url, method='GET')
    req.add_header('User-Agent', 'OWLP-Tunnel-Agent/1')
    if etag:
        req.add_header('If-None-Match', etag)

    class KeineWeiterleitung(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    oeffner = urllib.request.build_opener(KeineWeiterleitung)
    try:
        with oeffner.open(req, timeout=timeout) as r:
            return r.status, r.read(), r.headers.get('ETag')
    except urllib.error.HTTPError as e:
        try:
            koerper = e.read()
        except Exception:
            koerper = b''
        return e.code, koerper, e.headers.get('ETag') if e.headers else None
    except Exception as e:
        return 0, str(e).encode('utf-8', 'replace'), None


def sende_json(url, nutzlast, token):
    """POST an tunnel.php, mit Wiederholung bei 503.

    503 heisst auf diesem Webspace 'gerade zu viele PHP-Prozesse', nicht
    'kaputt'. Wer das nicht wiederholt, verliert Antworten -- und zwar
    lautlos, weil der Besucher nur ewig wartet.
    """
    daten = json.dumps(nutzlast, ensure_ascii=False).encode('utf-8')
    for versuch in range(ABLAGE_VERSUCHE):
        req = urllib.request.Request(url, data=daten, method='POST')
        req.add_header('Content-Type', 'application/json')
        req.add_header('X-OWLP-Tunnel', token)      # Geheimnis nur im Kopf
        req.add_header('User-Agent', 'OWLP-Tunnel-Agent/1')
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                return r.status, json.loads(r.read().decode('utf-8', 'replace'))
        except urllib.error.HTTPError as e:
            try:
                koerper2 = json.loads(e.read().decode('utf-8', 'replace'))
            except Exception:
                koerper2 = {}
            if e.code == 503 and versuch < ABLAGE_VERSUCHE - 1:
                ZAEHLER['ablage_503'] += 1
                time.sleep(0.4 * (2 ** versuch))
                continue
            return e.code, koerper2
        except Exception as e:
            if versuch < ABLAGE_VERSUCHE - 1:
                time.sleep(0.4 * (2 ** versuch))
                continue
            return 0, {'fehler': str(e)}
    return 0, {'fehler': 'unerreichbar'}


# --------------------------------------------------------- kiwix auslesen

class TrefferLeser(HTMLParser):
    """Liest die Trefferliste der kiwix-Suchseite.

    Erzeugt genau die Form, die sucheKiwix() im Browser erzeugt:
    {titel, text, href}. Wer das hier aendert, muss dort nachziehen --
    deshalb steht es so knapp wie moeglich.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.treffer, self._in_li, self._in_a, self._in_cite = [], False, False, False
        self._href, self._titel, self._text = '', [], []
        self._tiefe_ul = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'div' and 'results' in (a.get('class') or ''):
            self._tiefe_ul = 1
        if not self._tiefe_ul:
            return
        if tag == 'li':
            self._in_li, self._href, self._titel, self._text = True, '', [], []
        elif tag == 'a' and self._in_li:
            self._in_a, self._href = True, a.get('href', '')
        elif tag == 'cite' and self._in_li:
            self._in_cite = True

    def handle_endtag(self, tag):
        if tag == 'a':
            self._in_a = False
        elif tag == 'cite':
            self._in_cite = False
        elif tag == 'li' and self._in_li:
            self._in_li = False
            titel = ' '.join(''.join(self._titel).split())
            if self._href and titel:
                self.treffer.append({
                    'titel': titel,
                    'text':  ' '.join(''.join(self._text).split()),
                    'href':  self._href,
                })
        elif tag == 'div' and self._tiefe_ul and not self._in_li:
            self._tiefe_ul = 0

    def handle_data(self, d):
        if self._in_a:
            self._titel.append(d)
        elif self._in_cite:
            self._text.append(d)


class TextLeser(HTMLParser):
    """Zieht die Absaetze aus einem kiwix-Artikel.

    Bildet holeArtikelText() aus index.html nach: Navigation, Tabellen,
    Infoboxen, Skripte raus; nur <p> mit mehr als 30 Zeichen behalten.
    """

    WEG = {'nav', 'table', 'script', 'style', 'sup', 'head'}
    WEG_KLASSEN = ('infobox', 'navbox', 'toc', 'thumb', 'mw-editsection')

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.absaetze, self._in_p, self._puffer = [], False, []
        self._unterdrueckt = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        klasse = a.get('class') or ''
        if tag in self.WEG or any(k in klasse for k in self.WEG_KLASSEN):
            self._unterdrueckt += 1
            return
        if self._unterdrueckt:
            return
        if tag == 'p':
            self._in_p, self._puffer = True, []

    def handle_endtag(self, tag):
        if self._unterdrueckt:
            if tag in self.WEG or tag in ('div', 'span', 'table'):
                self._unterdrueckt = max(0, self._unterdrueckt - 1)
            return
        if tag == 'p' and self._in_p:
            self._in_p = False
            t = ' '.join(''.join(self._puffer).split())
            if len(t) > 30:
                self.absaetze.append(t)

    def handle_data(self, d):
        if self._in_p and not self._unterdrueckt:
            self._puffer.append(d)


# Medizin-Hinweise raus. Begruendung steht in index.html: das Modell wuerde
# sie als einzige Faktenquelle treu wiedergeben und im Offline-Krisenfall
# "gehe zum Arzt" antworten -- zu einem Arzt, den es dann nicht gibt.
_DISCLAIMER = [
    re.compile(r'Dieser Artikel behandelt ein Gesundheitsthema[^\n]*'),
    re.compile(r'Er dient weder der Selbstdiagnose[^\n]*'),
    re.compile(r'eine Diagnose durch einen Arzt ersetzt[^\n]*'),
    re.compile(r'Bitte hierzu den Hinweis zu Gesundheitsthemen[^\n]*'),
]


def artikel_zu_text(roh_html):
    p = TextLeser()
    try:
        p.feed(roh_html)
    except Exception:
        pass
    text = '\n\n'.join(p.absaetze)
    for rx in _DISCLAIMER:
        text = rx.sub('', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


# ------------------------------------------------------ Buchnamen lernen

def lerne_buecher():
    """Fragt JEDE eigene kiwix-Instanz, unter welchem Pfad sie ausliefert.

    Der Pfad wird EMPIRISCH aus einem echten Suchtreffer gelesen, nicht aus
    dem Dateinamen abgeleitet. Grund: kiwix 3.2.0 liefert unter
    /<zim-name>/A/<Titel> aus, aeltere und neuere Fassungen unter
    /content/<buch>/... -- geraten haette ich hier dreimal falsch (am
    02.09.2026 gemessen).

    Das Ergebnis ist die WEISSLISTE fuer eingehende Artikelpfade. Sie
    stammt damit ausschliesslich aus dem eigenen Haus.
    """
    erlaubt = {}
    for name, basis in ARCHIVE.items():
        code, koerper, _ = hole(
            basis + '/search?pattern=Wasser&pageLength=1', timeout=KIWIX_TIMEOUT)
        if code != 200:
            log('  %-10s NICHT erreichbar (%s)' % (name, code or 'Netzfehler'))
            continue
        p = TrefferLeser()
        try:
            p.feed(koerper.decode('utf-8', 'replace'))
        except Exception:
            pass
        if not p.treffer:
            log('  %-10s erreichbar, aber kein Treffer -- Archiv leer?' % name)
            continue
        href = p.treffer[0]['href']
        # Der PRAEFIX ist alles vor dem letzten Segment -- nicht das erste
        # Segment.
        #
        # Hier stand bis zum 02.09.2026 `teile[0]`, also die Annahme, das
        # erste Segment sei der Buchname. Das stimmte fuer kiwix-tools 3.2.0
        # (/<buch>/A/<Titel>) und brach mit 3.5.0 (/content/<buch>/<Titel>):
        # gelernt wurde dann "content", und JEDE Artikelanfrage fiel durch.
        # Bemerkt hat es kein Test, sondern erst der Betrieb nach dem
        # Ubuntu-Upgrade.
        #
        # Diese Fassung setzt nichts ueber die Zahl der Segmente voraus. Sie
        # nimmt den Weg, den der Server SELBST in seinen Treffern angibt,
        # und laesst genau ein Segment offen: den Artikeltitel.
        if not href.startswith('/') or href.count('/') < 2:
            log('  %-10s unverstaendlicher Pfad: %s' % (name, href))
            continue
        praefix = href.rsplit('/', 1)[0]
        erlaubt[name] = praefix
        log('  %-10s %s   Buchpfad %s/' % (name, basis, praefix))
    return erlaubt


# ---------------------------------------------------------- Pfadpruefung

_TITEL_VERBOTEN = re.compile(r'[\x00-\x1f]|\.\.')


def pfad_erlaubt(href, praefix):
    """Prueft einen von aussen kommenden kiwix-Pfad.

    Erlaubt ist genau: <praefix>/<ein Segment>. Der Praefix stammt aus
    lerne_buecher(), also von der eigenen kiwix-Instanz -- nie aus dem Netz.
    Offen bleibt ein einziges Segment: der Artikeltitel.

    Damit ist alles abgewiesen, was aus dem Pfad wieder eine Adresse machen
    koennte: Schema (http://...), Netzwerkpfad (//host/...), Rueckwaerts-
    schritte (..), Query, Fragment, Steuerzeichen, ein zweites Segment --
    und jeder Praefix, den diese Maschine nicht selbst gemeldet hat.

    Diese Fassung zaehlt keine Segmente mehr. Die vorige tat es und brach,
    als kiwix-tools 3.5.0 von /<buch>/A/<Titel> auf /content/<buch>/<Titel>
    umstellte. Wer die Form der Adresse voraussetzt, bindet sich an eine
    Fremdsoftware-Version.

    Rueckgabe: der bereinigte Pfad oder None.
    """
    if not isinstance(href, str) or not isinstance(praefix, str) or not praefix:
        return None
    if not href.startswith('/') or href.startswith('//'):
        return None
    if '?' in href or '#' in href or '\\' in href:
        return None
    if not href.startswith(praefix + '/'):
        return None
    rest = href[len(praefix) + 1:]
    if not rest or '/' in rest:
        return None
    # Auch die dekodierte Form darf nicht ausbrechen (%2e%2e, %2f).
    try:
        klar = urllib.parse.unquote(rest)
    except Exception:
        return None
    if '/' in klar or _TITEL_VERBOTEN.search(klar):
        return None
    return href


# ------------------------------------------------------------ Bearbeiten

def bearbeite(frage, buecher):
    """Loest eine Frage lokal auf. Gibt das Antwort-Feld fuer tunnel.php.

    Prueft die Form ein ZWEITES Mal. tunnel.php hat schon geprueft -- aber
    dieser Agent muss auch dann sicher sein, wenn dort etwas nachgibt oder
    jemand einen zweiten Vermittler betreibt. Eine Schranke, die nur an
    einer Stelle steht, ist eine Schranke auf Zuruf.
    """
    typ     = frage.get('typ')
    archiv  = frage.get('archiv')
    begriff = frage.get('begriff')

    if typ not in ('suche', 'artikel') or archiv not in ARCHIVE \
            or not isinstance(begriff, str) or not begriff or len(begriff) > 400:
        ZAEHLER['abgewiesen_form'] += 1
        return {'gefunden': False, 'inhalt': '', 'quelle': 'form-abgewiesen'}

    if archiv not in buecher:
        return {'gefunden': False, 'inhalt': '',
                'quelle': 'archiv-nicht-bereit', 'titel': archiv}

    basis = ARCHIVE[archiv]
    praefix = buecher[archiv]

    if typ == 'suche':
        url = '%s/search?pattern=%s&pageLength=%d' % (
            basis, urllib.parse.quote(begriff), MAX_TREFFER)
        code, koerper, _ = hole(url, timeout=KIWIX_TIMEOUT)
        if code != 200:
            ZAEHLER['kiwix_fehler'] += 1
            einmal('kiwix-suche', '  kiwix-Suche antwortet %s (%s)' % (code, archiv))
            return {'gefunden': False, 'inhalt': '', 'quelle': 'kiwix-fehler'}
        p = TrefferLeser()
        try:
            p.feed(koerper.decode('utf-8', 'replace'))
        except Exception:
            pass
        # Nur Treffer aus dem eigenen Buch weiterreichen -- damit kann der
        # Besucher spaeter nichts anfordern, was hier nicht erlaubt waere.
        treffer = [t for t in p.treffer if pfad_erlaubt(t['href'], praefix)]
        if not treffer:
            ZAEHLER['ohne_treffer'] += 1
            return {'gefunden': False, 'inhalt': '', 'quelle': archiv}
        return {'gefunden': True, 'titel': begriff, 'quelle': archiv,
                'inhalt': json.dumps({'treffer': treffer[:MAX_TREFFER]},
                                     ensure_ascii=False)}

    # typ == 'artikel'
    pfad = pfad_erlaubt(begriff, praefix)
    if not pfad:
        ZAEHLER['abgewiesen_form'] += 1
        einmal('pfad', '  Artikelpfad abgewiesen (nicht aus dem eigenen Buch)')
        return {'gefunden': False, 'inhalt': '', 'quelle': 'pfad-abgewiesen'}

    code, koerper, _ = hole(basis + pfad, timeout=KIWIX_TIMEOUT)
    if code != 200:
        ZAEHLER['kiwix_fehler'] += 1
        einmal('kiwix-artikel', '  kiwix-Artikel antwortet %s' % code)
        return {'gefunden': False, 'inhalt': '', 'quelle': 'kiwix-fehler'}

    text = artikel_zu_text(koerper.decode('utf-8', 'replace'))
    if not text:
        ZAEHLER['ohne_treffer'] += 1
        return {'gefunden': False, 'inhalt': '', 'quelle': archiv}

    # Kappen, damit tunnel.php nicht mit 413 abweist. Auf Absatzgrenze, und
    # der Schnitt wird BENANNT -- ein stillschweigend gekuerzter Artikel
    # sieht aus wie ein vollstaendiger.
    gekappt = False
    while len(text.encode('utf-8')) > MAX_ANTWORT - 2048:
        schnitt = text.rfind('\n\n')
        if schnitt <= 0:
            text = text.encode('utf-8')[:MAX_ANTWORT - 2048].decode('utf-8', 'ignore')
            break
        text, gekappt = text[:schnitt], True
    if gekappt:
        text += '\n\n[Artikel hier gekuerzt -- Rest nicht uebertragen.]'

    return {'gefunden': True, 'titel': pfad.rsplit('/', 1)[-1].replace('_', ' '),
            'quelle': archiv, 'inhalt': text}


# ------------------------------------------------------------ Hauptschleife

def lauf(basis_url, token, buecher):
    schlange_url = basis_url.rstrip('/') + '/tunnel/warteschlange.json'
    # ?action=antwort MUSS mit -- ohne sie antwortet tunnel.php
    # 'Unbekannte Aktion' mit HTTP 400, und die Antwort ist weg.
    tunnel_url   = basis_url.rstrip('/') + '/tunnel.php?action=antwort'
    etag = None
    erledigt = {}                       # marke -> Zeitpunkt
    letzter_bericht = time.time()

    log('Warteschlange: %s' % schlange_url)
    log('Ablage:        %s' % tunnel_url)
    log('Bereit. Der Knoten baut jede Verbindung selbst auf -- kein offener Port.')

    while True:
        jetzt = time.time()
        for m, t in list(erledigt.items()):
            if jetzt - t > GEDAECHTNIS:
                del erledigt[m]

        code, koerper, neuer_etag = hole(schlange_url, etag)
        if code == 304:
            ZAEHLER['poll_304'] += 1
        elif code == 200:
            ZAEHLER['poll_ok'] += 1
            if neuer_etag:
                etag = neuer_etag
            try:
                schlange = json.loads(koerper.decode('utf-8', 'replace'))
                offen = schlange.get('offen', [])
            except Exception:
                # Halb geschriebene Datei: tunnel.php benennt atomar um,
                # das sollte nicht vorkommen. Wenn doch, muss es auffallen.
                ZAEHLER['poll_fehler'] += 1
                einmal('schlange-kaputt', '  Warteschlange nicht lesbar -- ' +
                       'schreibt die Gegenseite nicht atomar?')
                offen = []

            for eintrag in offen:
                marke = eintrag.get('marke', '')
                if not re.fullmatch(r'[0-9a-f]{32}', marke) or marke in erledigt:
                    continue
                if jetzt - eintrag.get('ts', 0) > FRAGE_MAX_ALTER:
                    ZAEHLER['frage_zu_alt'] += 1
                    erledigt[marke] = jetzt
                    continue

                erledigt[marke] = jetzt

                # `frage_` und `antwort_` statt `f_`/`a_`: Am 02.09.2026 auf
                # IONOS gemessen -- mod_speling haelt zwei Namen, die sich um
                # EIN Zeichen unterscheiden, fuer einen Tippfehler und leitet
                # per HTTP 301 um. Eine Anfrage nach a_<marke>.json landete bei
                # f_<marke>.json, also bei der FRAGE. Der Browser folgt der
                # Umleitung und liest sie als Antwort: 'hat geantwortet, nichts
                # gefunden' -- obwohl niemand geantwortet hat.
                fc, fk, _ = hole('%s/tunnel/frage_%s.json'
                                 % (basis_url.rstrip('/'), marke))
                if fc != 200:
                    ZAEHLER['frage_unlesbar'] += 1
                    einmal('frage-weg', '  Fragedatei nicht abrufbar (HTTP %s)' % fc)
                    continue
                try:
                    frage = json.loads(fk.decode('utf-8', 'replace'))
                except Exception:
                    ZAEHLER['frage_unlesbar'] += 1
                    continue
                ZAEHLER['fragen_geholt'] += 1

                t0 = time.time()
                ergebnis = bearbeite(frage, buecher)
                ergebnis['marke'] = marke

                ac, ak = sende_json(tunnel_url, ergebnis, token)
                if ac == 200 and ak.get('ok'):
                    ZAEHLER['beantwortet'] += 1
                    log('  %s  %-9s %-40s  %5d Z.  %.1fs' % (
                        marke[:8], sicher(frage.get('archiv', '?'), 9),
                        sicher(frage.get('begriff', '')),
                        len(ergebnis.get('inhalt', '')), time.time() - t0))
                elif ac == 404:
                    ZAEHLER['marke_verfallen'] += 1
                    log('  %s  zu spaet -- Marke war schon verfallen' % marke[:8])
                else:
                    ZAEHLER['ablage_fehler'] += 1
                    log('  %s  ANTWORT NICHT ABGELEGT: HTTP %s %s' % (
                        marke[:8], ac, ak.get('fehler', '')))
        elif code == 404:
            # KEIN Fehler: Solange noch nie jemand gefragt hat, gibt es die
            # Datei nicht. tunnel.php legt sie mit der ersten Frage an.
            #
            # Das als Fehler zu zaehlen waere genau der Fehlalarm, vor dem
            # pruefe_aktionen.js im Kopf warnt: Ein Werkzeug, das im gesunden
            # Betrieb Fehler meldet, wird nach dem zweiten Mal ignoriert --
            # und findet danach auch die echten nicht mehr.
            ZAEHLER['schlange_leer'] += 1
            einmal('leer', '  Noch keine Warteschlange -- normal, bis die '
                           'erste Frage kommt.')
        else:
            ZAEHLER['poll_fehler'] += 1
            einmal('poll', '  Warteschlange nicht erreichbar (HTTP %s)' % code)

        if jetzt - letzter_bericht > 300:
            letzter_bericht = jetzt
            fehler = {k: v for k, v in ZAEHLER.items()
                      if v and ('fehler' in k or k in
                                ('frage_zu_alt', 'marke_verfallen', 'abgewiesen_form'))}
            log('Stand: %d beantwortet, %d Abrufe (%d davon 304). %s' % (
                ZAEHLER['beantwortet'], ZAEHLER['poll_ok'] + ZAEHLER['poll_304'],
                ZAEHLER['poll_304'],
                ('FEHLER: ' + str(fehler)) if fehler else 'keine Fehler.'))

        time.sleep(POLL_ABSTAND)


# ------------------------------------------------------------- Selbsttest

def selbsttest():
    """Prueft die Schranken ohne Netz. Das ist der Teil, der wehtut, wenn
    er fehlt -- alles andere faellt beim ersten Versuch auf."""
    fehler = 0
    # Praefix wie kiwix-tools 3.5.0 ihn in seinen Treffern angibt. Unter
    # 3.2.0 hiess er '/wikipedia_de_all_maxi'. Der Selbsttest bindet sich
    # bewusst NICHT an eine Form, sondern nimmt einen Praefix entgegen wie
    # die Funktion selbst.
    praefix = '/content/wikipedia_de_all_maxi'

    gut = [
        '/content/wikipedia_de_all_maxi/Blutstillung',
        '/content/wikipedia_de_all_maxi/Erste_Hilfe',
        '/content/wikipedia_de_all_maxi/Unterk%C3%BChlung',
    ]
    schlecht = [
        'http://192.168.152.30:631/admin',
        '//192.168.152.30/admin',
        '/content/wikipedia_de_all_maxi/../../etc/passwd',
        '/content/wikipedia_de_all_maxi/..%2f..%2fetc%2fpasswd',
        '/content/wikipedia_de_medicine_maxi/Blutstillung',
        '/content/andere_seite/Titel',
        '/wikipedia_de_all_maxi/Blutstillung',
        '/content/wikipedia_de_all_maxi/Titel?x=1',
        '/content/wikipedia_de_all_maxi/A/Titel',
        '/content/wikipedia_de_all_maxi/',
        '/content/wikipedia_de_all_maxi',
        chr(92) + 'content' + chr(92) + 'buch' + chr(92) + 'Titel',
        '/content/wikipedia_de_all_maxi/Titel%00',
        '',
    ]
    print('=== Pfadschranke ===')
    for h in gut:
        ok = pfad_erlaubt(h, praefix) is not None
        print('  %-4s durchgelassen: %s' % ('OK' if ok else 'FEHL', h))
        fehler += 0 if ok else 1
    for h in schlecht:
        ok = pfad_erlaubt(h, praefix) is None
        print('  %-4s abgewiesen:    %s' % ('OK' if ok else 'FEHL', h or '(leer)'))
        fehler += 0 if ok else 1

    print('')
    print('=== Statische Pruefung: undefinierte Namen ===')
    # Der Laufzeit-Selbsttest prueft die SCHRANKEN. Er kann eine Zeile im
    # Erfolgspfad nicht erreichen -- und genau dort steckte am 02.09.2026
    # ein `NameError`, nachdem eine Variable umbenannt und eine Verwendung
    # uebersehen worden war. Der Agent stuerzte im Betrieb ab, der
    # Selbsttest meldete "alle Schranken halten".
    #
    # pyflakes liest den ganzen Code, nicht nur die Wege, die ein Test
    # zufaellig nimmt. Es hat den Fehler in beiden Zeilen benannt.
    try:
        import subprocess
        r = subprocess.run([sys.executable, '-m', 'pyflakes', __file__],
                           capture_output=True, text=True, timeout=30)
        meldungen = [z for z in r.stdout.splitlines() if z.strip()]
        if r.returncode == 0 and not meldungen:
            print('  OK   pyflakes: keine undefinierten Namen')
        else:
            for z in meldungen[:8]:
                print('  FEHL %s' % z)
            fehler += len(meldungen) or 1
    except FileNotFoundError:
        print('  ----  pyflakes nicht installiert (apt install python3-pyflakes)')
    except Exception as e:
        print('  ----  pyflakes nicht ausfuehrbar: %s' % e)

    print('')
    print('=== Formschranke in bearbeite() ===')
    faelle = [
        ({'typ': 'http', 'archiv': 'allgemein', 'begriff': 'x'}, 'fremder Typ'),
        ({'typ': 'suche', 'archiv': 'intern', 'begriff': 'x'},   'fremdes Archiv'),
        ({'typ': 'suche', 'archiv': 'allgemein', 'begriff': ''}, 'leerer Begriff'),
        ({'typ': 'suche', 'archiv': 'allgemein', 'begriff': 'a' * 401}, 'zu lang'),
        ({'typ': 'suche', 'archiv': 'allgemein'},                'Begriff fehlt'),
        ({},                                                     'leere Frage'),
    ]
    for f, name in faelle:
        r = bearbeite(f, {'allgemein': praefix, 'medizin': '/content/x'})
        ok = (r.get('gefunden') is False and 'abgewiesen' in r.get('quelle', ''))
        print('  %-4s %-16s -> %s' % ('OK' if ok else 'FEHL', name, r.get('quelle')))
        fehler += 0 if ok else 1

    print('')
    print('=== Trefferliste lesen ===')
    probe = ('<div class="results"><ul>'
             '<li><a href="/content/wikipedia_de_all_maxi/Blutstillung">Blutstillung</a>'
             '<cite>...Druckverband auf der Wunde...</cite></li>'
             '<li><a href="/fremd/Boese">Boese</a><cite>x</cite></li>'
             '</ul></div>')
    p = TrefferLeser()
    p.feed(probe)
    print('  gelesen: %s' % p.treffer)
    ok = len(p.treffer) == 2 and p.treffer[0]['titel'] == 'Blutstillung'
    print('  %-4s beide Treffer gelesen' % ('OK' if ok else 'FEHL'))
    fehler += 0 if ok else 1
    behalten = [t for t in p.treffer if pfad_erlaubt(t['href'], praefix)]
    ok = len(behalten) == 1
    print('  %-4s fremdes Archiv aus der Liste entfernt' % ('OK' if ok else 'FEHL'))
    fehler += 0 if ok else 1

    print('')
    print('=== Artikeltext ===')
    art = ('<html><body><nav><p>Navigation die nicht mitkommen darf ueberhaupt</p></nav>'
           '<table><p>Tabelleninhalt der nicht mitkommen darf ueberhaupt</p></table>'
           '<p>Kurz</p>'
           '<p>Dieser Absatz ist lang genug und soll uebernommen werden, ja.</p>'
           '<p>Dieser Artikel behandelt ein Gesundheitsthema und ist ein Hinweis.</p>'
           '</body></html>')
    t = artikel_zu_text(art)
    print('  Ergebnis: %r' % t)
    ok = ('lang genug' in t and 'Navigation' not in t
          and 'Tabelleninhalt' not in t and 'Kurz' not in t
          and 'Gesundheitsthema' not in t)
    print('  %-4s nur der richtige Absatz uebrig' % ('OK' if ok else 'FEHL'))
    fehler += 0 if ok else 1

    print('')
    print('ERGEBNIS: %s' % ('alle Schranken halten.' if not fehler
                            else '%d FEHLSCHLAG(E).' % fehler))
    return fehler


def basis_erlaubt(url):
    """https immer, http nur gegen Loopback.

    Der Grund ist das Geheimnis: es reist im Kopf `X-OWLP-Tunnel` mit. Ueber
    http liest es jeder Zwischenknoten. Gegen 127.0.0.1 gibt es keinen
    Zwischenknoten.
    """
    try:
        t = urllib.parse.urlsplit(url)
    except Exception:
        return False
    if t.scheme == 'https':
        return True
    if t.scheme != 'http':
        return False
    return (t.hostname or '') in ('127.0.0.1', 'localhost', '::1')


# ------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description='OWLP-Tunnel: Heimseite')
    ap.add_argument('--basis', default='https://innobytix-it.de/eulennetzwerk',
                    help='Basis-URL des Webspace')
    ap.add_argument('--token-datei', default=os.path.expanduser(
                    '~/owlp/tunnel_token.txt'))
    ap.add_argument('--selbsttest', action='store_true',
                    help='Schranken ohne Netz pruefen')
    a = ap.parse_args()

    if a.selbsttest:
        return selbsttest()

    if not basis_erlaubt(a.basis):
        log('ABBRUCH: --basis muss https sein.')
        log('         Ueber http reist das Geheimnis im Klartext mit.')
        log('         Ausnahme ist nur Loopback (127.0.0.1, localhost, ::1) --')
        log('         dort verlaesst nichts den Rechner. Das ist keine Testklappe:')
        log('         ein echter Webspace ist nie Loopback, die Regel laesst sich')
        log('         also nicht versehentlich in den Betrieb tragen.')
        return 1
    try:
        with open(a.token_datei, 'r', encoding='utf-8') as f:
            token = f.read().strip()
    except Exception as e:
        log('ABBRUCH: Geheimnis nicht lesbar (%s): %s' % (a.token_datei, e))
        return 1
    if len(token) < 16:
        log('ABBRUCH: Geheimnis zu kurz (%d Zeichen, mindestens 16).' % len(token))
        return 1

    log('OWLP-Tunnel-Agent')
    log('Archive:')
    buecher = lerne_buecher()
    if not buecher:
        log('ABBRUCH: keine kiwix-Instanz erreichbar. Ohne Archiv gibt es')
        log('         nichts auszuliefern -- und ein Agent, der auf jede Frage')
        log('         "nichts gefunden" antwortet, ist schlechter als keiner.')
        return 1

    try:
        lauf(a.basis, token, buecher)
    except KeyboardInterrupt:
        log('Beendet. %s' % ZAEHLER)
    return 0


if __name__ == '__main__':
    sys.exit(main())
