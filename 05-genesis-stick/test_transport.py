"""Prueft die heutigen Korrekturen am Transport-Stack â€” ohne Netzwerk."""
import io, json, os, sys, tempfile, types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from transport.basis import OWLPNachricht
from transport.http_transport import HTTPTransport
from transport.meshtastic_transport import MeshtasticTransport
from transport.router import TransportRouter

ok = fail = 0
def pruefe(name, fn):
    global ok, fail
    try:
        fn(); print(f"  OK  {name}"); ok += 1
    except AssertionError as e:
        print(f"FAIL  {name}\n      {e}"); fail += 1
    except Exception as e:
        print(f"FAIL  {name}\n      {type(e).__name__}: {e}"); fail += 1


print("--- Der Empfangspfad baut ueberhaupt eine Nachricht ---")

def t_http_empfang():
    t = HTTPTransport("http://127.0.0.1:8080/signaling.php", [])
    empfangen = []
    t.bei_empfang(empfangen.append)
    t._aktiv = True
    antwort = {"ok": True, "nachrichten": [
        {"from": "peer1", "text": "hallo", "channel": "notfall",
         "msg_id": "abc", "ts": 1000.0}]}
    aufrufe = []
    def fake_post(url, daten):
        aufrufe.append((url, daten))
        t._aktiv = False          # nur ein Durchlauf
        return antwort, 200
    with mock.patch.object(t, "_http_post", fake_post), \
         mock.patch("transport.http_transport.time.sleep", lambda s: None):
        t._poll_schleife()
    assert len(empfangen) == 1, f"erwartet 1 Nachricht, bekam {len(empfangen)}"
    m = empfangen[0]
    assert m.kategorie == "chat", m.kategorie
    assert m.kanal == "notfall", m.kanal
    assert m.inhalt == "hallo"
    assert m.zeitstempel == 1000_000, m.zeitstempel
    # Und: als POST mit methode im Body, nicht als GET mit Query
    url, daten = aufrufe[0]
    assert url.endswith("?action=bruecke_raus"), url
    assert daten == {"methode": "abholen"}, daten
pruefe("HTTP-Transport liefert eine Nachricht ein (frueher: TypeError, still verschluckt)", t_http_empfang)

def t_default_kanal():
    t = HTTPTransport("http://127.0.0.1:8080/signaling.php", [])
    empfangen = []
    t.bei_empfang(empfangen.append)
    t._aktiv = True
    def fake_post(url, daten):
        t._aktiv = False
        return {"ok": True, "nachrichten": [{"from": "p", "text": "x"}]}, 200
    with mock.patch.object(t, "_http_post", fake_post), \
         mock.patch("transport.http_transport.time.sleep", lambda s: None):
        t._poll_schleife()
    assert empfangen[0].kanal == "general", empfangen[0].kanal
pruefe("Vorgabekanal heisst 'general', nicht 'allgemein'", t_default_kanal)


print("\n--- Abgelehnt ist nicht zugestellt ---")

def t_ok_false():
    t = HTTPTransport("http://127.0.0.1:8080/signaling.php", [])
    with mock.patch.object(t, "_http_post", lambda u, d: ({"ok": False, "fehler": "leer"}, 200)):
        n = OWLPNachricht(kategorie="chat", kanal="general", absender="a", inhalt="b")
        assert t.senden(n) is False, "HTTP 200 mit ok:false darf nicht als zugestellt gelten"
pruefe("HTTP-Transport: ok:false bei Status 200 gilt als NICHT zugestellt", t_ok_false)

def t_403_meldung():
    t = HTTPTransport("http://127.0.0.1:8080/signaling.php", ["https://partner/signaling.php"])
    def fake_post(url, daten):
        if url.startswith("http://127.0.0.1"):
            return {"ok": True}, 200
        return {"ok": False}, 403
    puffer = io.StringIO()
    with mock.patch.object(t, "_http_post", fake_post), \
         mock.patch("sys.stdout", puffer):
        n = OWLPNachricht(kategorie="chat", kanal="general", absender="a", inhalt="b")
        erfolg = t.senden(n)
        t.senden(n)   # zweiter Versuch: darf nicht erneut melden
    text = puffer.getvalue()
    assert erfolg is True, "lokale Zustellung gelang, also True"
    assert text.count("403") == 1, f"genau eine Meldung erwartet:\n{text}"
    assert "bruecke_token" in text, f"Hinweis auf die Ursache fehlt:\n{text}"
pruefe("Partner-403 wird gemeldet â€” einmal, mit Ursache", t_403_meldung)

def t_mesh_ok_false():
    t = MeshtasticTransport("http://127.0.0.1:8080/signaling.php")
    t._verfuegbar = True
    klasse = types.SimpleNamespace(status=200, read=lambda: b'{"ok": false}',
                                   __enter__=lambda s: s, __exit__=lambda *a: None)
    with mock.patch("transport.meshtastic_transport.urllib.request.urlopen",
                    lambda *a, **k: klasse):
        n = OWLPNachricht(kategorie="chat", kanal="meshtastic", absender="a", inhalt="b")
        assert t.senden(n) is False
pruefe("LoRa-Transport: ok:false gilt als NICHT gesendet", t_mesh_ok_false)


print("\n--- Der LoRa-Transport stiehlt die Ausgangsschlange nicht mehr ---")

def t_kein_diebstahl():
    t = MeshtasticTransport("http://127.0.0.1:8080/signaling.php")
    empfangen = []
    t.bei_empfang(empfangen.append)
    t._aktiv = True
    gerufen = []
    def fake_get(url):
        gerufen.append(url)
        t._aktiv = False
        return '{"ok": true, "nachrichten": [{"from":"x","text":"raus"}]}'
    with mock.patch.object(t, "_http_get", fake_get), \
         mock.patch("transport.meshtastic_transport.time.sleep", lambda s: None):
        t._poll_schleife()
    assert not empfangen, "eigene Ausgangsnachrichten duerfen nicht als Empfang gelten"
    assert all("bruecke_raus" not in u for u in gerufen), \
        f"die Ausgangsschlange darf nicht mehr geleert werden: {gerufen}"
pruefe("_poll_schleife leert bruecke_raus nicht mehr", t_kein_diebstahl)


print("\n--- Store-and-Forward-Puffer ---")

def t_puffer_alt():
    pfad = os.path.join(tempfile.mkdtemp(), "sf.json")
    # Ein Eintrag im ALTEN Format ('typ'), einer im neuen, einer kaputt
    with open(pfad, "w", encoding="utf-8") as f:
        json.dump([
            {"typ": "chat", "kanal": "notfall", "absender": "alt", "inhalt": "A"},
            {"kategorie": "chat", "kanal": "general", "absender": "neu", "inhalt": "B"},
            "kein dict",
        ], f)
    r = TransportRouter(sf_pfad=pfad)
    inhalte = sorted(m.inhalt for m in r._puffer)
    assert inhalte == ["A", "B"], f"erwartet A und B, bekam {inhalte}"
    alt = [m for m in r._puffer if m.absender == "alt"][0]
    assert alt.kategorie == "chat", alt.kategorie
pruefe("alter Feldname 'typ' laedt weiter; ein kaputter Eintrag kippt nicht den Rest", t_puffer_alt)


print(f"\n{ok} bestanden, {fail} fehlgeschlagen")
sys.exit(1 if fail else 0)
