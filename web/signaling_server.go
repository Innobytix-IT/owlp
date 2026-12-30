// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
//
// Eulennetzwerk Signaling-Server — Go-Variante
// Keine Abhängigkeiten, nur Go-Stdlib. Kompiliert zu einer einzigen Binary.
//
// Starten:
//   go run signaling_server.go [port] [verzeichnis]
//   ./owlp_server 8080 .
//   OWLP_Server.exe 8080 .

package main

import (
	"archive/zip"
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha512"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// ---------------------------------------------------------------- Konstanten

const (
	peerTimeout       = 60 * time.Second
	cleanupEvery      = 15 * time.Second
	discoveryPort     = 42424
	discoveryInterval = 15 * time.Second
	discoveryTimeout  = 60 * time.Second

	// Postfach: Nachrichten an gerade nicht erreichbare Empfaenger werden
	// verwahrt statt verworfen. Bis hierher verlor jeder, der laenger als
	// eine Minute weg war, alles, was in der Zeit ankam — ohne dass der
	// Absender davon erfuhr.
	//
	// Unbedenklich ist das nur, weil Nachrichten signiert sind: Der
	// Verwahrer kann sie nicht veraendern und keine erfinden. Zurueckhalten
	// koennte er sie — und genau das faellt durch die Kettennummern auf.
	postfachTTL    = 24 * time.Hour
	postfachJePeer = 100
	postfachGesamt = 5000

	// Federation und ueberregionales Routing. Nachgezogen am 01.09.2026
	// (CLAUDE.md Nr. 26): channel_route gab es nur in signaling.php, die
	// Knotenfassung rief sie hier ins Leere. Werte 1:1 von dort --
	// Abweichungen waeren genau die Drift, die behoben werden soll.
	federationFile    = "federation_data.json"
	registryFile      = "registry.json"
	federationTimeout = 300 * time.Second
	fedHTTPTimeout    = 3 * time.Second
	gatewayAnzahl     = 3
)

// ---------------------------------------------------------------- Peer-State

type peer struct {
	id           string
	capabilities []string
	nickname     string
	pubkey       string
	session      string // Sitzungsgeheimnis aus register (siehe sitzungOk)
	joined       float64
	heartbeat    time.Time
	offers       []map[string]any
	answers      []map[string]any
	ice          []map[string]any
	relayPubkeys []map[string]any
	relayCiphers []map[string]any
	relayMsgs    []map[string]any
}

func newPeer(id string, caps []string) *peer {
	now := time.Now()
	if caps == nil {
		caps = []string{}
	}
	return &peer{
		id: id, capabilities: caps,
		joined:    float64(now.UnixMilli()) / 1000,
		heartbeat: now,
	}
}

var (
	mu        sync.Mutex
	fedMu     sync.Mutex // nur fuer federation_data.json
	peers     = map[string]*peer{}
	lastClean time.Time
	// empfaengerID -> wartende Nachrichten. Bleibt bestehen, auch wenn der
	// Empfaenger laengst aus peers verschwunden ist — genau dafuer ist es da.
	postfach = map[string][]map[string]any{}

	// Schmalband-Bruecke (Nachtrag E):
	// brueckeRaus: Nachrichten die Browser-Nutzer auf dem Meshtastic-Kanal
	// schrieben und die ins LoRa-Netz weitergeschickt werden sollen.
	// Die Bruecke (meshtastic_bridge.py) pollt GET /bruecke_raus und leert ihn.
	brueckeRaus []map[string]any

	nearbyMu     sync.Mutex
	nearbySticks = map[string]time.Time{}
)

// Peer-IDs sind der Fingerabdruck eines Ed25519-Schluessels: die vorderen
// 16 Byte des SHA-512 ueber den oeffentlichen Schluessel, hexadezimal.
// Frueher waren es 8 zufaellige Byte, die sich der Client aussuchen durfte —
// damit konnte jeder eine fremde ID beanspruchen, sobald deren Inhaber
// offline war.
const idBytes = 16

var peerIDRx = regexp.MustCompile(`^[0-9a-f]{32}$`)

// Verkuerzte Kennung, wie sie ein Funknutzer als "[OWLP:6c73191e]" abtippt.
// Bewusst weiter als peerIDRx: Es ist ein PRAEFIX, keine vollstaendige ID.
// Vier Zeichen genuegen in einem kleinen Netz, acht sind die uebliche Laenge
// (dasselbe, was das Widget als eigene Kennung anzeigt).
var hexKennung = regexp.MustCompile(`^[0-9a-f]{4,32}$`)

// Zweites, weiteres Muster: Ist diese ID *unschaedlich*? Das ist eine andere
// Frage als "ist sie echt" — die beantwortet die Signatur.
//
// Erlaubt sind alle real vorkommenden Formen: der 32-stellige Fingerabdruck
// der Browser-Knoten, `node-<hex>` von owlp2d.py und die virtuellen IDs der
// Bruecken (`node-mt-…`, `node-sb-…`, `node-ab-…`, `node-gw-…`). peerIDRx
// waere hier zu eng und wuerde die Bruecken aussperren.
//
// Bis 08/2026 nahm "heartbeat" jede Zeichenkette als Peer-ID an und legte sie
// als Schluessel ab. Ueber ?action=peers ging sie an alle Clients und landete
// dort unmaskiert in einem HTML-Datenattribut — ein einzelner
// unauthentifizierter POST genuegte fuer Skriptausfuehrung im Browser jedes
// Besuchers.
var peerIDZulaessigRx = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

func istGueltigePeerID(id string) bool {
	return peerIDZulaessigRx.MatchString(id)
}

// sitzungOk beantwortet: Darf dieser Aufrufer im Namen von peerID handeln?
//
// "poll" holt die Warteschlange eines Knotens ab **und leert sie**. Ohne
// Nachweis konnte damit jeder, der eine Peer-ID kennt — und die gibt
// ?action=peers an jeden heraus —, fremde Post abgreifen und die Zustellung
// zuverlaessig verhindern, ohne dass es auffaellt. Dasselbe galt fuer
// "heartbeat", das Anzeigename und Faehigkeiten eines lebenden Knotens
// ueberschreibt.
//
// Der Nachweis ist ein Sitzungsgeheimnis, das "register" ausgibt.
//
// Uebergang: Knoten ohne hinterlegtes Geheimnis (aeltere Clients, oder per
// heartbeat neu angelegt) verhalten sich wie bisher.
func sitzungOk(peerID string, body map[string]any) bool {
	p, ok := peers[peerID]
	if !ok {
		return true // neu → wird angelegt
	}
	if p.session == "" {
		return true // Altbestand
	}
	mit, _ := body["session"].(string)
	return subtle.ConstantTimeCompare([]byte(p.session), []byte(mit)) == 1
}

// ── Zugang zur Schmalband-Bruecke ───────────────────────────────────────────
//
// Zwei Aktionen gehoeren allein der Bruecke (meshtastic_bridge.py), nicht den
// Browsern:
//
//	bruecke               speist Nachrichten ins Netz ein — und zwar mit
//	                      gesetztem Schmalband-Kennzeichen, der Empfaenger
//	                      setzt daraufhin die Signaturpruefung aus
//	bruecke_raus_abholen  leert die Browser→LoRa-Warteschlange
//
// (bruecke_raus_ablegen ist ausgenommen: Das rufen die Browser selbst auf,
// wenn sie Richtung Funk senden.)
//
// Regel: Loopback ist immer erlaubt — so laeuft der Genesis-Stick, dort sitzt
// die Bruecke auf demselben Geraet. Fuer eine entfernte Bruecke (z.B. gegen
// Ionos) legt man `bruecke_token.txt` neben den Server; dann ist genau dieses
// Geheimnis noetig, als Kopfzeile X-OWLP-Bruecke oder Feld "token".
//
// Ohne diese Schranke konnte jeder die Signaturpruefung aller Empfaenger
// aushebeln, indem er einfach an /bruecke postete.
func brueckeToken() string {
	b, err := os.ReadFile("bruecke_token.txt")
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

func istLoopback(remoteAddr string) bool {
	host, _, err := net.SplitHostPort(remoteAddr)
	if err != nil {
		host = remoteAddr
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

func brueckeErlaubt(r *http.Request, body map[string]any) bool {
	if istLoopback(r.RemoteAddr) {
		return true
	}
	token := brueckeToken()
	if token == "" {
		return false // kein Geheimnis hinterlegt → nur lokal
	}
	if subtle.ConstantTimeCompare([]byte(r.Header.Get("X-OWLP-Bruecke")), []byte(token)) == 1 {
		return true
	}
	if v, ok := body["token"].(string); ok &&
		subtle.ConstantTimeCompare([]byte(v), []byte(token)) == 1 {
		return true
	}
	return false
}

// fed_register schrieb bis zum 01.09.2026 in signaling.php OHNE jede
// Pruefung in die Partnerliste -- wer sich eintrug, bekam ueber
// channel_route jede Nachricht aus national/global im Klartext.
// Beim Nachziehen wurde die Schranke gleich mitgebaut.
func federationAbgelehnt(w http.ResponseWriter) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(403)
	json.NewEncoder(w).Encode(map[string]any{"ok": false,
		"fehler": "Federation-Endpunkt: nur lokal oder mit Token"})
}

func brueckeAbgelehnt(w http.ResponseWriter) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusForbidden)
	json.NewEncoder(w).Encode(map[string]any{
		"ok": false, "fehler": "Bruecken-Endpunkt: nur lokal oder mit Token",
	})
}

func tokenHex() string {
	b := make([]byte, idBytes)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// idAusPubkey leitet die Peer-ID aus dem oeffentlichen Schluessel ab.
// Leerer Rueckgabewert heisst: kein brauchbarer Schluessel.
// Schluessel und Signaturen sind hexadezimal, nicht Base64 — OWLP soll sich
// von einem Papierausdruck neu bauen lassen (Spec §13.5), und Hex kennt nur
// 0-9 und a-f.
func idAusPubkey(pubkeyHex string) string {
	roh, err := hex.DecodeString(pubkeyHex)
	if err != nil || len(roh) != ed25519.PublicKeySize {
		return ""
	}
	sum := sha512.Sum512(roh)
	return hex.EncodeToString(sum[:idBytes])
}

// feld kodiert ein Feld der Signaturbasis: Byte-Laenge, Doppelpunkt, Inhalt.
// Muss zeichengenau zu identity.js passen.
func feld(wert string) string {
	return strconv.Itoa(len(wert)) + ":" + wert
}

// pruefeAnmeldung belegt, dass der Anmeldende den privaten Schluessel besitzt.
// Der Zeitstempel begrenzt die Gueltigkeit, damit ein mitgeschnittener
// Nachweis nicht spaeter wiederverwendet werden kann.
func pruefeAnmeldung(pubkeyHex string, ts int64, sigHex string) bool {
	pub, err := hex.DecodeString(pubkeyHex)
	if err != nil || len(pub) != ed25519.PublicKeySize {
		return false
	}
	sig, err := hex.DecodeString(sigHex)
	if err != nil || len(sig) != ed25519.SignatureSize {
		return false
	}
	abstand := time.Now().UnixMilli() - ts
	if abstand < 0 {
		abstand = -abstand
	}
	if abstand > 120_000 { // aelter als zwei Minuten
		return false
	}
	basis := "owlp-reg-v1" + feld(pubkeyHex) + feld(strconv.FormatInt(ts, 10))
	return ed25519.Verify(ed25519.PublicKey(pub), []byte(basis), sig)
}

func cleanup() {
	if time.Since(lastClean) < cleanupEvery {
		return
	}
	lastClean = time.Now()
	cutoff := time.Now().Add(-peerTimeout)
	for id, p := range peers {
		if p.heartbeat.Before(cutoff) {
			delete(peers, id)
		}
	}
	// Das Postfach ueberlebt das Verschwinden seines Empfaengers — es hat
	// seine eigene, viel laengere Frist.
	postfachAufraeumen()
}

func eintragTs(e map[string]any) float64 {
	if v, ok := e["ts"].(float64); ok {
		return v
	}
	return 0
}

func postfachAufraeumen() {
	grenze := float64(time.Now().Add(-postfachTTL).UnixMilli()) / 1000
	for id, fach := range postfach {
		rest := fach[:0]
		for _, e := range fach {
			if eintragTs(e) >= grenze {
				rest = append(rest, e)
			}
		}
		if len(rest) == 0 {
			delete(postfach, id)
		} else {
			postfach[id] = rest
		}
	}
}

// postfachAblegen verwahrt eine Nachricht. false heisst: kein Platz mehr.
func postfachAblegen(empfaenger string, eintrag map[string]any) bool {
	fach := postfach[empfaenger]

	// Schon vorhanden? Dieselbe Nachricht kommt ueber mehrere Wege an.
	if mid, _ := eintrag["msg_id"].(string); mid != "" {
		for _, e := range fach {
			if v, _ := e["msg_id"].(string); v == mid {
				return true
			}
		}
	}

	gesamt := 0
	for _, f := range postfach {
		gesamt += len(f)
	}
	if gesamt >= postfachGesamt {
		// Voll: die aelteste Nachricht im groessten Fach weicht. So trifft es
		// den Vielschreiber und nicht den, der eine einzelne wichtige
		// Nachricht erwartet.
		groesstes, maxLen := "", 0
		for id, f := range postfach {
			if len(f) > maxLen {
				groesstes, maxLen = id, len(f)
			}
		}
		if groesstes == "" || maxLen == 0 {
			return false
		}
		postfach[groesstes] = postfach[groesstes][1:]
	}

	fach = append(fach, eintrag)
	if len(fach) > postfachJePeer {
		fach = fach[len(fach)-postfachJePeer:]
	}
	postfach[empfaenger] = fach
	return true
}

// postfachAbholen gibt wartende Nachrichten heraus und leert das Fach.
func postfachAbholen(empfaenger string) []map[string]any {
	fach, da := postfach[empfaenger]
	if !da {
		return nil
	}
	delete(postfach, empfaenger)
	grenze := float64(time.Now().Add(-postfachTTL).UnixMilli()) / 1000
	out := []map[string]any{}
	for _, e := range fach {
		if eintragTs(e) >= grenze {
			out = append(out, e)
		}
	}
	return out
}

func tailMap(s []map[string]any, n int) []map[string]any {
	if len(s) <= n {
		return s
	}
	return s[len(s)-n:]
}

// ---------------------------------------------------------------- Signaling-Logik

// ---------------------------------------------------------- Federation
// Nachgezogen aus signaling.php am 01.09.2026 (CLAUDE.md Nr. 26 und 27).
// Die Schranke fuer fed_register/fed_peers sitzt im HTTP-Handler und wurde
// hier gleich mitgebaut -- in PHP fehlte sie und wurde am selben Tag ergaenzt.

func fedPartnerLaden() map[string]map[string]any {
	leer := map[string]map[string]any{}
	b, err := os.ReadFile(federationFile)
	if err != nil {
		return leer
	}
	var daten map[string]map[string]any
	if json.Unmarshal(b, &daten) != nil {
		return leer
	}
	grenze := float64(time.Now().Add(-federationTimeout).Unix())
	aktiv := map[string]map[string]any{}
	for u, p := range daten {
		if ls, ok := p["last_seen"].(float64); ok && ls >= grenze {
			aktiv[u] = p
		}
	}
	return aktiv
}

func fedPartnerSpeichern(u, name string) {
	fedMu.Lock()
	defer fedMu.Unlock()
	daten := map[string]map[string]any{}
	if b, err := os.ReadFile(federationFile); err == nil {
		json.Unmarshal(b, &daten)
	}
	if daten == nil {
		daten = map[string]map[string]any{}
	}
	daten[u] = map[string]any{"url": u, "name": name,
		"last_seen": float64(time.Now().Unix())}
	grenze := float64(time.Now().Add(-2 * federationTimeout).Unix())
	for k, p := range daten {
		if ls, ok := p["last_seen"].(float64); !ok || ls < grenze {
			delete(daten, k)
		}
	}
	if b, err := json.Marshal(daten); err == nil {
		os.WriteFile(federationFile, b, 0o644)
	}
}

// Die Kanalgrenze sitzt hier: Nur national/global bekommen einen Sprung nach
// draussen. Jeder andere Kanal erhaelt eine leere Liste.
func channelGatewaysSuchen(channel string) []string {
	if channel != "national" && channel != "global" {
		return nil
	}
	b, err := os.ReadFile(registryFile)
	if err != nil {
		return nil
	}
	var daten struct {
		Nodes []struct {
			Active    bool    `json:"active"`
			Uplinks   []any   `json:"uplinks"`
			Score     float64 `json:"score"`
			Signaling string  `json:"signaling"`
		} `json:"nodes"`
	}
	if json.Unmarshal(b, &daten) != nil {
		return nil
	}
	type kandidat struct {
		punkte float64
		url    string
	}
	var ks []kandidat
	for _, n := range daten.Nodes {
		if !n.Active || len(n.Uplinks) == 0 {
			continue // nur aktive Knoten mit Aussenkanal
		}
		u := strings.TrimRight(n.Signaling, "/")
		if u == "" {
			continue
		}
		ks = append(ks, kandidat{n.Score, u + "/signaling.php"})
	}
	sort.SliceStable(ks, func(i, j int) bool { return ks[i].punkte > ks[j].punkte })
	var raus []string
	for i, k := range ks {
		if i >= gatewayAnzahl {
			break
		}
		raus = append(raus, k.url)
	}
	return raus
}

// Gibt zurueck, ob der Sprung WIRKLICH getragen hat -- nicht, ob er
// abgeschickt wurde. Das ist der Unterschied aus Bug 19a.
func routeHopSenden(zielURL string, nutzlast []byte) bool {
	klient := &http.Client{Timeout: fedHTTPTimeout}
	req, err := http.NewRequest("POST", zielURL+"?action=channel_route",
		bytes.NewReader(nutzlast))
	if err != nil {
		return false
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := klient.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	roh, _ := io.ReadAll(io.LimitReader(resp.Body, 64*1024))
	return len(roh) > 0
}

// channelRoute laeuft ABSICHTLICH ausserhalb der globalen Sperre: Die
// Weiterleitung macht blockierendes HTTP (bis fedHTTPTimeout je Ziel). Unter
// mu wuerde das jede andere Anfrage anhalten. signaling.php hat das Problem
// nicht -- dort ist jede Anfrage ein eigener Prozess.
func channelRoute(body map[string]any) map[string]any {
	fehler := map[string]any{"ok": false, "fehler": "from und text erforderlich"}
	msg, _ := body["msg"].(map[string]any)
	if msg == nil {
		return fehler
	}
	feld := func(m map[string]any, k string) string {
		if v, ok := m[k].(string); ok {
			return v
		}
		return ""
	}
	channel := feld(msg, "channel")
	if channel == "" {
		channel = feld(body, "channel")
	}
	if channel == "" {
		channel = "general"
	}
	text := strings.TrimSpace(feld(msg, "text"))
	sender := strings.TrimSpace(feld(msg, "from"))
	if text == "" || sender == "" {
		return fehler
	}
	msgID := feld(msg, "msg_id")
	if msgID == "" {
		r := make([]byte, 4)
		rand.Read(r)
		msgID = hex.EncodeToString(r)
	}
	senderName := feld(msg, "sender_name")
	if senderName == "" {
		senderName = sender
	}
	zeit := float64(time.Now().UnixMilli())
	if t, ok := msg["timestamp"].(float64); ok && t > 0 {
		zeit = t
	}
	istHop, _ := body["_route_hop"].(bool)

	// Der Typ wird GESETZT, nicht aus der Eingabe gelesen. Damit kann diese
	// Aktion ausschliesslich chat_broadcast erzeugen und niemals als
	// Verstaerker fuer Direktnachrichten dienen -- ein mitgeschicktes "to"
	// faellt ersatzlos weg.
	nutzlast, _ := json.Marshal(map[string]any{
		"type": "chat_broadcast", "from": sender, "channel": channel,
		"text": text, "sender_name": senderName,
		"timestamp": int64(zeit), "msg_id": msgID, "routed": true,
	})
	eintrag := map[string]any{"from": sender, "payload": string(nutzlast),
		"ts": float64(time.Now().Unix()), "msg_id": msgID}

	// Schritt 1: lokal verteilen, kurz unter der Sperre.
	verteilt := 0
	mu.Lock()
	cleanup()
	for _, p := range peers {
		if time.Since(p.heartbeat) >= peerTimeout {
			continue
		}
		p.relayMsgs = tailMap(append(p.relayMsgs, eintrag), 50)
		verteilt++
	}
	mu.Unlock()

	// Schritt 2: genau EIN Sprung nach draussen, ohne Sperre.
	weitergeleitet := false
	if !istHop {
		hop, _ := json.Marshal(map[string]any{
			"msg": msg, "channel": channel, "_route_hop": true})
		for _, gw := range channelGatewaysSuchen(channel) {
			if routeHopSenden(gw, hop) {
				weitergeleitet = true
			}
		}
		for _, partner := range fedPartnerLaden() {
			u := strings.TrimRight(feld(partner, "url"), "/")
			if u != "" && routeHopSenden(u, hop) {
				weitergeleitet = true
			}
		}
	}
	return map[string]any{"ok": true, "verteilt": verteilt,
		"weitergeleitet": weitergeleitet}
}

func handleSignaling(action string, params map[string]string, body map[string]any) map[string]any {
	// Vor der globalen Sperre abgefangen -- siehe channelRoute().
	if action == "channel_route" {
		return channelRoute(body)
	}
	mu.Lock()
	defer mu.Unlock()
	cleanup()

	str := func(k string) string {
		if v, ok := body[k]; ok {
			if s, ok := v.(string); ok {
				return s
			}
		}
		return ""
	}
	caps := func() []string {
		if v, ok := body["capabilities"]; ok {
			if arr, ok := v.([]any); ok {
				out := make([]string, 0, len(arr))
				for _, x := range arr {
					if s, ok := x.(string); ok {
						out = append(out, s)
					}
				}
				return out
			}
		}
		return nil
	}
	ts := func() int64 { return time.Now().Unix() }

	// Nickname auf 20 Zeichen begrenzen (wie im Python-Server)
	nick := func() string {
		s := str("nickname")
		if len(s) > 20 {
			s = s[:20]
		}
		return s
	}
	hasNick := func() bool { _, ok := body["nickname"]; return ok }

	emptySlice := func() []map[string]any { return []map[string]any{} }

	switch action {

	case "register":
		pubkey := str("pubkey")
		id := idAusPubkey(pubkey)

		if id != "" {
			// Die ID wird aus dem Schluessel berechnet, nicht vom Client
			// uebernommen. Eine fremde ID zu beanspruchen setzt damit den
			// passenden privaten Schluessel voraus.
			var ts int64
			if v, ok := body["reg_ts"]; ok {
				if f, ok := v.(float64); ok {
					ts = int64(f)
				}
			}
			if !pruefeAnmeldung(pubkey, ts, str("reg_sig")) {
				return map[string]any{"ok": false, "error": "Anmeldenachweis ungueltig"}
			}
		} else {
			// Aelterer Knoten ohne Schluessel: bekommt eine zufaellige ID und
			// darf mitreden, seine Nachrichten gelten bei den anderen aber
			// als ungeprueft.
			preferred := str("preferred_id")
			if _, belegt := peers[preferred]; !peerIDRx.MatchString(preferred) || belegt {
				id = tokenHex()
			} else {
				id = preferred
			}
		}

		np := newPeer(id, caps())
		np.nickname = nick()
		np.pubkey = pubkey
		np.session = tokenHex()
		peers[id] = np
		return map[string]any{"ok": true, "peer_id": id, "session": np.session}

	case "heartbeat":
		id := str("peer_id")
		if !istGueltigePeerID(id) {
			return map[string]any{"ok": false, "error": "Ungueltige peer_id"}
		}
		if !sitzungOk(id, body) {
			return map[string]any{"ok": false, "error": "Sitzung ungueltig"}
		}
		if p, ok := peers[id]; ok {
			p.heartbeat = time.Now()
			if c := caps(); c != nil {
				p.capabilities = c
			}
			// Feld-Praesenz pruefen, nicht Leerheit -- sonst liesse sich
			// ein Name nie wieder loeschen.
			if hasNick() {
				p.nickname = nick()
			}
		} else {
			// Peer durch Timeout geloescht — automatisch neu registrieren.
			// Das mitgeschickte Sitzungsgeheimnis wird uebernommen, damit der
			// rechtmaessige Knoten geschuetzt bleibt, ohne sich neu anmelden
			// zu muessen.
			np := newPeer(id, caps())
			np.nickname = nick()
			np.session = str("session")
			peers[id] = np
		}
		return map[string]any{"ok": true}

	case "peers":
		myID := params["peer_id"]
		result := []map[string]any{}
		for id, p := range peers {
			if id == myID {
				continue
			}
			result = append(result, map[string]any{
				"id": p.id, "capabilities": p.capabilities,
				"nickname": p.nickname,
				// Der Schluessel wird mitgeliefert, damit Empfaenger
				// Signaturen pruefen koennen. Faelschen bringt nichts:
				// Jeder rechnet selbst nach, ob er zur ID passt.
				"pubkey": p.pubkey,
				"joined": p.joined,
			})
		}
		return map[string]any{"ok": true, "peers": result, "total": len(result)}

	case "offer":
		f, t, sdp := str("from"), str("to"), str("sdp")
		if sdp == "" || !istGueltigePeerID(f) || !istGueltigePeerID(t) {
			return map[string]any{"ok": false}
		}
		if p, ok := peers[t]; ok {
			p.offers = tailMap(append(p.offers, map[string]any{"from": f, "sdp": sdp, "ts": ts()}), 10)
		}
		return map[string]any{"ok": true}

	case "answer":
		f, t, sdp := str("from"), str("to"), str("sdp")
		if sdp == "" || !istGueltigePeerID(f) || !istGueltigePeerID(t) {
			return map[string]any{"ok": false}
		}
		if p, ok := peers[t]; ok {
			p.answers = tailMap(append(p.answers, map[string]any{"from": f, "sdp": sdp, "ts": ts()}), 10)
		}
		return map[string]any{"ok": true}

	case "ice":
		f, t, c2 := str("from"), str("to"), str("candidate")
		if c2 == "" || !istGueltigePeerID(f) || !istGueltigePeerID(t) {
			return map[string]any{"ok": false}
		}
		if p, ok := peers[t]; ok {
			p.ice = tailMap(append(p.ice, map[string]any{"from": f, "candidate": c2, "ts": ts()}), 50)
		}
		return map[string]any{"ok": true}

	case "relay_pubkey":
		f, t, k := str("from"), str("to"), str("pubkey")
		if k == "" || !istGueltigePeerID(f) || !istGueltigePeerID(t) {
			return map[string]any{"ok": false}
		}
		if p, ok := peers[t]; ok {
			p.relayPubkeys = tailMap(append(p.relayPubkeys, map[string]any{"from": f, "pubkey": k, "ts": ts()}), 20)
		}
		return map[string]any{"ok": true}

	case "relay_cipher":
		f, t := str("from"), str("to")
		iv, ct := str("iv"), str("ciphertext")
		if iv == "" || ct == "" || !istGueltigePeerID(f) || !istGueltigePeerID(t) {
			return map[string]any{"ok": false}
		}
		eintrag := map[string]any{"from": f, "iv": iv, "ciphertext": ct,
			"ts": float64(ts()), "msg_id": str("msg_id"), "cipher": true}
		if p, ok := peers[t]; ok {
			p.relayCiphers = tailMap(append(p.relayCiphers, eintrag), 50)
			return map[string]any{"ok": true, "zustellung": "direkt"}
		}
		// Auch verschluesselte Nachrichten wandern ins Postfach. Der Server
		// sieht dabei weiterhin nur Geheimtext.
		if postfachAblegen(t, eintrag) {
			return map[string]any{"ok": true, "zustellung": "postfach"}
		}
		return map[string]any{"ok": true, "zustellung": "verworfen"}

	// Schmalband-Bruecke eingehend (LoRa → Browser): meshtastic_bridge.py postet
	// hierher, der Server verteilt die Nachricht an alle aktiven Breitband-Peers.
	case "bruecke":
		msg, _ := body["msg"].(map[string]any)
		strMsg := func(k string) string { v, _ := msg[k].(string); return strings.TrimSpace(v) }
		text, sender := strMsg("text"), strMsg("from")
		if text == "" || sender == "" {
			return map[string]any{"ok": false, "fehler": "from und text erforderlich"}
		}
		channel := strMsg("channel")
		if channel == "" {
			channel = "general"
		}
		senderName := strMsg("sender_name")
		if senderName == "" {
			senderName = sender
		}
		msgId := strMsg("msg_id")
		if msgId == "" {
			msgId = fmt.Sprintf("%x", time.Now().UnixNano())
		}
		var tsMs int64
		if v, ok := msg["timestamp"].(float64); ok {
			tsMs = int64(v)
		} else {
			tsMs = time.Now().UnixMilli()
		}
		pskOk, _ := msg["psk_ok"].(bool)
		pskErr, _ := msg["psk_fehler"].(bool)

		// Adressierung vom Funk aus: "[OWLP:kennung] Text".
		//
		// Die Bruecke hat das Praefix abgetrennt und schickt die Kennung als
		// "to". Hier wird sie auf eine vollstaendige Peer-ID aufgeloest.
		//
		// Das Praefix ist eine ADRESSE, kein Ausweis. Es entscheidet, WOHIN
		// zugestellt wird — niemals, ob geprueft wird. Der Umschlag traegt
		// weiter "schmalband": true, der Empfaenger zeigt [LoRa] an.
		//
		// Bei Mehrdeutigkeit wird NICHT geraten: Acht Hex-Zeichen sind 32 Bit,
		// zwei Knoten koennen denselben Anfang haben. Lieber oeffentlich
		// zustellen als an den Falschen. Verworfen wird nie.
		toPraefix := strings.ToLower(strMsg("to"))
		if toPraefix != "" && !hexKennung.MatchString(toPraefix) {
			toPraefix = ""
		}
		lebend := []string{}
		for pid, p := range peers {
			if time.Since(p.heartbeat) < peerTimeout {
				lebend = append(lebend, pid)
			}
		}
		zustellung, ziel := "kanal", ""
		if toPraefix != "" {
			treffer := []string{}
			for _, pid := range lebend {
				if strings.HasPrefix(pid, toPraefix) {
					treffer = append(treffer, pid)
				}
			}
			if len(treffer) == 1 {
				zustellung, ziel = "direkt", treffer[0]
			}
		}
		typ := "chat_broadcast"
		if zustellung == "direkt" {
			typ = "chat_direct"
		}
		nutz := map[string]any{
			"type": typ, "from": sender, "channel": channel,
			"text": text, "sender_name": senderName,
			"timestamp": tsMs, "msg_id": msgId, "schmalband": true,
			// "link" ist der Herkunftsvermerk nach Paragraph 3.1. Er gehoert
			// zusaetzlich in die Nutzlast, weil nicht jeder Empfaenger den
			// Umschlag auswertet: Der v1<->v2-Gateway liest aus
			// "relay_messages" nur "payload" und uebersetzt es in einen
			// v2-Umschlag. Stuende der Vermerk nur aussen, verloere eine
			// Funknachricht beim Eintritt ins native Netz ihre Herkunft und
			// erschiene dort als gewoehnliche unsignierte Nachricht.
			//
			// Das ist KEIN zweiter Weg, die Signaturpruefung abzuschalten:
			// Der Client wertet "link" erst aus, NACHDEM er geprueft hat,
			// und nur um zu erklaeren, warum keine Signatur da war.
			"link":   "narrowband",
			"psk_ok": pskOk, "psk_fehler": pskErr,
		}
		if zustellung == "direkt" {
			nutz["to"] = ziel
		}
		payload, _ := json.Marshal(nutz)
		// "schmalband" gehoert auf den Umschlag, nicht nur in die Nutzlast.
		// Der Client setzt daraufhin die Signaturpruefung aus — diese
		// Entscheidung darf deshalb nicht aus einem Feld stammen, das ein
		// beliebiger Peer ueber "relay_plain" selbst mitschicken koennte.
		// Nur dieser Bruecken-Endpunkt markiert den Umschlag so;
		// "relay_plain" baut seinen Eintrag ohne dieses Feld. In der
		// Nutzlast bleibt es zusaetzlich stehen, damit aeltere Clients
		// weiterhin das [LoRa]-Kennzeichen anzeigen.
		eintrag := map[string]any{"from": sender, "payload": string(payload),
			"ts": float64(ts()), "msg_id": msgId, "schmalband": true}
		ziele := lebend
		if zustellung == "direkt" {
			ziele = []string{ziel}
		}
		verteilt := 0
		for _, pid := range ziele {
			if p, ok := peers[pid]; ok {
				p.relayMsgs = tailMap(append(p.relayMsgs, eintrag), 50)
				verteilt++
			}
		}
		return map[string]any{"ok": true, "verteilt": verteilt,
			"zustellung": zustellung, "ziel": ziel}

	// bruecke_raus via ?action=bruecke_raus (wie network.js es sendet):
	// methode-Feld entscheidet ob ablegen oder abholen.
	case "bruecke_raus":
		methode, _ := body["methode"].(string)
		if methode == "abholen" {
			return handleSignaling("bruecke_raus_abholen", params, body)
		}
		return handleSignaling("bruecke_raus_ablegen", params, body)

	// Schmalband-Bruecke ausgehend (Browser → LoRa): Browser legt hier ab,
	// Bruecke pollt GET /bruecke_raus und sendet zum Funkgeraet.
	case "bruecke_raus_ablegen":
		text, sender := strings.TrimSpace(str("text")), strings.TrimSpace(str("from"))
		if text == "" || sender == "" {
			return map[string]any{"ok": false}
		}
		eintrag := map[string]any{
			"from": sender, "text": text,
			"msg_id": str("msg_id"), "channel": str("channel"), "ts": float64(ts()),
		}
		brueckeRaus = append(brueckeRaus, eintrag)
		if len(brueckeRaus) > 100 {
			brueckeRaus = brueckeRaus[len(brueckeRaus)-100:]
		}
		return map[string]any{"ok": true}

	case "bruecke_raus_abholen":
		msgs := brueckeRaus
		brueckeRaus = nil
		if msgs == nil {
			msgs = []map[string]any{}
		}
		return map[string]any{"ok": true, "nachrichten": msgs}

	// Kanalverteilung: EIN Aufruf, der Server legt die Rundnachricht in die
	// Postfaecher aller angemeldeten Knoten.
	//
	// Warum: Eine Rundnachricht ging bis 31.08.2026 ueber den Rueckfallweg an
	// hoechstens sechs Empfaenger (RELAY_FANOUT), und weitergereicht wurde sie
	// nur ueber offene WebRTC-Kanaele. Haengen alle ueber Mobilfunk, traegt
	// nichts den Rest. Gemessen mit zehn gestaffelt beigetretenen Teilnehmern:
	// vorher 1 von 10, nachher 10 von 10.
	//
	// Warum der Server das darf: Er sieht den Inhalt oeffentlicher Kanaele
	// ohnehin - relay_plain legt die Nutzlast im Klartext ab. Direktnachrichten
	// laufen ueber relay_cipher und bleiben fuer ihn unlesbar.
	//
	// Die harte Grenze: NUR chat_broadcast. Sonst waere die Aktion ein
	// Verstaerker fuer Direktnachrichten. Der Typ wird aus der Nutzlast gelesen
	// und geprueft, nicht geglaubt.
	case "kanal_fanout":
		f, payload := str("from"), str("payload")
		if payload == "" || !istGueltigePeerID(f) {
			return map[string]any{"ok": false}
		}
		var nutzlast map[string]any
		if err := json.Unmarshal([]byte(payload), &nutzlast); err != nil {
			return map[string]any{"ok": false, "error": "Nutzlast unlesbar"}
		}
		if typ, _ := nutzlast["type"].(string); typ != "chat_broadcast" {
			return map[string]any{"ok": false, "error": "Nur chat_broadcast"}
		}
		eintrag := map[string]any{"from": f, "payload": payload,
			"ts": float64(ts()), "msg_id": str("msg_id")}
		n := 0
		for id, p := range peers {
			if id == f {
				continue
			}
			p.relayMsgs = tailMap(append(p.relayMsgs, eintrag), 50)
			n++
		}
		return map[string]any{"ok": true, "zustellung": "kanal", "empfaenger": n}

	case "fed_register":
		// GESCHUETZT: Schranke im HTTP-Handler. Ohne sie konnte sich jeder
		// eintragen und bekam den ueberregionalen Verkehr im Klartext
		// zugestellt (CLAUDE.md Nr. 27).
		fedURL := strings.TrimSpace(str("url"))
		fedName := str("name")
		if fedName == "" {
			fedName = "Unbekannt"
		}
		if len(fedName) > 60 {
			fedName = fedName[:60]
		}
		if fedURL == "" || (!strings.HasPrefix(fedURL, "http://") &&
			!strings.HasPrefix(fedURL, "https://")) {
			return map[string]any{"ok": false, "error": "Ungueltige URL"}
		}
		fedPartnerSpeichern(fedURL, fedName)
		return map[string]any{"ok": true}

	case "fed_peers":
		// Ebenfalls geschuetzt: Die Partnerliste ist eine Auskunft ueber
		// die Netztopologie.
		liste := []map[string]any{}
		for _, pp := range fedPartnerLaden() {
			liste = append(liste, pp)
		}
		return map[string]any{"ok": true, "partners": liste}

	case "relay_plain":
		f, t, payload := str("from"), str("to"), str("payload")
		if payload == "" || !istGueltigePeerID(f) || !istGueltigePeerID(t) {
			return map[string]any{"ok": false}
		}
		eintrag := map[string]any{"from": f, "payload": payload,
			"ts": float64(ts()), "msg_id": str("msg_id")}
		if p, ok := peers[t]; ok {
			p.relayMsgs = tailMap(append(p.relayMsgs, eintrag), 50)
			return map[string]any{"ok": true, "zustellung": "direkt"}
		}
		// Empfaenger gerade nicht da: aufheben statt wegwerfen. Der Absender
		// erfaehrt das ueber "zustellung" und kann es anzeigen.
		if postfachAblegen(t, eintrag) {
			return map[string]any{"ok": true, "zustellung": "postfach"}
		}
		return map[string]any{"ok": true, "zustellung": "verworfen"}

	case "poll":
		id := str("peer_id")
		empty := map[string]any{
			"ok": false, "offers": emptySlice(), "answers": emptySlice(), "ice": emptySlice(),
			"relay_pubkeys": emptySlice(), "relay_ciphers": emptySlice(),
			"relay_messages": emptySlice(), "messages": emptySlice(),
		}
		if !istGueltigePeerID(id) {
			return empty
		}
		if !sitzungOk(id, body) {
			empty["error"] = "Sitzung ungueltig"
			return empty
		}
		p, ok := peers[id]
		if !ok {
			return empty
		}
		msgs := []map[string]any{}
		for _, o := range p.offers {
			msgs = append(msgs, map[string]any{"action": "offer", "from": o["from"], "sdp": o["sdp"]})
		}
		for _, a := range p.answers {
			msgs = append(msgs, map[string]any{"action": "answer", "from": a["from"], "sdp": a["sdp"]})
		}
		for _, i := range p.ice {
			msgs = append(msgs, map[string]any{"action": "ice", "from": i["from"], "candidate": i["candidate"]})
		}
		// Was im Postfach lag, wird jetzt zugestellt — nach Art getrennt,
		// damit der Client es wie frisch eingetroffene Nachrichten behandelt.
		wartend := postfachAbholen(id)
		ausPostfachKlar := []map[string]any{}
		ausPostfachCipher := []map[string]any{}
		for _, e := range wartend {
			if c, _ := e["cipher"].(bool); c {
				ausPostfachCipher = append(ausPostfachCipher, e)
			} else {
				ausPostfachKlar = append(ausPostfachKlar, e)
			}
		}

		data := map[string]any{
			"ok":     true,
			"offers": p.offers, "answers": p.answers, "ice": p.ice,
			"relay_pubkeys":  p.relayPubkeys,
			"relay_ciphers":  append(append([]map[string]any{}, p.relayCiphers...), ausPostfachCipher...),
			"relay_messages": append(append([]map[string]any{}, p.relayMsgs...), ausPostfachKlar...),
			"messages":       msgs,
			// Damit der Empfaenger weiss, dass etwas nachgereicht wurde.
			"nachgereicht": len(wartend),
		}
		p.offers = nil
		p.answers = nil
		p.ice = nil
		p.relayPubkeys = nil
		p.relayCiphers = nil
		p.relayMsgs = nil
		p.heartbeat = time.Now()
		return data

	case "leave":
		delete(peers, str("peer_id"))
		return map[string]any{"ok": true}

	case "nearby":
		cutoff := time.Now().Add(-discoveryTimeout)
		nearbyMu.Lock()
		active := []string{}
		for u, t2 := range nearbySticks {
			if t2.After(cutoff) {
				active = append(active, u)
			}
		}
		nearbyMu.Unlock()
		return map[string]any{"ok": true, "urls": active}

	case "stats":
		compute := 0
		for _, p := range peers {
			for _, c2 := range p.capabilities {
				if c2 == "compute" {
					compute++
				}
			}
		}
		return map[string]any{"ok": true, "total_peers": len(peers), "compute_nodes": compute, "timestamp": time.Now().Unix()}

	case "debug":
		now := time.Now()
		result := []map[string]any{}
		for _, p := range peers {
			result = append(result, map[string]any{
				"id": p.id, "caps": p.capabilities,
				"heartbeat_ago_s": now.Sub(p.heartbeat).Seconds(),
				"relay_queue":     len(p.relayMsgs), "offers_queue": len(p.offers), "answers_queue": len(p.answers),
			})
		}
		return map[string]any{"ok": true, "peers": result, "total": len(result), "server_time": now.Unix()}
	}

	return map[string]any{"ok": false, "error": "Unbekannte Aktion: " + action}
}

// ---------------------------------------------------------------- UDP-Entdeckung

func localIP() string {
	conn, err := net.Dial("udp", "10.255.255.255:1")
	if err != nil {
		return "127.0.0.1"
	}
	defer conn.Close()
	return conn.LocalAddr().(*net.UDPAddr).IP.String()
}

func discoveryBroadcaster(serverPort int) {
	addr := &net.UDPAddr{IP: net.IPv4bcast, Port: discoveryPort}
	conn, err := net.DialUDP("udp", nil, addr)
	if err != nil {
		fmt.Printf("[Discovery] Broadcaster Fehler: %v\n", err)
		return
	}
	defer conn.Close()
	conn.SetWriteBuffer(1024)
	for {
		ip := localIP()
		msg, _ := json.Marshal(map[string]string{
			"type": "owlp_announce",
			"url":  fmt.Sprintf("http://%s:%d/signaling.php", ip, serverPort),
		})
		conn.Write(msg)
		time.Sleep(discoveryInterval)
	}
}

func discoveryListener(ownPort int) {
	addr := &net.UDPAddr{Port: discoveryPort}
	conn, err := net.ListenUDP("udp", addr)
	if err != nil {
		fmt.Printf("[Discovery] Listener konnte Port %d nicht binden: %v\n", discoveryPort, err)
		return
	}
	defer conn.Close()
	ownSuffix := fmt.Sprintf(":%d/signaling.php", ownPort)
	buf := make([]byte, 1024)
	for {
		conn.SetReadDeadline(time.Now().Add(2 * time.Second))
		n, _, err := conn.ReadFromUDP(buf)
		if err != nil {
			continue
		}
		var msg map[string]string
		if json.Unmarshal(buf[:n], &msg) != nil {
			continue
		}
		if msg["type"] == "owlp_announce" {
			u := strings.TrimSpace(msg["url"])
			if u != "" && !strings.HasSuffix(u, ownSuffix) {
				nearbyMu.Lock()
				nearbySticks[u] = time.Now()
				nearbyMu.Unlock()
			}
		}
	}
}

// ---------------------------------------------------------------- ZIP-Download

const zipReadme = `Eulennetzwerk — Eigenen Knoten starten
======================================

Option A — kein Python nötig (empfohlen):
  Windows:       OWLP_Server.exe doppelklicken
  Linux x86:     chmod +x owlp_server && ./owlp_server 8080 .
  Raspberry Pi:  chmod +x owlp_server_arm && ./owlp_server_arm 8080 .

Option B — Python 3 (falls vorhanden):
  Windows:  starten.bat doppelklicken
  Linux/Mac: chmod +x starten.sh && ./starten.sh

Danach im Browser aufrufen:
  http://localhost:8080

Andere Geräte im selben WLAN:
  http://<deine-IP>:8080
  (IP steht beim Start im Terminal)

Das Netz verbindet sich automatisch mit anderen
Eulennetzwerk-Knoten im selben Netzwerk.
`

const zipBat = `@echo off
setlocal
echo Eulennetzwerk startet...

where python >nul 2>nul
if %errorlevel%==0 (
    echo Python gefunden.
    python signaling_server.py 8080 .
    goto end
)

if exist "python\python.exe" (
    echo Eingebettetes Python wird verwendet.
    python\python.exe signaling_server.py 8080 .
    goto end
)

if exist "OWLP_Server.exe" (
    echo Python nicht gefunden — starte OWLP_Server.exe
    OWLP_Server.exe 8080 .
    goto end
)

echo FEHLER: Kein Python und keine OWLP_Server.exe gefunden.
echo Bitte python.org/downloads besuchen oder OWLP_Server.exe herunterladen.
pause
:end
`

const zipSh = `#!/bin/bash
echo 'Eulennetzwerk startet...'
IP=$(python3 -c "import socket; s=socket.socket(); s.connect(('10.255.255.255',1)); print(s.getsockname()[0]); s.close()" 2>/dev/null || echo 'localhost')
echo "Erreichbar unter: http://$IP:8080"
if command -v python3 &>/dev/null; then
    python3 signaling_server.py 8080 .
elif [ -f ./owlp_server ]; then
    chmod +x ./owlp_server && ./owlp_server 8080 .
elif [ -f ./owlp_server_arm ]; then
    chmod +x ./owlp_server_arm && ./owlp_server_arm 8080 .
else
    echo "FEHLER: Python 3 nicht gefunden und kein owlp_server binary vorhanden."
    exit 1
fi
`

func serveZip(w http.ResponseWriter) {
	webFiles := []string{
		"index.html", "welcome.html", "hilfe.html", "network.js",
		// Ohne diese beiden gibt es keine Identitaet und keine
		// Signaturpruefung — der Knoten waere nicht lauffaehig.
		"identity.js", "nacl-fast.js",
		// transport.js ebenso: network.js importiert es in Zeile 16
		// bedingungslos. Fehlt es, scheitert der ES-Modul-Import, und
		// damit laedt network.js ueberhaupt nicht — window.IlijaNetwork
		// bleibt undefiniert, kein Netz, kein Chat. Bis 08/2026 fehlte
		// die Datei in allen drei ZIP-Bauern; das heruntergeladene
		// Paket ergab einen toten Knoten.
		"transport.js",
		"owlp-chat-widget.js", "signaling_server.py",
		"registry.json", "ilija_kernel.py", "owlp2d.py",
		"signaling_server.go", "build_go.bat", "build_exe.bat",
		"hotspot.bat", "hotspot.ps1",
	}
	optionalBins := []string{
		"OWLP_Server.exe", "owlp_server", "owlp_server_arm",
	}

	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)

	for _, fname := range append(webFiles, optionalBins...) {
		if data, err := os.ReadFile(fname); err == nil {
			f, _ := zw.Create(fname)
			f.Write(data)
		}
	}
	if f, err := zw.Create("LIES_MICH.txt"); err == nil {
		f.Write([]byte(zipReadme))
	}
	if f, err := zw.Create("starten.bat"); err == nil {
		f.Write([]byte(zipBat))
	}
	if f, err := zw.Create("starten.sh"); err == nil {
		f.Write([]byte(zipSh))
	}
	zw.Close()

	data := buf.Bytes()
	w.Header().Set("Content-Type", "application/zip")
	w.Header().Set("Content-Disposition", `attachment; filename="Eulennetzwerk.zip"`)
	w.Header().Set("Content-Length", strconv.Itoa(len(data)))
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.Write(data)
}

// ---------------------------------------------------------------- HTTP-Handler

type sigServer struct {
	fs http.Handler
}

// ── Grossdateien: Archive und Modell ────────────────────────────────────
//
// POSITIVLISTE, kein freier Dateizugriff: nur *.zim aus wissen/ und *.gguf
// aus modelle/, nur der Dateiname ohne jeden Pfadanteil. Dieser Server
// laeuft in einer Krise auf fremden Geraeten — er darf kein Fenster ins
// Dateisystem oeffnen.
//
// Gleiche Regeln wie in signaling_server.py. Weicht eines vom anderen ab,
// verhaelt sich derselbe Stick je nach gestartetem Programm anders.
func paketOrdner() string {
	// Die Binaerdatei liegt neben web/ oder darin — beides zulassen.
	if exe, err := os.Executable(); err == nil {
		d := filepath.Dir(exe)
		if st, err := os.Stat(filepath.Join(d, "wissen")); err == nil && st.IsDir() {
			return d
		}
		if st, err := os.Stat(filepath.Join(filepath.Dir(d), "wissen")); err == nil && st.IsDir() {
			return filepath.Dir(d)
		}
	}
	if wd, err := os.Getwd(); err == nil {
		if st, err := os.Stat(filepath.Join(wd, "wissen")); err == nil && st.IsDir() {
			return wd
		}
		return filepath.Dir(wd)
	}
	return "."
}

func paketDatei(name string) string {
	entpackt, err := url.PathUnescape(name)
	if err != nil {
		return ""
	}
	// Kein Pfadanteil, keine Tricks.
	if entpackt == "" || strings.ContainsAny(entpackt, `/\`) ||
		strings.Contains(entpackt, "..") {
		return ""
	}
	stamm := paketOrdner()
	for _, p := range []struct{ ordner, endung string }{
		{"wissen", ".zim"}, {"modelle", ".gguf"},
	} {
		if !strings.HasSuffix(strings.ToLower(entpackt), p.endung) {
			continue
		}
		voll := filepath.Join(stamm, p.ordner, entpackt)
		// Nach dem Aufloesen noch einmal pruefen, dass wir im erlaubten
		// Ordner gelandet sind — Symlinks umgehen sonst die Namenspruefung.
		echt, err := filepath.EvalSymlinks(voll)
		if err != nil {
			continue
		}
		erlaubt, err := filepath.EvalSymlinks(filepath.Join(stamm, p.ordner))
		if err != nil || filepath.Dir(echt) != erlaubt {
			continue
		}
		if st, err := os.Stat(echt); err == nil && !st.IsDir() {
			return echt
		}
	}
	return ""
}

func paketListe(w http.ResponseWriter) {
	type eintrag struct {
		Name  string `json:"name"`
		Art   string `json:"art"`
		Bytes int64  `json:"bytes"`
		URL   string `json:"url"`
	}
	stamm := paketOrdner()
	raus := []eintrag{}
	for _, p := range []struct{ ordner, endung, art string }{
		{"wissen", ".zim", "archiv"}, {"modelle", ".gguf", "modell"},
	} {
		eintraege, err := os.ReadDir(filepath.Join(stamm, p.ordner))
		if err != nil {
			continue
		}
		for _, e := range eintraege {
			if e.IsDir() || !strings.HasSuffix(strings.ToLower(e.Name()), p.endung) {
				continue
			}
			info, err := e.Info()
			if err != nil {
				continue
			}
			raus = append(raus, eintrag{e.Name(), p.art, info.Size(),
				"/paket/" + url.PathEscape(e.Name())})
		}
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"ok": true, "dateien": raus})
}

func paketSenden(w http.ResponseWriter, r *http.Request, name string) {
	pfad := paketDatei(name)
	if pfad == "" {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusNotFound)
		json.NewEncoder(w).Encode(map[string]any{"ok": false, "error": "Nicht vorhanden"})
		return
	}
	f, err := os.Open(pfad)
	if err != nil {
		http.Error(w, "Nicht lesbar", http.StatusInternalServerError)
		return
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		http.Error(w, "Nicht lesbar", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Disposition",
		`attachment; filename="`+filepath.Base(pfad)+`"`)
	// http.ServeContent macht Range und damit die Wiederaufnahme von selbst.
	// Ohne sie faengt ein 14-GB-Download nach jedem Abbruch von vorn an.
	http.ServeContent(w, r, filepath.Base(pfad), st.ModTime(), f)
}

func (s *sigServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
	w.Header().Set("Access-Control-Allow-Headers", "Content-Type")

	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusOK)
		return
	}

	path := r.URL.Path

	// Grossdateien weitergeben — Archive und Modell.
	//
	// Muss hier genauso vorhanden sein wie in signaling_server.py: Ein
	// Stick, der ueber OWLP_Server.exe laeuft, wuerde dem Nachbarn sonst
	// weiterhin nur Code geben und kein Wissen. Genau das ist Fehler 10 in
	// CLAUDE.md — drei Umsetzungen desselben Protokolls, von denen nur eine
	// gepflegt wird.
	if path == "/paket" || path == "/paket/" {
		paketListe(w)
		return
	}
	if strings.HasPrefix(path, "/paket/") {
		paketSenden(w, r, strings.TrimPrefix(path, "/paket/"))
		return
	}

	if strings.HasPrefix(path, "/signaling.php") {
		action := r.URL.Query().Get("action")
		params := map[string]string{}
		for k, v := range r.URL.Query() {
			if len(v) > 0 {
				params[k] = v[0]
			}
		}
		var body map[string]any
		if r.Method == http.MethodPost {
			json.NewDecoder(r.Body).Decode(&body)
		}
		if body == nil {
			body = map[string]any{}
		}
		// Bruecken-Aktionen auch auf diesem Weg schuetzen — sonst laesst sich
		// die Schranke unten mit ?action=bruecke schlicht umgehen.
		methode, _ := body["methode"].(string)
		istBrueckenAktion := action == "bruecke" ||
			action == "bruecke_raus_abholen" ||
			(action == "bruecke_raus" && methode == "abholen")
		if istBrueckenAktion && !brueckeErlaubt(r, body) {
			brueckeAbgelehnt(w)
			return
		}
		// Federation-Endpunkte: dieselbe Schranke, eigene Meldung.
		if (action == "fed_register" || action == "fed_peers") &&
			!brueckeErlaubt(r, body) {
			federationAbgelehnt(w)
			return
		}
		result := handleSignaling(action, params, body)
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(result)
		return
	}

	// Schmalband-Bruecke: POST /bruecke (LoRa→Browser) und GET/POST /bruecke_raus (Browser→LoRa)
	if path == "/bruecke" && r.Method == http.MethodPost {
		var body map[string]any
		json.NewDecoder(r.Body).Decode(&body)
		if body == nil {
			body = map[string]any{}
		}
		if !brueckeErlaubt(r, body) {
			brueckeAbgelehnt(w)
			return
		}
		result := handleSignaling("bruecke", nil, body)
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(result)
		return
	}
	if path == "/bruecke_raus" {
		if r.Method == http.MethodGet {
			if !brueckeErlaubt(r, map[string]any{}) {
				brueckeAbgelehnt(w)
				return
			}
			result := handleSignaling("bruecke_raus_abholen", nil, map[string]any{})
			w.Header().Set("Content-Type", "application/json")
			json.NewEncoder(w).Encode(result)
			return
		}
		if r.Method == http.MethodPost {
			var body map[string]any
			json.NewDecoder(r.Body).Decode(&body)
			if body == nil {
				body = map[string]any{}
			}
			result := handleSignaling("bruecke_raus_ablegen", nil, body)
			w.Header().Set("Content-Type", "application/json")
			json.NewEncoder(w).Encode(result)
			return
		}
	}

	if path == "/Eulennetzwerk.zip" {
		serveZip(w)
		return
	}

	// .html muss mit rein: steckt die Einstiegsseite im Cache, laedt sie
	// auch die alten Skripte nach — der Nutzer sieht dann trotz
	// aktualisiertem Server weiter den alten Stand.
	// .json gehoert seit 04.08.2026 dazu: Dahinter steckt registry.json —
	// die Liste der Server, ueber die ein Knoten ins Netz findet, und damit
	// das Mittel, um Knoten umzulenken, wenn ein Server ausfaellt. Steckt
	// sie im Cache, laeuft der Browser weiter die alten Adressen an.
	if strings.HasSuffix(path, ".js") || strings.HasSuffix(path, ".css") ||
		strings.HasSuffix(path, ".html") || strings.HasSuffix(path, ".json") ||
		strings.HasSuffix(path, "/") {
		w.Header().Set("Cache-Control", "no-cache, no-store, must-revalidate")
		w.Header().Set("Pragma", "no-cache")
	}

	s.fs.ServeHTTP(w, r)
}

// ---------------------------------------------------------------- Einstiegspunkt

func main() {
	port := 80
	dir := "."
	if len(os.Args) > 1 {
		if p, err := strconv.Atoi(os.Args[1]); err == nil {
			port = p
		}
	}
	if len(os.Args) > 2 {
		dir = os.Args[2]
	}

	if err := os.Chdir(dir); err != nil {
		fmt.Fprintf(os.Stderr, "Fehler beim Wechsel in %s: %v\n", dir, err)
		os.Exit(1)
	}

	go discoveryBroadcaster(port)
	go discoveryListener(port)
	fmt.Printf("[Discovery] UDP-Broadcast auf Port %d aktiv\n", discoveryPort)

	ip := localIP()
	addr := fmt.Sprintf(":%d", port)
	fmt.Printf("[Signaling] Port %d — %s\n", port, dir)
	fmt.Printf("[Info] Erreichbar unter: http://%s:%d\n", ip, port)

	srv := &sigServer{fs: http.FileServer(http.Dir("."))}
	if err := http.ListenAndServe(addr, srv); err != nil {
		fmt.Fprintf(os.Stderr, "Fehler: %v\n", err)
		os.Exit(1)
	}
}
