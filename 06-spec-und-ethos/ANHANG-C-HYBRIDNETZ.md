# OWLP v2 — Nachtrag: Hybride Vernetzung und Protokoll-Reparatur
## Technische Spezifikation für Kupfertunnel und dezentrale Code-Korrekturen

*Zusatzdokument zum Genesis-Archiv und der OWLP-v2-Spezifikation.*
*Dieser Text dokumentiert die Fehlerbehebungen der ersten Betriebsphase*
*sowie den Bauplan für physische Zweidraht-Brücken zwischen Funkclustern.*

*Version 1.2 — Juli 2026 (erweitert gegenüber 1.1 um §1.3–§1.5)*
*Lizenz: AGPL-3.0-or-later — Quellcode muss bei Weitergabe und Netzbetrieb offen bleiben*

---

## 1. Die Protokoll-Reparatur (Software-Ebene)

Die ersten realen Belastungstests (Browser-Mesh v1, natives Mesh v2,
Einbettungs-Widget) zeigten sechs kritische Schwachstellen. Alle sind
in den aktuellen Dateien behoben. Dieser Abschnitt dokumentiert sie
so, dass ein zukünftiger Erbauer sie bei einer Neu-Implementierung
nicht neu entdecken muss.

---

### 1.1 Server-Signaling (`signaling.php`)

**Problem:** Nachrichten konnten bei gescheitertem WebRTC-Direktkontakt
(NAT-Probleme, Mobilfunk) nicht zugestellt werden, weil die
verschlüsselte Rückfallebene serverseitig fehlte.

**Lösung — Aktionen `relay_pubkey` und `relay_cipher`:**
Der Signalisierungsserver nimmt verschlüsselte Pakete und öffentliche
Schlüsselteile (ECDH, P-256) entgegen und speichert sie in der
Peer-Daten-Struktur zwischen, bis der Empfänger sie beim nächsten
Poll abholt. Beide Postfächer werden nach dem Abholen geleert.

**Lösung — Abwärtskompatibles Polling-Mapping:**
Ältere Versionen von `widget.js` erwarten ein flaches `messages`-Array
mit dem Feld `action`, statt getrennte `offers`/`answers`/`ice`-Listen.
Die `poll`-Aktion übersetzt deshalb dynamisch:

```php
$messages = [];
foreach ($offers as $o) {
    $messages[] = ['action' => 'offer', 'from' => $o['from'], 'sdp' => $o['sdp']];
}
foreach ($answers as $a) {
    $messages[] = ['action' => 'answer', 'from' => $a['from'], 'sdp' => $a['sdp']];
}
foreach ($ice as $i) {
    $messages[] = ['action' => 'ice', 'from' => $i['from'], 'candidate' => $i['candidate']];
}
```

**Lösung — Stabile Node-ID (`preferred_id`):**
Der Server akzeptiert beim Registrieren eine `preferred_id` vom Client.
Ist sie gültig (16 Hex-Zeichen) und nicht von einem aktiven anderen
Peer belegt, wird sie als Peer-ID vergeben. So behält ein Nutzer über
Sitzungen hinweg dieselbe Kennung — analog zur hardware-gebrannten
Node-ID bei Meshtastic-Geräten.

---

### 1.2 Client-Konnektivität (`network.js`) — Race-Condition-Beseitigung

**Problem:** Bei asynchronem Verbindungsverhalten war `knownPeerIds`
beim ersten Sendeversuch leer, weil IDs erst beim nächsten Poll-Zyklus
eingetragen wurden. Die verschlüsselte Rückfallebene fand deshalb
keine Ziele und schwieg.

**Lösung — Zentrale Hilfsfunktion `registerKnownPeer`:**
Bei jedem Erstkontakt (Offer, Answer, ICE, Relay-Signal, Poll-Ergebnis)
wird die Peer-ID sofort eingetragen:

```javascript
function registerKnownPeer(peerId) {
    if (!peerId || peerId === myId) return;
    knownPeerIds.add(peerId);
}
```

Alle sechs Kontaktpunkte rufen diese Funktion auf:
`connectToPeer`, `handleOffer`, `handleAnswer`, `handleIce`,
`handleRelayPubkey`, `handleRelayCipher`.

**Lösung — Defensives Senden in `broadcastChat`:**
Temporäre Asynchronitäten werden abgefangen, indem sowohl das
historische `knownPeerIds`-Set als auch die aktive Peer-Map
kombiniert werden:

```javascript
const allTargets = new Set(knownPeerIds);
for (const activeId of peers.keys()) {
    allTargets.add(activeId);
}
```

Jeder Knoten in dieser kombinierten Menge ohne offenen Datenkanal
(`readyState !== 'open'`) wird über die verschlüsselte Rückfallebene
angesprochen.

**Lösung — Stabile Node-ID im Client:**
Beim ersten Besuch wird eine zufällige 16-Byte-ID erzeugt und in
`localStorage` unter dem Schlüssel `ilija_node_id` gespeichert.
Bei jedem weiteren Besuch wird dieselbe ID als `preferred_id` an
den Server gesendet.

---

### 1.3 Verbindungsschleife (`network.js`) — Reconnection-Cooldown

**Problem:** Wenn eine WebRTC-Verbindung scheiterte (Status `failed`
oder `disconnected`), startete das System sofort beim nächsten
Poll-Takt (alle 3 Sekunden) einen erneuten Versuch. Bei Mobilfunk-NAT,
wo direkte Verbindungen strukturell nicht funktionieren, entstand
eine Endlosschleife: Beide Seiten versuchten sich gleichzeitig zu
verbinden, beide scheiterten, beide versuchten es sofort erneut —
die Konsole füllte sich mit Hunderten von Zeilen ohne jede Pause.

**Lösung — Zweiseitiger Cooldown (`RECONNECT_COOLDOWN = 15000 ms`):**

1. Nach einem Verbindungsfehler wird der Zeitpunkt in `lastFailure`
   (Map: peerId → timestamp) gespeichert.
2. Ausgehende Verbindungsversuche (`connectToPeer`) prüfen vor dem
   Start: `Date.now() - lastFailure.get(peerId) < RECONNECT_COOLDOWN`.
3. **Entscheidend:** Eingehende Verbindungsangebote (`handleOffer`)
   prüfen dieselbe Bedingung — ohne diese zweite Sperre umgehen sich
   beide Seiten gegenseitig die Bremse.

---

### 1.4 Frühes Widget-Mounting (`index.html`)

**Problem:** Das Chatfenster-Widget wurde erst beim ersten Klick auf
"Mesh-Funk" gemountet — und damit erst dann `onChat()` registriert.
Nachrichten, die über die Rückfallebene eintrafen bevor jemand das
Fenster öffnete, trafen auf `onChatMessage === null` und
verschwanden spurlos.

**Lösung — `earlyMount()`:**
Das Widget wird sofort im Hintergrund gemountet, sobald das Netzwerk
bereit ist — unsichtbar, das Overlay bleibt geschlossen. `onChat()`
ist damit von Anfang an registriert. Beim späteren Öffnen des
Fensters erscheinen auch Nachrichten, die in der Zwischenzeit
eingetroffen sind.

```javascript
async function earlyMount() {
    // Warten bis IlijaNetwork bereit
    await window.__ilijaJoinPromise.catch(() => {});
    if (mounted) return;
    mountChatWidget('#owlp-chat', window.IlijaNetwork);
    mounted = true;
    // Overlay bleibt zu — Widget läuft unsichtbar im Hintergrund
    document.getElementById('owlp-chat').style.display = 'none';
}
earlyMount();
```

---

### 1.5 Nicknames und dynamische Meshtastic-Kanäle

**Nicknames:**
Nutzer können einen Anzeigenamen (max. 20 Zeichen) vergeben. Dieser
wird in `localStorage` gespeichert und beim `hello`-Handshake sowie
direkt in jeder ausgehenden Nachricht als `sender_name` mitgeschickt.
Der Empfänger sieht den Namen sofort, unabhängig vom Handshake-Timing.
Anzeige: "Testname3 (021fe0fd)" — Name plus Kurzkennung,
identisches Format zu Meshtastic.

**Dynamische Meshtastic-Unterkanäle:**
`meshtastic_bridge.py` extrahiert den echten Kanalnamen aus jedem
Meshtastic-Paket. Der öffentliche Standardkanal (`LongFast`) wird
auf den festen OWLP-Kanal `meshtastic` abgebildet. Alle anderen
Kanäle erhalten den Präfix `meshtastic:` gefolgt vom echten Namen
(z.B. `meshtastic:Familie`, `meshtastic:THW`).

Das Chat-Widget reagiert vollständig dynamisch: Beim ersten Empfang
einer Nachricht auf einem bisher unbekannten `meshtastic:`-Kanal
erstellt `ensureTab()` automatisch einen neuen Reiter — kein
Konfigurationsaufwand, keine fest verdrahteten Kanal-Listen.

```javascript
function ensureTab(ch) {
    if (!ch.startsWith('meshtastic:')) return;
    if (host.querySelector(`[data-ch="${CSS.escape(ch)}"]`)) return;
    const label = ch.slice('meshtastic:'.length);
    const btn = document.createElement('button');
    btn.dataset.ch = ch;
    btn.textContent = label;
    btn.addEventListener('click', () => setChannel(ch));
    el.dial.appendChild(btn);
}
```

---

## 2. Die Kupfer-Brücke (Physische Zweidraht-Reaktivierung)

In einer Krisensituation ist die Errichtung neuer High-Speed-Strecken
(z.B. Glasfaser) mangels Werkzeugen und Spleißgeräten unmöglich.
Die Reaktivierung des bestehenden, im Boden verlegten Kupfernetzes
(Telefonie und Fernsehen) ist die pragmatischste Alternative.

### 2.1 Technische Umsetzung via VDSL2-Extender

Über einfache Zwei-Draht-Telefonkabel (verdrilltes Kupfer, RJ-11)
lassen sich mit industriellen Master/Slave-Extendern weite Strecken
überbrücken:

```
[ Ethernet (RJ45) ] <--> [ Extender (Master) ] <== Telefonkupfer ==> [ Extender (Slave) ] <--> [ Ethernet (RJ45) ]
```

Leistungsdaten auf Alt-Kupfer:
- Symmetrisch **100 Mbit/s** bis **1,4 km**
- Symmetrisch **20 Mbit/s** bis **2,5 km**

**Koaxial-Reaktivierung via MoCA/G.hn:**
Verlegte Antennenkabel (Coax) können im Nahbereich (bis 500 m)
reaktiviert werden, um stabile Gigabit-Verbindungen zwischen
benachbarten Gebäuden ohne Funkstrahlung aufzubauen.

**Systemvorteil:** Da diese Extender rein auf der physikalischen
Schicht arbeiten, fließen darüber normale IP-Pakete. Ein nativer
OWLP-v2-Knoten (`owlp2d.py`) kommuniziert über reaktivierte
Kabelstrecken ohne jede Code-Änderung direkt per TCP/UDP
(§4.1/§4.2 der Spec).

---

## 3. Der LoRa-Backhaul-Tunnel (Das Wurmloch-Prinzip)

LoRa-Funknetze (Meshtastic) eignen sich hervorragend für mobile,
lokale Kommunikation, stoßen aber bei größeren Entfernungen oder
topografischen Hindernissen an ihre Grenzen. Durch die Kopplung
zweier isolierter Funknetze über eine reaktivierte Kupferader
entsteht ein extrem stabiles Hybridsystem.

### 3.1 Die Systemarchitektur

Zwei weit entfernte LoRa-Mesh-Zellen werden über eine physische
VDSL2-Kupferleitung gekoppelt:

```
[LoRa Sektor A]
       ⭩ (Funk, 868 MHz)
[Meshtastic USB-Node]
       ⭩ (Seriell)
[meshtastic_bridge.py / owlp2d.py (Sektor A)]
       ⭩ (Standard TCP/IP über VDSL-Extender)
======== REAKTIVIERTES TELEFONKABEL (Kupfer, offline) ========
       ⭨
[owlp2d.py / meshtastic_bridge.py (Sektor B)]
       ⭨ (Seriell)
[Meshtastic USB-Node]
       ⭨ (Funk, 868 MHz)
[LoRa Sektor B]
```

### 3.2 Warum dieses Hybridsystem reinen Funknetzen überlegen ist

1. **Zero Airtime:** Der Nachrichtenverkehr *zwischen* den Clustern
   läuft über den Draht. Das 868-MHz-Band bleibt frei für mobile
   Handfunkgeräte in den jeweiligen Sektoren.
2. **Umgehung des Hop-Limits:** Meshtastics interne
   Weiterleitungsgrenze (3–7 Hops) wird für den Brückenschlag
   nicht beansprucht — die Kupferleitung fungiert als virtuelles,
   latenzfreies Tunnel-Wurmloch.
3. **Mehrschichtige Datentiefe:** Während die Brücke Textnachrichten
   vermittelt, nutzen beide `owlp2d.py`-Instanzen dieselbe Leitung
   parallel, um große Datenpakete (Kiwix-Archive, Modellgewichte)
   mit 100 Mbit/s auszutauschen.

---

## 4. Fazit für Erbauer

Die stabilste unzerstörbare Netzarchitektur ist asymmetrisch.

Versuche nicht, eine ganze Region mit einer einzigen, riesigen
Funkwolke abzudecken. Baue stattdessen **kleine, engmaschige
Funkinseln** für die mobile Kommunikation vor Ort und verbinde
diese Inseln über **geerntete und geflickte Kupferdrähte** im Boden
zu einem ausfallsicheren, überregionalen Verbund. Das ist der
bewährte, funktionierende Weg für das Kommunikationsnetz der Zukunft.

---

*Version 1.2 — Juli 2026*
*Erweiterung des OWLP Genesis-Archivs*
*Lizenz: AGPL-3.0-or-later — Quellcode muss bei Weitergabe und Netzbetrieb offen bleiben*
