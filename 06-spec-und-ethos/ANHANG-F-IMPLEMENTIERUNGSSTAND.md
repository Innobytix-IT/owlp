# OWLP — Nachtrag F: Implementierungsstand August 2026

## Was seit Draft 0.3 gebaut wurde, und wo es steht

*Stand: 2026-08-03. Dieser Nachtrag ist eine Bestandsaufnahme, keine*
*Protokolländerung. Er ändert nichts an §2–§6 — er hält fest, was die*
*Implementierung inzwischen tut, damit die Dokumente wieder beschreiben,*
*was es gibt.*

---

## Vorbemerkung

Zwischen Draft 0.3 und heute ist der Genesis-Stick erheblich gewachsen.
Der Protokollkern ist dabei unverändert geblieben — die Erweiterungen
sind vollständig **um** ihn herum entstanden. Das war nicht selbstver-
ständlich und ist der Grund, warum dieser Nachtrag ein Anhang bleiben
kann statt ein neuer Hauptteil zu werden.

Der Anlass für diesen Text ist unangenehm und soll benannt werden: Drei
Dokumente (ETHOS, CLAUDE.md, README) warnten noch vor einem Zustand, den
es seit Wochen nicht mehr gibt, und keines erwähnte die Schutzmaßnahme,
die inzwischen tatsächlich greift. Eine Dokumentation, die vor dem
falschen Risiko warnt, ist schlechter als keine.

---

## F.1 Geltung und Abgrenzung

Unverändert gültig und maßgeblich bleiben:

- §2 Wire Format, §3 Envelope, §4 Discovery, §5 Message Types,
  §6 Routing, §10.1 Robustheit, §11 Konformitätsklassen

Zum Stand dieses Nachtrags umfasst dieser normative Pflichtteil
**236 Zeilen / 1.487 Wörter** — bei 10 pt ein Blatt A4 beidseitig. Der
Protokollkern der Referenzimplementierung `owlp2d.py` (Framing, Envelope,
Seen-Cache, gelernte Routen, Senden/Empfangen, UDP-Discovery) umfasst
**167 Zeilen Python**; die übrigen 370 Zeilen der Datei sind Backends,
Compute-Warteschlange, Verbindungsverwaltung und CLI — Implementierung,
nicht Protokoll.

**Designregel #1 ist damit eingehalten.** Alles Folgende ist Peripherie:
Auslieferung, Wissenszugriff, Transporte, Föderation. Ein Knoten, der nur
den gedruckten Pflichtteil implementiert, ist konform und findet die hier
beschriebenen Knoten.

---

## F.2 Auslieferung — zwei Zweige, ein Frontend

Die in CLAUDE.md beschriebene Trennung „zwei völlig getrennte Deployments"
existiert in dieser Form nicht mehr.

**`index_local.html` gibt es nicht mehr.** Das Pi-/Stick-Frontend ist nach
`web/index.html` gewandert. Verweise auf `05-genesis-stick/index_local.html`
in CLAUDE.md und PROJEKTPLAN.md gehen ins Leere.

Der aktuelle Stand:

| Zweig | Verzeichnis | Rolle |
|---|---|---|
| Öffentlich | `01-ionos-webserver/` | Live auf innobytix-it.de |
| Stick / Pi | `web/` | Wird vom Stick lokal ausgeliefert |

Beide `index.html` sind **bis auf eine Zeile identisch** (ein Cache-Buster
`NET_VERSION`), und beide sind die Pi-Variante: kein Pyodide, kein WebLLM.
Unterschiede bestehen nur noch in `network.js`:

| | `01-ionos-webserver/` | `web/` |
|---|---|---|
| `MAX_PEERS` | fest 8 | adaptiv 8 / 16 / 32 |
| `GLOBAL_CHANNELS` (`national`, `global`) | nicht vorhanden | vorhanden |

Die adaptive Grenze richtet sich nach Gerätetyp und `hardwareConcurrency`:
Mobilgeräte 8, schwächere Desktops 16, Desktop/Stick/Pi 32. Mobilgeräte
schonen damit Akku und RAM, stationäre Knoten übernehmen mehr Weiter-
leitungslast.

### F.2.1 Die gehostete Instanz lädt kein eigenes Modell mehr

Das ist Absicht und die tragende Entwurfsentscheidung dieses Zweigs.

Die öffentliche Instanz (IONOS oder wo immer sie liegt) hält **kein
Modell** vor — kein WebLLM, kein Download, keine CDN-Abhängigkeit. Sie
ist ein reiner **Anfragender**: Sie tritt dem Mesh bei und nutzt die
Modelle der lokal verbundenen Instanzen. Wer eine Frage stellt, weiß
nicht und muss nicht wissen, welches Gerät sie beantwortet — genau das
Kernversprechen aus §5/§6 und aus ETHOS, nur aus Sicht der Gegenseite.

Damit trägt die gehostete Seite **null Rechenlast und null Modell-
Bandbreite**. Sie ist Treffpunkt und Vermittlung, nicht Rechenzentrum.
Ein Konzern-Backend, das man abschalten könnte, entsteht so gar nicht
erst.

Die Rangfolge in `sendViaLocal()` ist:

| # | Pfad | Bedingung |
|---|---|---|
| 1 | **Schnellsuche** | Modus aktiv → Archivauszug ohne Modell |
| 2 | **Eigener Pi** | `piReady` → llama.cpp lokal, mit RAG (§F.6) |
| 3 | WebLLM | toter Pfad, siehe unten |
| 4 | **Netz-Delegation** | Freigabe erteilt → `requestComputePrivate()` |

Auf der gehosteten Instanz entfallen 2 und 3 — Pfad 4 ist dort der
einzige KI-Weg, und er erfordert die ausdrückliche Freigabe des Nutzers
(Privacy-Modal). Ohne Freigabe und ohne Rechenknoten im Netz bleibt die
Seite ein reines Chat-Werkzeug, was der korrekte Zustand ist.

Der richtige Statusanzeiger ist hier der **Compute-Zähler** in der
Kopfzeile („n anonyme Knoten stellen gerade Rechenleistung bereit"),
nicht die Pi-Statuszeile.

### F.2.2 Aufgeräumt am 2026-08-03

Die Reste des alten Entwurfs sind entfernt. Beide `index.html` sind
seither bis auf die `NET_VERSION`-Zeile identisch (1.742 Zeilen).

- **`PI_MOEGLICH`** (neu, bei den Port-Konstanten): `true`, wenn die
  Seite über `http:` ausgeliefert wird. Nur dann kann ein lokaler Pi
  überhaupt erreichbar sein — auf einer HTTPS-Seite blockiert der
  Browser jede Anfrage an `http://…:8080` als Mixed Content.
- **Pi-Statuszeile** (`#piStatusBar`) wird bei `PI_MOEGLICH === false`
  ausgeblendet, und `checkPiStatus()` wird dort gar nicht erst
  angestoßen — kein 30-Sekunden-Takt gegen einen Dienst, den es nach
  Entwurf nicht gibt. Statusanzeige ist dort „Netz"; die Aussage über
  verfügbare Rechenleistung macht der Compute-Zähler in der Kopfzeile.
- **WebLLM-Block entfernt** (85 Zeilen): `loadLocalModel()`,
  `onLocalModelChange()`, `webllmEngine`, `localModelLoaded`,
  `currentLocalModel`. Sie griffen auf Bedienelemente zu
  (`localModelSelect`, `loadModelBtn`, `modelProgress`), die es in
  dieser Auslieferung nicht mehr gibt — jeder Aufruf wäre auf einem
  `null`-Element gelandet.
- **Fehlermeldungen** sagen jetzt, was tatsächlich fehlt: bei
  `PI_MOEGLICH` der Hinweis auf fehlenden Pi und fehlende Rechenknoten
  samt Verweis auf die Schnellsuche, sonst „Gerade stellt kein
  verbundener Knoten Rechenleistung bereit — diese Seite rechnet selbst
  nicht." Die alte Aufforderung „Lade ein Modell oder aktiviere einen
  Cloud-Provider" ist raus; sie verlangte etwas, das diese Auslieferung
  nicht kann.
- **`setModus()` ruft `updateSendButtonState()`** (vorher nicht). Ohne
  das blieb der Senden-Knopf gesperrt, wenn weder Pi noch Rechenknoten
  da waren — und damit ausgerechnet die Schnellsuche unbenutzbar, die
  als einzige gar nichts davon braucht. `canSend` berücksichtigt den
  Modus jetzt ebenfalls.

**Noch offen in diesem Bereich:** Der Cloud-Pfad (`toggleCloud()`,
`switchCloudProvider()`, `saveApiKey()`, `sendViaCloud()`) ist ebenfalls
unerreichbar — die Bedienelemente `cloudToggle`, `cloudSettings`,
`providerSelect`, `apiKeyInput` existieren nicht, und `sendViaCloud()`
ruft `pyodide.runPython()` auf, während `pyodide` in dieser Auslieferung
immer `null` bleibt. Bewusst stehen gelassen: ob der Cloud-Zugang
zurückkommen soll, ist eine Produktentscheidung, keine Aufräumfrage.

**Warnung zu `Webkommunikation/`:** Dieses Verzeichnis ist ein
halb-aktueller Klon. `signaling.php` ist byte-identisch mit dem aktuellen
Stand, `network.js` und `owlp-chat-widget.js` sind Stände vom 20. Juli.
Wer von dort ausliefert, mischt neue und alte Dateien. Nicht als Quelle
für Deployments verwenden.

---

## F.3 Dienste und Ports (Genesis-Stick)

`start.py` startet in dieser Reihenfolge:

| # | Dienst | Port | Anmerkung |
|---|---|---|---|
| 1 | Konfiguration prüfen | — | ohne SETUP kein Start |
| 2 | llama.cpp (`llama-server`) | TCP 8080 | OpenAI-kompatibel |
| 3 | kiwix-serve, Allgemeinwissen | TCP 8081 | optional |
| 3b | kiwix-serve, Medizin | TCP 8082 | optional |
| 4 | `owlp2d.py` (v2-Knoten) | TCP 4712 / UDP 4711 | `--api-url 127.0.0.1:8080/v1` |
| 5 | Web- + Signaling-Server | TCP 80, sonst 8088 | ersetzt `signaling.php` |
| 6 | Audio-FSK-Brücke | — | nur wenn konfiguriert |
| 7 | Stick-Discovery | UDP 8089 (Multicast) | immer aktiv |
| 8 | Föderation | — | `fed_register` bei Partnern |
| 9 | Transport-Stack | — | siehe F.9 |
| — | Admin-Oberfläche | TCP 8090 | passwortgeschützt |

Port 80 wird bevorzugt, damit das Captive Portal ohne Portangabe im
Browser funktioniert (§A.6). Ist 80 belegt, fällt der Server auf 8088
zurück; Discovery und Föderation kündigen dann die tatsächliche URL an.

---

## F.4 Discovery — drei Ebenen, §4.1 bleibt verbindlich

Ein Genesis-Stick betreibt gleichzeitig drei Entdeckungsverfahren:

| Verfahren | Adresse | Zweck | Quelle |
|---|---|---|---|
| §4.1 Broadcast | `255.255.255.255:4711` | Protokollkonformität, Fremdknoten | `owlp2d.py` |
| Multicast | `239.255.77.76:8089` | Stick-zu-Stick-Föderation | `discovery.py` |
| Broadcast | `255.255.255.255:42424` | Browser-Signaling-Server | `signaling_server.py` |

**Wichtigstellung zu Anhang A.1:** Dessen Überschrift lautete „ersetzt
§4.1 für Genesis-Stick". Das war falsch und ist korrigiert. Der Stick
startet `owlp2d.py` und spricht §4.1 auf Port 4711 unverändert mit; der
Multicast auf 8089 kommt **zusätzlich** hinzu. Der Grund für den Multicast
bleibt gültig (Broadcast wird in gerouteten Netzen und manchen
WLAN-Konfigurationen unterdrückt) — er ist eine Ergänzung, kein Ersatz.

Wer aus dem gedruckten Anhang einen Knoten baut, der *nur* multicastet,
baut einen Knoten, den ein Knoten aus dem gedruckten Hauptteil nie
findet. Genau davor schützt Designregel #1, und genau das hätte die alte
Formulierung verursacht.

---

## F.5 Identität — selbstzertifizierende Knoten-IDs

Die Vergabe der Peer-ID hat sich umgekehrt. Bisher wünschte sich der
Client eine ID (`preferred_id`) und der Signaling-Server nickte sie ab,
sofern sie frei war — wer eine fremde ID kannte, konnte sie nach deren
Abmeldung übernehmen und für alle anderen als diese Person auftreten.

Jetzt gilt (`identity.js`):

```
Schlüsselpaar : Ed25519 (tweetnacl / nacl-fast.js)
Peer-ID       : erste 16 Byte (128 Bit) von SHA-512(pubkey), hex
Speicherung   : localStorage, Schlüssel 'owlp_identity_v1'
```

Die ID lässt sich damit nicht mehr aussuchen — sie fällt aus dem
Schlüssel heraus. Wer eine fremde ID führen will, müsste den zugehörigen
privaten Schlüssel besitzen. 128 Bit sind gewählt, damit ein Angreifer
nicht so lange Schlüssel erzeugen kann, bis einer denselben
Fingerabdruck ergibt wie sein Opfer.

**Verhältnis zu §13.5:** Die Spec beschreibt die Signaturprüfung dort als
Trust-on-First-Use und schränkt ein, sie beweise nicht, dass eine
`node_id` zu einem Schlüssel gehöre. Für diese Implementierung ist die
Einschränkung überholt: Die ID **ist** der Schlüsselabdruck. Ein Empfänger
kann die Zugehörigkeit ohne Erstkontakt und ohne vorher gesehenes `hello`
nachrechnen. Das Erstkontakt-Fenster, vor dem §13.5 warnt, existiert für
Knoten mit dieser ID-Ableitung nicht. §13.5 beschreibt das System
derzeit schwächer, als es ist.

**Warum tweetnacl und nicht `crypto.subtle`:** Der Browser gibt seine
eigene Kryptographie nur über HTTPS oder localhost frei. OWLP läuft im
Normalfall über `http://192.168.x.x` — dort gäbe es sonst gar keine
Signaturen. Die mitgelieferte Bibliothek ist keine Bequemlichkeit,
sondern die Voraussetzung dafür, dass Identität im lokalen Netz
überhaupt existiert.

Siehe auch Nachtrag D (Schlüsselidentität, Signaturkette, Postfach).

---

## F.6 Wissenszugriff — RAG ist implementiert

**Dies ist die wichtigste Korrektur dieses Nachtrags.** ETHOS, CLAUDE.md
und README führten RAG bis heute als offen. Es ist gebaut und in Betrieb.

Ablauf einer Frage im KI-Modus (`web/index.html`):

1. **Stichwortextraktion** aus der Frage, Stoppwortliste entfernt
   Füllwörter; medizinische Nomen werden vorgezogen.
2. **Archivwahl:** Wird die Frage als medizinisch erkannt und ist das
   Medizin-Archiv erreichbar, ist Port 8082 das Primärarchiv und 8081 das
   Sekundärarchiv — sonst umgekehrt.
3. **Suche** in kiwix-serve, mit Plural-Fallback; ein Treffer zählt erst
   ab 200 Zeichen Volltext als brauchbar.
4. **Artikelabruf**, Medizin-Disclaimer aus WikiMed-Artikeln entfernt,
   Kürzung auf ~6.000 Zeichen (~1.500 Token).
5. **Prompt-Aufbau:** Der Artikeltext geht als Kontext an llama.cpp. Das
   Modell formuliert aus dem Archiv, nicht aus seinem Trainingswissen —
   die in ETHOS beschriebene Zielarchitektur.

**Schnellsuche-Modus** (Umschalter neben „KI-Assistent"): liefert den
Wikipedia-Auszug **ohne jedes Sprachmodell**. Keine Halluzination
möglich, keine Rechenleistung nötig, funktioniert auf dem schwächsten
Gerät und ohne geladenes Modell. Für Sachfragen in einer Krise ist das
der belastbarste Pfad, den das System hat.

**Herkunftskennzeichnung:** Jede Antwort trägt ein Kennzeichen, aus dem
hervorgeht, worauf sie beruht — `local-rag` (Archivkontext),
`local-rag-med` (Medizin-Archiv), `schnell` / `schnell-med` (reiner
Archivauszug), `schnell-leer` (kein Treffer). Der Nutzer sieht damit, ob
eine Antwort aus einer verifizierten Quelle stammt oder nicht.

**Was das für die ETHOS-Warnung bedeutet:** Die Warnung vor halluzinie-
renden Kleinmodellen bleibt richtig, aber sie beschreibt nicht mehr den
Auslieferungszustand. Ohne erreichbares Archiv gilt sie unverändert; mit
Archiv ist das Modell überwiegend Textformatierer.

ETHOS, CLAUDE.md, README und der Praxisleitfaden sind mit diesem
Nachtrag entsprechend angepasst worden — sie führten RAG bis zum
2026-08-03 als offen.

---

## F.7 Compute-Freigabe — die 7B-Schwelle

Neu und in keinem Dokument bisher erwähnt: Ein Knoten bietet sich dem
Netz **nur dann** als Rechenknoten an, wenn sein Modell groß genug ist.

```
Modell ≥ 7B  → onComputeRequest aktiv, Capabilities ['compute','viewer']
Modell < 7B  → onComputeRequest = null, Capabilities ['viewer']
```

Die Größe wird aus dem Modellnamen gelesen, den `/v1/models` meldet
(letzter „XB"-Wert im Namen). Ist die Größe nicht ermittelbar, bleibt der
Knoten auf der sicheren Seite und teilt keine Rechenleistung.

Ein kleines Modell bleibt **lokal voll nutzbar** — es beantwortet nur
keine Anfragen fremder Knoten mehr. Die Begründung steht im Code und
gehört hierher: *in einer Krise ist keine Antwort sicherer als eine
falsche.* Wer selbst ein kleines Modell betreibt, weiß, was er hat; wer
anonym aus dem Netz eine Antwort bekommt, weiß es nicht.

Diese Regel ist die praktische Umsetzung der ETHOS-Warnung und der
eigentliche Grund, warum die alte Formulierung dort ersatzlos gestrichen
werden kann.

---

## F.8 Föderation und Kanal-Routing

**`registry.json`** ist die gemeinsame Knotenliste. `discovery.py`
schreibt neu entdeckte Sticks hinein (`source: "discovery"`), markiert
sie nach 120 s ohne Lebenszeichen als `active: false` und speichert
Score und Uplinks mit. `start.py` meldet sich beim Start per
`?action=fed_register` bei allen bekannten Partnern an.

**Kanal-Routing** (§A.4) ist auf beiden Seiten implementiert:
`signaling.php` kennt `channel_route`, wählt aus `registry.json` den
Knoten mit dem besten Uplink und leitet an ihn sowie an alle
Föderationspartner weiter. Schleifen verhindern `_route_hop` (Kanal-
Routing) und `_fed_hop` (Föderation).

Zu beachten: Die clientseitige Fähigkeit, `national`/`global` überhaupt
zu **senden**, existiert nur in `web/network.js`. Die öffentliche
IONOS-Auslieferung kann diese Kanäle nicht bespielen, wohl aber als
Gegenstelle weiterleiten.

**Score** (§A.2) ist implementiert wie spezifiziert:

```
Score = int(Uptime_h × max(Partner, 1) × MAX_PEERS) + Uplink-Bonus
Uplink-Bonus: starlink +100, packet_radio +50, lora +20
```

`MAX_PEERS` bestimmt `start.py` aus der Kernzahl (≥ 8 Kerne → 32, sonst
16). **Korrektur zu §A.2:** Dort steht, ein Einzelstick ohne Partner habe
Score 0. Das trifft wegen `max(Partner, 1)` nur im Startmoment zu —
danach wächst der Score mit der Laufzeit. Der Docstring in `discovery.py`
gibt die Formel zudem ohne `max(...)` wieder; maßgeblich ist der Code.

---

## F.9 Transport-Stack

**Stick (Python), aktiv:** `TransportRouter` verwaltet alle Kanäle nach
drei Regeln — Notfall (Priorität 1) geht über alle verfügbaren Kanäle
gleichzeitig, Normalverkehr über den schnellsten verfügbaren, und ist
keiner offen, puffert Store-and-Forward (bis 500 Nachrichten, Wieder-
holung alle 10 s, Deduplizierung über 300 s). Registriert werden
HTTP immer, Starlink automatisch erkannt, Bluetooth falls `bleak`
vorhanden, Meshtastic und Packet Radio nur wenn konfiguriert.

**Korrektur zu §A.3:** Die dort abgedruckte Basisklasse stimmt nicht mit
dem Code überein. Tatsächlich gilt:

```python
class BasisTransport(ABC):
    def starten(self) -> bool: ...
    def stoppen(self): ...
    def senden(self, nachricht: OWLPNachricht) -> bool: ...
    def verfuegbar(self) -> bool: ...
    def bandbreite_bps(self) -> int: ...
    def latenz_ms(self) -> int: ...
    def bei_empfang(self, callback): ...   # Empfang ist Callback-basiert
```

Ein `empfangen() -> Iterator`, wie §A.3 es zeigt, existiert nicht.

**Browser (JavaScript), Gerüst:** `transport.js` stellt `transportBus`
bereit, und `network.js` bindet sich daran. Es ist derzeit jedoch **kein
Transport registriert** — der Bus ist vorbereitet für kommende Module
(`meshtastic-transport.js`, `audio-transport.js`), trägt aber noch keinen
Verkehr. Das ist Baustelle, keine Funktion, und sollte nicht als
einsatzbereit dargestellt werden.

---

## F.10 Bekannte Divergenzen (Stand 2026-08-03)

Keine davon bricht den Protokollkern; alle erschweren den Nachbau und
sollten zusammengeführt werden.

| Thema | Werte im Baum | Sollwert |
|---|---|---|
| LoRa-Nutzlast | 228 (`meshtastic_bridge.py`, `owlp-chat-widget.js`, Nachtrag E) · 237 (`transport.js`) · 200 (`meshtastic_transport.py`) | **228** |
| Kanalnamen | Notfall-Kanal am 2026-08-03 auf `notfall` vereinheitlicht (siehe F.10.1). Weiter offen: `allgemein` (Stick) gegen `general` (Browser), sowie `stadt`/`viertel` | ein Vokabular |
| TTL-Vorgabe | 8 (§3, `owlp2d.py`) · 7 (`basis.py`) | **8** |
| Bandbreiteneinheit | `bandbreite_bps()` liefert **Byte/s**, heißt aber `bps`, Ausgabe „bps"; §A.3 tabelliert bit/s | Einheit klären |
| Routentabelle | 4096 Einträge (§6.5) · 256 (§A.2) | §A.2 gilt nur für das Festspeicherprofil |

### F.10.1 Notfall-Kanal vereinheitlicht (2026-08-03)

Der Notfall-Kanal heißt auf dem Draht jetzt überall **`notfall`**.
Vorher hieß er im Browser `emergency`, während Brücke, Stick-Transport
und Packet-Radio bereits `notfall` verwendeten.

**Das war eine schlafende Falle, kein aktiver Datenverlust — die
Unterscheidung ist wichtig:**

`meshtastic_bridge.py` bildet Kanalnamen über `KANAL_INDEX` auf das
Kanalbyte des Schmalbandformats ab, mit stillem Rückfall
`KANAL_INDEX.get(kanal, 0)`. Ein aus dem Browser gesendetes `emergency`
war dort unbekannt und wäre auf **Index 0 (`general`)** gefallen: eine
Notfallmeldung, die als gewöhnliche Nachricht über Funk hinausgeht, ohne
eine einzige Zeile Ausgabe.

Ausgelöst hat das bisher nichts, weil `schmal_pack()` und `schmal_parse()`
**keine Aufrufstellen haben** — das Binärformat ist ausformuliert, aber
noch nicht verdrahtet (offener Punkt im Prüfbericht vom 2026-08-02). Der
heute laufende Funkpfad geht über `mesh_channel_name()` und ist
namensbasiert; er hat `emergency` nie angefasst. Die Falle hätte in dem
Moment zugeschnappt, in dem der Schmalbandpfad in Betrieb geht.

In der Gegenrichtung kam Index 1 korrekt als `notfall` an, wofür der
Browser weder Reiter noch Verlauf hatte — es wäre ein zweiter,
ungestylter Notfall-Reiter ohne Alarmfarbe und ohne Pulssignal
entstanden.

**Zwei Gegenmaßnahmen am 2026-08-03:**

1. Der Rückfall auf Index 0 bleibt (das Byte muss belegt sein), meldet
   sich aber jetzt: `[SB WARNUNG] Kanal '<name>' ist im
   Schmalbandformat nicht belegt`. Ein stiller Rückfall auf den
   Allgemein-Kanal ist genau dann vertretbar, wenn er sichtbar ist.
2. `lagebericht` hat ein eigenes Kanalbyte bekommen (Index 3), damit er
   nicht mit `meshtastic` (Index 2) um denselben Platz konkurriert:
   `{"general": 0, "notfall": 1, "meshtastic": 2, "lagebericht": 3}`.
   Rein additiv — **nur anhängen, nie umnummerieren**, sonst ordnet ein
   Empfänger mit älterer Tabelle eine verschobene Nummer dem falschen
   Kanal zu.

Geändert: `owlp-chat-widget.js` (beide Auslieferungen, identisch),
`owlp2_bbs.fs`, §13.4 der Spec, `KANALSTRUKTUR-UND-VERTRAUEN.md`,
`demo-standalone.html`.

**Übergangsregel:** Empfangene Nachrichten mit `channel: "emergency"`
werden über `KANAL_ALIAS` weiter auf `notfall` abgebildet, damit ein
Knoten mit zwischengespeicherter alter Fassung nicht in einen zweiten,
unsichtbaren Notfall-Kanal sendet. Gesendet wird ausschließlich der neue
Name. Die Zeile darf erst verschwinden, wenn keine alten Knoten mehr
laufen.

**Warum die Sicherheitsregel das überstanden hat:** Der KI-Ausschluss
ist eine **Positivliste** (`helpableChannel`: `general`, `meshtastic`,
`ki`, `meshtastic:*`) — der Notfall-Kanal steht schlicht nicht darin.
Eine Umbenennung kann sie deshalb nicht aushebeln, und ein unbekannter
Kanalname führt nie zu einer automatischen Antwort. Eine Negativliste,
die den Notfall-Kanal beim Namen nennt, hätte bei genau dieser Änderung
stillschweigend aufgehört zu wirken. Diese Bauweise gehört so
beibehalten; §13.4 der Spec hält das jetzt als Anforderung fest.

**Nicht angefasst:** `Webkommunikation/owlp-chat-widget.js` trägt den
alten Namen weiter. Der Ordner ist ein veralteter Klon (§F.2) und
ohnehin keine Auslieferungsquelle — eine halbe Aktualisierung würde ihn
fälschlich aktuell aussehen lassen.

---

## F.11 Was dieser Nachtrag nicht löst

- ~~**Die Spec existiert zweimal.**~~ **Erledigt am 2026-08-03.**
  Zusammengeführt zu **Draft 0.4** in
  `06-spec-und-ethos/OWLP-v2-DRAFT-SPEC.md` — der einzigen gültigen
  Fassung. Der Genesis-Stick-Anhang der Zweitfassung ist als **Anhang B**
  übernommen, der Speicherkern bleibt **Anhang A** (und hat endlich seine
  fehlende Überschrift). Lizenz überall AGPL-3.0-or-later, wie `LICENSE`.
  Die alte Wurzeldatei heißt jetzt `SPEC-IST-UMGEZOGEN.md` und enthält
  nur noch einen Wegweiser — der Name sagt es, damit sie nie wieder für
  eine Spec gehalten wird.

- **Fünf Nachrichtenformate.** §3-Envelope, flaches v1-Objekt,
  `{v,t,f,x,d,s}` in `transport.js`, `OWLPNachricht` im Stick-Transport
  und das Binärformat OWLP-SB-v1 aus Nachtrag E. Die Brücken übersetzen
  paarweise. Für den Protokollkern ist das folgenlos, für die Wartung
  nicht.

- **Die Konstanten aus F.10** sind hier dokumentiert, aber nicht
  vereinheitlicht.

- **Der Cloud-Pfad** (§F.2.2) ist unerreichbarer Code und hängt an
  `pyodide`, das nie geladen wird. Ob er zurückkommt oder verschwindet,
  ist offen. Die übrigen Aufräumarbeiten in der Auslieferung sind am
  2026-08-03 erledigt worden.

- **Schreibrecht auf `lagebericht`** ist nirgends durchgesetzt (§F.10.1).
  Der Kanal hat seit dem 2026-08-03 einen eigenen Platz im
  Schmalband-Kanalbyte, aber jeder Knoten darf darauf schreiben.
  Vorgemerkt als Aufgabe **A5** in `PROJEKTPLAN.md` §4.

- **Der Schmalbandpfad ist nicht verdrahtet:** `schmal_pack()` und
  `schmal_parse()` in `meshtastic_bridge.py` haben keine Aufrufstellen.
  Das Binärformat aus Nachtrag E ist ausformuliert und getestet, aber
  noch nicht in den Nachrichtenfluss eingehängt. Der heute laufende
  Funkpfad geht namensbasiert über `mesh_channel_name()`.

---

*Nachtrag F, Version 1.0 — 2026-08-03*
*Bestandteil des OWLP Genesis-Archivs*
*Lizenz: AGPL-3.0-or-later*
