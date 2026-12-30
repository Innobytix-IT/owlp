// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Manuel Person, InnoBytix-IT
/**
 * OWLP Chat-Fenster — dockt an IlijaNetwork (network.js) an.
 * Keine Abhängigkeiten, kein Build-Schritt — passend zur Philosophie
 * des restlichen Projekts.
 *
 * Einbindung:
 *   <div id="owlp-chat"></div>
 *   <script type="module">
 *     import IlijaNetwork from './network.js';
 *     import { mountChatWidget } from './owlp-chat-widget.js';
 *     mountChatWidget('#owlp-chat', IlijaNetwork);
 *   </script>
 */

const STYLES = `
.owlp-chat {
  --bg-deep: #1B1916;
  --bg-panel: #24211C;
  --bg-panel-2: #2C2820;
  --ink: #ECE4D3;
  --ink-muted: #93897A;
  --hairline: #3A3529;
  --signal: #C68A42;
  --signal-dim: #7A5A32;
  --alert: #C1442A;
  --alert-dim: #6E2A1C;
  --relay: #4A90A4;
  --relay-dim: #2E5964;
  --synth: #8A7CA8;
  --synth-dim: #564A6B;
  font-family: 'IBM Plex Sans', system-ui, sans-serif;
  color: var(--ink);
  background: var(--bg-deep);
  border: 1px solid var(--hairline);
  border-radius: 6px;
  width: 380px;
  max-width: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.owlp-chat * { box-sizing: border-box; }
.owlp-chat__mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; }

.owlp-chat__header {
  padding: 10px 12px;
  background: var(--bg-panel);
  border-bottom: 1px solid var(--hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.owlp-chat__title {
  font-size: 13px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--ink-muted);
}
.owlp-chat__status {
  font-size: 11px;
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--ink-muted);
}
.owlp-chat__dot {
  width: 6px; height: 6px; border-radius: 50%;
  background: var(--signal-dim);
}
.owlp-chat__dot--live { background: var(--signal); }
@media (prefers-reduced-motion: no-preference) {
  .owlp-chat__dot--pulse { animation: owlp-pulse 1.6s ease-in-out infinite; }
}
@keyframes owlp-pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.35; } }

.owlp-chat__dial {
  display: flex;
  border-bottom: 1px solid var(--hairline);
  background: var(--bg-panel);
  /* Die Zahl der Reiter steht nicht fest: ensureTab() legt fuer jeden
     Meshtastic-Unterkanal einen an, der Verkehr bringt. Im Livetest am
     04.08.2026 waren es ueber echten MQTT-Verkehr binnen Minuten sieben —
     Allgemein, Notfall, Meshtastic, KI, LongFast, PKI, ShortFast — und die
     Leiste quetschte sie zusammen, bis die Beschriftung abgeschnitten war.
     Mit vier festen Reitern faellt das nie auf. */
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: thin;
  scrollbar-color: var(--hairline) transparent;
}
/* Schmale, unaufdringliche Leiste — sie soll zeigen, dass es weitergeht,
   ohne die Gestaltung zu stoeren. */
.owlp-chat__dial::-webkit-scrollbar { height: 3px; }
.owlp-chat__dial::-webkit-scrollbar-track { background: transparent; }
.owlp-chat__dial::-webkit-scrollbar-thumb {
  background: var(--hairline);
  border-radius: 2px;
}
.owlp-chat__dial-pos {
  /* 1 0 auto statt 1: waechst, wenn Platz ist (vier Reiter fuellen die
     Breite wie bisher), schrumpft aber NIE unter die eigene Beschriftung.
     Passt nicht mehr alles, scrollt die Leiste — statt unlesbar zu werden. */
  flex: 1 0 auto;
  white-space: nowrap;
  padding: 8px 10px;
  text-align: center;
  font-size: 11px;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--ink-muted);
  background: none;
  border: none;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  font-family: inherit;
}
.owlp-chat__dial-pos:hover { color: var(--ink); }
.owlp-chat__dial-pos--active[data-ch="general"] {
  color: var(--signal); border-bottom-color: var(--signal);
}
.owlp-chat__dial-pos--active[data-ch="notfall"] {
  color: var(--alert); border-bottom-color: var(--alert);
}
.owlp-chat__dial-pos--active[data-ch="meshtastic"] {
  color: var(--relay); border-bottom-color: var(--relay);
}
.owlp-chat__dial-pos--active[data-ch="ki"] {
  color: var(--synth); border-bottom-color: var(--synth);
}
.owlp-chat__nickname {
  display: flex; align-items: center; gap: 6px;
  padding: 5px 10px; background: var(--bg-panel);
  border-bottom: 1px solid var(--hairline);
}
.owlp-chat__nickname-label { font-size: 10px; color: var(--ink-muted); white-space: nowrap; }
/* Die eigene Knoten-ID. Zurueckhaltend gehalten — sie ist zum Nachschlagen
   da, nicht zum Anstarren. Auswaehlbar, damit man sie kopieren und jemandem
   durchgeben kann; das ist ihr einziger Zweck. */
.owlp-chat__eigene-id {
  font-size: 10px;
  color: var(--ink-muted);
  white-space: nowrap;
  padding: 1px 5px;
  border: 1px solid var(--hairline);
  border-radius: 3px;
  user-select: all;
  cursor: text;
}
.owlp-chat__nickname-input {
  flex: 1; background: transparent; border: none;
  color: var(--ink); font-size: 12px; font-family: 'IBM Plex Mono', monospace;
  outline: none; min-width: 0;
}
.owlp-chat__nickname-input::placeholder { color: var(--ink-muted); }
.owlp-chat__lora-counter {
  font-size: 10px;
  font-family: 'IBM Plex Mono', monospace;
  color: var(--ink-muted);
  padding: 0 8px 0 0;
  white-space: nowrap;
  transition: color 0.2s;
}
.owlp-chat__lora-counter--warn { color: #C68A42; }
.owlp-chat__lora-counter--over { color: #C1442A; }
.owlp-chat__peer-nick { color: var(--ink); font-size: 11px; }

.owlp-chat__helper {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  font-size: 11px;
  color: var(--ink-muted);
  border-bottom: 1px solid var(--hairline);
  background: var(--bg-panel);
  cursor: pointer;
}
.owlp-chat__helper input { margin: 0; accent-color: var(--relay); cursor: pointer; }
.owlp-chat__helper:has(input:checked) { color: var(--relay); }
.owlp-chat__ki-warning {
  font-size: 10px;
  color: #C68A42;
  padding: 4px 12px 6px;
  border-bottom: 1px solid var(--hairline);
  background: var(--bg-panel);
  line-height: 1.4;
}

.owlp-chat__log {
  flex: 1;
  min-height: 220px;
  max-height: 340px;
  overflow-y: auto;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
  line-height: 1.5;
}
.owlp-chat__log:focus { outline: 2px solid var(--signal); outline-offset: -2px; }
.owlp-chat__msg-meta {
  font-size: 10px;
  color: var(--ink-muted);
  display: flex;
  gap: 6px;
  margin-bottom: 2px;
}
.owlp-chat__msg-meta--notfall { color: var(--alert); }
.owlp-chat__msg-meta--meshtastic { color: var(--relay); }
.owlp-chat__msg-meta--ki { color: var(--synth); }
.owlp-chat__ki-hint {
  font-size: 10px;
  color: var(--synth);
  opacity: 0.75;
  padding: 2px 0 6px 0;
  display: flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  user-select: none;
}
.owlp-chat__ki-hint:hover { opacity: 1; }
.owlp-chat__msg-text { color: var(--ink); word-break: break-word; white-space: pre-wrap; }
/* Nicht zugestellt: Die Nachricht bleibt lesbar, sieht aber anders aus als
   eine angekommene. Das Abzeichen allein waere zu leicht zu uebersehen. */
.owlp-chat__msg-text--blass { opacity: 0.55; }
.owlp-chat__unzustellbar {
  color: var(--alert); font-weight: 600; margin-left: 6px;
  border: 1px solid var(--alert); border-radius: 4px; padding: 0 5px;
  font-size: 10px; letter-spacing: 0.2px;
}
.owlp-chat__empty { color: var(--ink-muted); font-size: 12px; padding: 8px 0; }

/* Suchzeile ueber der Knotenliste — erscheint erst ab mehreren Knoten,
   damit sie im Normalfall (2-3 Nachbarn) keinen Platz wegnimmt. */
.owlp-chat__peer-search {
  display: none;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-top: 1px solid var(--hairline);
}
.owlp-chat__peer-search--on { display: flex; }
.owlp-chat__peer-search input {
  flex: 1;
  min-width: 0;
  background: var(--bg-panel);
  border: 1px solid var(--hairline);
  border-radius: 4px;
  padding: 3px 7px;
  color: var(--ink);
  font-size: 11px;
  font-family: inherit;
}
.owlp-chat__peer-search input::placeholder { color: var(--ink-muted); }
.owlp-chat__peer-search input:focus {
  outline: none;
  border-color: var(--signal);
}
.owlp-chat__peer-count {
  font-size: 10px;
  color: var(--ink-muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.owlp-chat__peers {
  border-top: 1px solid var(--hairline);
  max-height: 160px;
  overflow-y: auto;
  font-size: 12px;
}
/* Suche aktiv: mehr Platz, damit Treffer nicht in einem 4-Zeilen-Fenster
   verschwinden. */
.owlp-chat__peers--searching { max-height: 240px; }
.owlp-chat__peers-empty {
  padding: 8px 12px;
  color: var(--ink-muted);
  font-size: 11px;
}
.owlp-chat__peer {
  padding: 5px 12px;
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  border-bottom: 1px solid var(--bg-panel);
}
.owlp-chat__peer:hover { background: var(--bg-panel); }
.owlp-chat__peer--target { background: var(--bg-panel-2); }
.owlp-chat__peer-id { color: var(--ink-muted); }
/* Nachricht ohne Signatur — Herkunft nicht überprüfbar. Zurückhaltend
   gestaltet: Es ist kein Angriff, nur ein älterer Knoten. Gefälschtes
   kommt hier gar nicht erst an, das verwirft network.js vorher. */
.owlp-chat__unsigniert {
  font-size: 9px;
  padding: 0 4px;
  margin-left: 4px;
  border: 1px solid var(--hairline);
  border-radius: 3px;
  color: var(--ink-muted);
  cursor: help;
}
.owlp-chat__lora-badge {
  font-size: 9px;
  padding: 0 4px;
  margin-left: 4px;
  border: 1px solid rgba(99, 155, 210, 0.4);
  border-radius: 3px;
  color: #639BD2;
  cursor: default;
  letter-spacing: 0.02em;
}
/* PSK-gesicherter Kanal — Meshtastic-Verschlüsselung bestätigt */
.owlp-chat__lora-badge--psk {
  border-color: rgba(91, 160, 91, 0.45);
  color: #5BA05B;
}
/* Verschlüsselt, aber PSK fehlt oder falsch */
.owlp-chat__lora-badge--err {
  border-color: rgba(198, 138, 66, 0.45);
  color: #C68A42;
}
.owlp-chat__peer-badge {
  font-size: 9px;
  padding: 1px 5px;
  border-radius: 3px;
  background: var(--signal-dim);
  color: var(--ink);
}

.owlp-chat__form {
  display: flex;
  border-top: 1px solid var(--hairline);
  background: var(--bg-panel);
}
.owlp-chat__input {
  flex: 1;
  background: transparent;
  border: none;
  color: var(--ink);
  padding: 10px 12px;
  font-size: 13px;
  font-family: inherit;
}
.owlp-chat__input:focus { outline: none; }
.owlp-chat__input::placeholder { color: var(--ink-muted); }
.owlp-chat__send {
  background: none;
  border: none;
  border-left: 1px solid var(--hairline);
  color: var(--signal);
  padding: 0 16px;
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  cursor: pointer;
  font-family: inherit;
}
.owlp-chat__send:hover { background: var(--bg-panel-2); }
.owlp-chat__send:disabled { color: var(--ink-muted); cursor: not-allowed; }
.owlp-chat[data-armed="notfall"] .owlp-chat__send { color: var(--alert); }

@media (max-width: 640px) {
  .owlp-chat {
    width: 100%;
    border-radius: 0;
    border-left: none;
    border-right: none;
  }
  /* HANDY-TASTATUR: vh schrumpft NICHT, wenn die Tastatur aufgeht — das
     Protokollfenster bliebe 55 % bildschirmhoch und schoebe das
     Eingabefeld dahinter. Mit dvh schrumpft es mit, und man sieht beim
     Tippen weiterhin, was man schreibt. vh bleibt als Rueckfall darueber. */
  .owlp-chat__log {
    min-height: 40vh;
    max-height: 55vh;
    min-height: 28dvh;
    max-height: 42dvh;
    font-size: 15px;
  }
  /* Sehr flach (Tastatur offen, Querformat): Protokoll weiter zurueckstufen,
     damit Eingabe und Senden-Knopf auf jeden Fall sichtbar bleiben. */
  @media (max-height: 460px) {
    .owlp-chat__log { min-height: 18dvh; max-height: 30dvh; }
  }
  .owlp-chat__dial-pos {
    padding: 12px 4px;
    font-size: 12px;
  }
  .owlp-chat__input {
    font-size: 16px; /* verhindert Auto-Zoom auf iOS */
    padding: 14px 12px;
  }
  .owlp-chat__send {
    padding: 0 20px;
    font-size: 13px;
    min-height: 48px;
  }
  .owlp-chat__msg-text { font-size: 15px; }
  .owlp-chat__peers { max-height: 120px; }
}
`;

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
}

function shortId(id) {
    if (!id) return '???';
    return id.replace(/^node-/, '').slice(0, 8);
}

export function mountChatWidget(selector, network, opts = {}) {
    const host = typeof selector === 'string' ? document.querySelector(selector) : selector;
    if (!host) throw new Error(`owlp-chat: Ziel-Element "${selector}" nicht gefunden`);

    if (!document.getElementById('owlp-chat-styles')) {
        const styleTag = document.createElement('style');
        styleTag.id = 'owlp-chat-styles';
        styleTag.textContent = STYLES;
        document.head.appendChild(styleTag);
    }

    host.innerHTML = `
      <div class="owlp-chat" data-armed="general">
        <div class="owlp-chat__header">
          <span class="owlp-chat__title">Mesh-Funk</span>
          <span class="owlp-chat__status owlp-chat__mono">
            <span class="owlp-chat__dot" data-role="dot"></span>
            <span data-role="peercount">0 verbunden</span>
          </span>
        </div>
        <div class="owlp-chat__dial" role="tablist" aria-label="Kanal wählen">
          <button class="owlp-chat__dial-pos owlp-chat__dial-pos--active" data-ch="general" role="tab" aria-selected="true">Allgemein</button>
          <button class="owlp-chat__dial-pos" data-ch="notfall" role="tab" aria-selected="false">Notfall</button>
          <button class="owlp-chat__dial-pos" data-ch="meshtastic" role="tab" aria-selected="false">Meshtastic</button>
          <button class="owlp-chat__dial-pos" data-ch="ki" role="tab" aria-selected="false">KI</button>
        </div>
        <div class="owlp-chat__nickname">
          <span class="owlp-chat__nickname-label">Name:</span>
          <input class="owlp-chat__nickname-input" type="text" maxlength="20"
                 placeholder="Anonym" data-role="nickname-input" autocomplete="off" />
          <!-- Die EIGENE Knoten-ID. Jeder Nachbar wird in der Liste unten mit
               seiner ID gezeigt, die eigene stand nirgends — man konnte sie
               niemandem nennen. Genau das braucht man aber, um sich im Netz
               zu verabreden ("schick es an 3edf2b29") oder um zu erkennen,
               welcher der Knoten in der Liste man selbst ist. -->
          <span class="owlp-chat__eigene-id owlp-chat__mono" data-role="eigene-id"
                title="Deine Knoten-ID — zum Anklicken und Weitergeben"></span>
        </div>
        <label class="owlp-chat__helper" data-role="helper-row">
          <input type="checkbox" data-role="helper-toggle" />
          <span>Fragen automatisch beantworten</span>
        </label>
        <div class="owlp-chat__ki-warning" data-role="ki-warning" style="display:none">
          ⚠️ Kleine Modelle halluzinieren — Antworten nicht für Notfallfragen geeignet. Nur mit RAG zuverlässig.
        </div>
        <div class="owlp-chat__log" role="log" aria-live="polite" tabindex="0" data-role="log">
          <p class="owlp-chat__empty">Noch keine Nachrichten auf diesem Kanal.</p>
        </div>
        <div class="owlp-chat__peer-search" data-role="peer-search">
          <input type="text" maxlength="40" placeholder="Knoten suchen — Name oder ID"
                 data-role="peer-filter" autocomplete="off" />
          <span class="owlp-chat__peer-count" data-role="peer-count"></span>
        </div>
        <div class="owlp-chat__peers" data-role="peers"></div>
        <form class="owlp-chat__form" data-role="form">
          <input class="owlp-chat__input owlp-chat__mono" type="text" maxlength="2000"
                 placeholder="Nachricht an Allgemein…" data-role="input" autocomplete="off" />
          <span class="owlp-chat__lora-counter" data-role="lora-counter" style="display:none"></span>
          <button class="owlp-chat__send" type="submit" data-role="send">Senden</button>
        </form>
      </div>
    `;

    const el = {
        root: host.querySelector('.owlp-chat'),
        dot: host.querySelector('[data-role="dot"]'),
        peercount: host.querySelector('[data-role="peercount"]'),
        log: host.querySelector('[data-role="log"]'),
        peers: host.querySelector('[data-role="peers"]'),
        peerSearch: host.querySelector('[data-role="peer-search"]'),
        peerFilter: host.querySelector('[data-role="peer-filter"]'),
        peerCount: host.querySelector('[data-role="peer-count"]'),
        form: host.querySelector('[data-role="form"]'),
        input: host.querySelector('[data-role="input"]'),
        send: host.querySelector('[data-role="send"]'),
        loraCounter: host.querySelector('[data-role="lora-counter"]'),
        helperToggle: host.querySelector('[data-role="helper-toggle"]'),
        nicknameInput: host.querySelector('[data-role="nickname-input"]'),
        eigeneId: host.querySelector('[data-role="eigene-id"]'),
        dial: host.querySelector('.owlp-chat__dial'),
        kiWarning: host.querySelector('[data-role="ki-warning"]'),
    };

    let meshHelpEnabled = false;

    // Nickname: aus localStorage laden, anzeigen, bei Aenderung sofort speichern
    if (el.nicknameInput) {
        const saved = localStorage.getItem('ilija_nickname') || '';
        el.nicknameInput.value = saved;
        // Entprellt: setNickname meldet den Namen an alle Peers und an den
        // Signaling-Server. Ungebremst am input-Event wuerde jeder einzelne
        // Tastendruck eine Broadcast- und HTTP-Runde ausloesen.
        let nickTimer = null;
        // Zuletzt ans Netz gemeldeter Stand. Ohne diesen Vergleich wuerde
        // ein blur ohne jede Eingabe den (moeglicherweise veralteten)
        // Feldinhalt erneut senden und damit einen Namen ueberschreiben,
        // der zwischenzeitlich anderswo gesetzt wurde.
        let lastPushed = saved;
        const pushNick = () => {
            const name = el.nicknameInput.value.trim().slice(0, 20);
            if (name === lastPushed) return;
            lastPushed = name;
            if (typeof network.setNickname === 'function') network.setNickname(name);
        };
        el.nicknameInput.addEventListener('input', () => {
            clearTimeout(nickTimer);
            nickTimer = setTimeout(pushNick, 600);
        });
        // Beim Verlassen des Feldes bzw. Enter sofort uebernehmen, damit der
        // Name nicht erst nach der Wartezeit im Netz auftaucht.
        el.nicknameInput.addEventListener('blur', () => {
            clearTimeout(nickTimer); pushNick();
        });
        el.nicknameInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { clearTimeout(nickTimer); pushNick(); el.nicknameInput.blur(); }
        });
        // Wird der Name anderswo geaendert, Feld und Vergleichswert
        // nachziehen — sonst zeigt das Widget dauerhaft einen anderen
        // Namen an als den, unter dem der Knoten im Netz auftritt.
        setInterval(() => {
            if (document.activeElement === el.nicknameInput) return;  // nicht beim Tippen
            const current = (network.getStats?.().my_nickname) || '';
            if (current !== lastPushed) {
                lastPushed = current;
                el.nicknameInput.value = current;
            }
        }, 2000);
    }
    // Knotensuche: filtert die Liste nach Name oder ID.
    if (el.peerFilter) {
        el.peerFilter.addEventListener('input', () => {
            peerFilterText = el.peerFilter.value.trim();
            renderPeers();
        });
        // Escape leert das Feld — schneller als markieren und loeschen.
        el.peerFilter.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && el.peerFilter.value !== '') {
                e.stopPropagation();
                el.peerFilter.value = '';
                peerFilterText = '';
                renderPeers();
            }
        });
    }

    if (el.kiWarning) {
        el.kiWarning.textContent = opts.ragAktiv
            ? '✅ Pi-KI mit Wikipedia-RAG aktiv — Antworten aus verifizierten Quellen.'
            : '⚠️ Kleine Modelle halluzinieren — Antworten nicht für Notfallfragen geeignet. Nur mit RAG zuverlässig.';
        el.kiWarning.style.color = opts.ragAktiv ? '#4caf50' : '#C68A42';
    }
    el.helperToggle.addEventListener('change', () => {
        meshHelpEnabled = el.helperToggle.checked;
        if (el.kiWarning) el.kiWarning.style.display = meshHelpEnabled ? "block" : "none";
    });

    // Freiwilliger Meshtastic-Antwort-Helfer (§13.8-Geist: KI-Antworten
    // sind klar gekennzeichnet, nie als Mensch getarnt).
    //
    // WICHTIGER HINWEIS: `network.onComputeRequest` erwartet laut dem
    // Rest des Systems ein Task-Objekt — ich habe hier `.prompt` gewählt,
    // weil das die in translate.js/meshtastic_bridge.py verwendete Form
    // ist. Falls die tatsächliche onComputeRequest-Funktion in deiner
    // index.html ein anderes Feld erwartet (z.B. `.messages` wie in
    // widget.js), muss NUR die eine Zeile unten angepasst werden.
    const KI_CHANNEL = 'ki';

    // Maximale Bytes fuer eine Meshtastic-Rueckantwort (228 - Absender-Prefix)
    const LORA_ANTWORT_MAX = 180;

    function loraKuerzen(text) {
        const enc = new TextEncoder().encode(text);
        if (enc.length <= LORA_ANTWORT_MAX) return text;
        return new TextDecoder().decode(enc.slice(0, LORA_ANTWORT_MAX - 3)) + '\u2026';
    }

    async function handleMeshHelp(msg, originChannel) {
        if (typeof network.onComputeRequest !== 'function') return;
        const istMeshtastic = originChannel.startsWith(MESH_PREFIX);
        const istKiKanal    = originChannel === KI_CHANNEL;
        try {
            let prompt;
            if (istMeshtastic) {
                // Meshtastic-Nutzer bekommt eine kurze Direktantwort —
                // er hat keinen KI-Kanal und liest auf einem LoRa-Geraet.
                // Prompt zwingt das Modell zur Kuerze (160 Zeichen Ziel).
                prompt = `Beantworte die folgende Frage in maximal 160 Zeichen. ` +
                         `Nur die wichtigste Information, kein Drumherum, kein Grusswort.\n` +
                         `Frage: ${msg.text}`;
            } else if (istKiKanal) {
                // Direkte Frage im KI-Kanal — ausfuehrliche Antwort, bleibt im KI-Kanal
                prompt = msg.text;
            } else {
                prompt = msg.text;
            }

            const answer = await network.onComputeRequest({ prompt });
            if (!answer) return;
            const myShort = shortId(network.getStats?.()?.my_id);

            if (istMeshtastic) {
                // ── Meshtastic-Weg: Direktnachricht zurueck ans Geraet ──────
                // Absender-ID ist die virtuelle Peer-ID ("node-mt-xxxxxxxx")
                // oder die sender_name-Kennung — wir senden direkt dorthin.
                const gekuerzt = loraKuerzen(answer);
                const senderId = msg.from;  // virtuelle OWLP-Peer-ID des Meshtastic-Geraets

                if (senderId && typeof network.sendChatDirect === 'function') {
                    network.sendChatDirect(senderId,
                        `[KI] ${gekuerzt}`);
                } else {
                    // Fallback: als Broadcast auf demselben Kanal antworten
                    network.broadcastChat(`[KI] ${gekuerzt}`,
                        originChannel, `[KI] ${myShort}`);
                }

                // Hinweis im Meshtastic-Kanal fuer Browser-Beobachter
                // (Meshtastic-Nutzer selbst sieht diesen Kanal nicht —
                //  er bekommt die Antwort als Direktnachricht auf sein Geraet)
                if (!history[originChannel]) history[originChannel] = [];
                history[originChannel].push({
                    from: '__ki_hint__', senderName: null,
                    text: '\ud83d\udca1 KI hat geantwortet \u2192 Direktnachricht ans Meshtastic-Ger\u00e4t',
                    timestamp: Date.now(), isKiHint: true,
                });
                if (channel === originChannel && !dmTarget) renderLog();

            } else if (istKiKanal) {
                // ── Direkte Frage im KI-Kanal — Antwort bleibt dort ─────────
                // Kein Fragebezug-Header noetig, kein Hinweis auf anderen Kanal —
                // der Nutzer ist schon im richtigen Kanal und sieht beides direkt.
                network.broadcastChat(answer, KI_CHANNEL, `[KI] ${myShort}`);

            } else {
                // ── Browser-Weg: Frage aus anderem Kanal → Antwort in KI-Kanal
                const asker = msg.sender_name || shortId(msg.from);
                const shortQ = msg.text.length > 80
                    ? msg.text.slice(0, 80) + '\u2026' : msg.text;
                const framed =
                    `\u2935 ${asker} in ${originChannel}: \u201e${shortQ}\u201c\n\n${answer}`;
                network.broadcastChat(framed, KI_CHANNEL, `[KI] ${myShort}`);

                // Hinweis im Ursprungskanal \u2014 als Broadcast, damit alle Peers ihn sehen
                network.broadcastChat('\ud83d\udca1 KI hat geantwortet \u2192 KI-Kanal', originChannel, '[KI-HINT]');

                // KI-Tab aufleuchten
                if (channel !== KI_CHANNEL) {
                    el.dot.classList.add('owlp-chat__dot--pulse');
                    const kiBtn = host.querySelector(
                        '.owlp-chat__dial-pos[data-ch="ki"]');
                    if (kiBtn) kiBtn.style.color = 'var(--synth)';
                }
            }
        } catch (e) { /* kein Modell geladen */ }
    }

    let channel = 'general';
    let dmTarget = null;               // peerId oder null = Kanal-Broadcast
    const history = { general: [], notfall: [], meshtastic: [], ki: [] };
    const dmThreads = new Map();       // peerId -> [messages] — getrennt von Broadcast-Logs

    // ── Verlauf, lokal und auf Zeit ────────────────────────────────────────
    //
    // WARUM ES IHN GIBT
    // Bis 31.08.2026 lag der Verlauf nur im Arbeitsspeicher. Ein Neuladen der
    // Seite loeschte alles — und weil jedes Fenster nur zeigt, was es selbst
    // empfangen hat, standen zwei Geraete nebeneinander mit verschiedenen
    // Verlaeufen da. Das sah nach Verlust aus, wo keiner war.
    //
    // WARUM ER STRENG LOKAL BLEIBT
    // Ueber dieses Widget haengen auch Meshtastic-Geraete am Netz, und ein
    // LoRa-Knoten hat keinen Browser-Speicher — er hat ueberhaupt keinen.
    // Der Verlauf darf deshalb NIE Teil des Protokolls werden: kein Knoten
    // fragt einen anderen nach Verlauf, keiner setzt voraus, dass die
    // Gegenseite etwas aufbewahrt. Er ist eine reine Bequemlichkeit dieses
    // einen Browsers.
    //
    // Umgekehrt macht genau das ihn wichtiger: In der Kette
    // Funkgeraet -> Bruecke -> Browser ist der Browser die EINZIGE Stelle mit
    // Gedaechtnis. Was er nicht aufhebt, ist endgueltig weg.
    //
    // WAS BEIM WIEDERHERSTELLEN NICHT VERLOREN GEHEN DARF
    // Die Kennzeichen `schmalband`, `unsigniert`, `psk_ok` und `psk_fehler`
    // werden mitgespeichert und mitgeladen. Ohne sie saehe eine
    // wiederhergestellte Funknachricht aus wie eine signierte — das ist Bug 7
    // an einer neuen Stelle: Die Pruefung lief korrekt, und die Anzeige wirft
    // ihr Ergebnis weg. Ueber Funk kann niemand signieren (eine Signatur
    // waere 192 von 228 Bytes), also MUSS der Vermerk das Neuladen ueberleben.
    //
    // Ebenso `nicht_zugestellt`: Die Anzeige leitet das sonst aus
    // network.istUnzustellbar() ab, und dieser Speicher ist nach einem
    // Neuladen leer. Eine nie angekommene Nachricht saehe danach aus wie eine
    // zugestellte — die gefaehrliche Richtung.
    const VERLAUF_SPEICHER  = 'owlp_verlauf_v1';
    const VERLAUF_JE_KANAL  = 200;                 // aelteste fallen raus
    const VERLAUF_TTL_MS    = 24 * 3600 * 1000;    // "temporaer": nach einem Tag weg
    let   verlaufTimer      = null;

    /** Nur die Felder, die die Anzeige braucht — nichts darueber hinaus. */
    function verlaufEintragKlein(m) {
        const k = {
            from: m.from, text: m.text, timestamp: m.timestamp,
        };
        if (m.senderName)        k.senderName = m.senderName;
        if (m.msg_id)            k.msg_id     = m.msg_id;
        if (m.unsigniert)        k.unsigniert = true;
        if (m.schmalband)        k.schmalband = true;
        if (m.psk_ok)            k.psk_ok     = true;
        if (m.psk_fehler)        k.psk_fehler = true;
        if (m.isKiHint)          k.isKiHint   = true;
        // Das Urteil ueber die Zustellung einfrieren, solange es noch
        // abrufbar ist. Steht es nicht fest, wird nichts gespeichert — dann
        // zeigt die Anzeige spaeter auch nichts an.
        if (m.nicht_zugestellt === true) {
            k.nicht_zugestellt = true;
        } else if (m.msg_id && network.istUnzustellbar && network.istUnzustellbar(m.msg_id)) {
            k.nicht_zugestellt = true;
        }
        return k;
    }

    function verlaufSpeichern() {
        clearTimeout(verlaufTimer);
        verlaufTimer = setTimeout(() => {
            try {
                const kanaele = {};
                for (const [ch, liste] of Object.entries(history)) {
                    if (liste && liste.length) {
                        kanaele[ch] = liste.slice(-VERLAUF_JE_KANAL).map(verlaufEintragKlein);
                    }
                }
                const dm = {};
                for (const [id, liste] of dmThreads) {
                    if (liste && liste.length) {
                        dm[id] = liste.slice(-VERLAUF_JE_KANAL).map(verlaufEintragKlein);
                    }
                }
                localStorage.setItem(VERLAUF_SPEICHER, JSON.stringify({
                    gespeichert: Date.now(), kanaele, dm,
                }));
            } catch (e) {
                // Voller Speicher oder privater Modus: Der Verlauf ist eine
                // Bequemlichkeit, kein Dienst. Er darf nichts anderes stoeren.
                try { localStorage.removeItem(VERLAUF_SPEICHER); } catch (_) {}
            }
        }, 800);
    }

    function verlaufLaden() {
        let daten;
        try {
            const roh = localStorage.getItem(VERLAUF_SPEICHER);
            if (!roh) return;
            daten = JSON.parse(roh);
        } catch (e) { return; }
        if (!daten || typeof daten !== 'object') return;

        // Abgelaufen? Dann nicht anzeigen und wegraeumen.
        if (!daten.gespeichert || Date.now() - daten.gespeichert > VERLAUF_TTL_MS) {
            try { localStorage.removeItem(VERLAUF_SPEICHER); } catch (_) {}
            return;
        }

        let wiederhergestellt = 0;
        for (const [ch, liste] of Object.entries(daten.kanaele || {})) {
            if (!Array.isArray(liste)) continue;
            ensureTab(ch);                       // Meshtastic-Unterreiter neu anlegen
            if (!history[ch]) history[ch] = [];
            history[ch] = liste.concat(history[ch]).slice(-VERLAUF_JE_KANAL);
            wiederhergestellt += liste.length;
        }
        for (const [id, liste] of Object.entries(daten.dm || {})) {
            if (!Array.isArray(liste)) continue;
            const bisher = dmThreads.get(id) || [];
            dmThreads.set(id, liste.concat(bisher).slice(-VERLAUF_JE_KANAL));
            wiederhergestellt += liste.length;
        }
        if (wiederhergestellt) {
            console.log('[OWLP Chat] Verlauf wiederhergestellt:', wiederhergestellt, 'Nachricht(en).');
        }
    }

    /** Alles vergessen — Anzeige und Speicher. */
    function verlaufLoeschen() {
        for (const ch of Object.keys(history)) history[ch] = [];
        dmThreads.clear();
        try { localStorage.removeItem(VERLAUF_SPEICHER); } catch (_) {}
        clearTimeout(verlaufTimer);
        renderLog();
    }
    let knownPeers = [];

    function activeLog() {
        return dmTarget ? (dmThreads.get(dmTarget) || []) : history[channel];
    }

    function renderLog() {
        const msgs = activeLog();
        if (msgs.length === 0) {
            const empty = dmTarget ? 'Noch keine Direktnachrichten mit diesem Knoten.'
                                    : 'Noch keine Nachrichten auf diesem Kanal.';
            el.log.innerHTML = `<p class="owlp-chat__empty">${empty}</p>`;
            return;
        }
        el.log.innerHTML = msgs.map(m => {
            // KI-Hinweis-Zeile — anklickbar, wechselt direkt zum KI-Kanal
            if (m.isKiHint) {
                return `<div class="owlp-chat__ki-hint" data-goto-ki="1">${escapeHtml(m.text)}</div>`;
            }
            const metaClass = !dmTarget && channel === 'notfall' ? 'owlp-chat__msg-meta--notfall'
                              : !dmTarget && channel === 'meshtastic' ? 'owlp-chat__msg-meta--meshtastic'
                              : !dmTarget && channel === 'ki' ? 'owlp-chat__msg-meta--ki' : '';
            const peerNick = knownPeers.find(p => p.id === m.from)?.nickname || '';
            // Die Peer-ID immer mitzeigen, sobald ein Name da ist: Namen sind
            // frei waehlbar und nicht eindeutig, nur die ID identifiziert den
            // Absender. Vorher wurde bei gesetztem senderName ausschliesslich
            // der Name gezeigt — zwei Knoten mit gleichem Namen waren dann
            // nicht unterscheidbar.
            const nameOnly = m.senderName || peerNick;
            const warnung = m.schmalband
                ? (m.psk_ok
                    ? ' <span class="owlp-chat__lora-badge owlp-chat__lora-badge--psk" title="Schmalband-Nachricht — Kanal ist per PSK gesichert (Meshtastic-Verschlüsselung aktiv).">[LoRa 🔑]</span>'
                    : m.psk_fehler
                    ? ' <span class="owlp-chat__lora-badge owlp-chat__lora-badge--err" title="Schmalband-Nachricht — Kanal ist verschlüsselt, aber PSK fehlt oder stimmt nicht.">[LoRa ?]</span>'
                    : ' <span class="owlp-chat__lora-badge" title="Nachricht aus dem Schmalband-Netz (LoRa/Funk) — offener Kanal, keine Signatur möglich.">[LoRa]</span>')
                : m.unsigniert
                ? ' <span class="owlp-chat__unsigniert" title="Dieser Knoten hat die Nachricht nicht signiert — die Herkunft lässt sich nicht überprüfen.">ungeprüft</span>'
                : '';
            const who = (nameOnly
                ? escapeHtml(nameOnly)
                  + ' <span class="owlp-chat__peer-id">(' + escapeHtml(shortId(m.from)) + ')</span>'
                : escapeHtml(shortId(m.from))) + warnung;
            // Nur HH:MM zu zeigen war gefaehrlich: Eine Nachricht darf bis zu
            // POSTFACH_TTL (24 h) im Postfach liegen, und der Verlauf haelt
            // ebenfalls 24 h. "14:30" war damit nicht unterscheidbar von
            // "vor zwanzig Minuten" — bei "wir sind noch im Keller" ist das
            // der Unterschied zwischen einer Lage und einer Erinnerung.
            // Deshalb: heute nur die Uhrzeit, alles Aeltere mit Datum.
            const time = (function (ts) {
                const d = new Date(ts);
                if (isNaN(d.getTime())) return '--:--';
                const uhr = d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
                const heute = new Date();
                const gleicherTag = d.getFullYear() === heute.getFullYear()
                                 && d.getMonth()    === heute.getMonth()
                                 && d.getDate()     === heute.getDate();
                if (gleicherTag) return uhr;
                const gestern = new Date(heute);
                gestern.setDate(gestern.getDate() - 1);
                const istGestern = d.getFullYear() === gestern.getFullYear()
                                && d.getMonth()    === gestern.getMonth()
                                && d.getDate()     === gestern.getDate();
                return (istGestern ? 'gestern ' : d.toLocaleDateString('de-DE',
                        { day: '2-digit', month: '2-digit' }) + ' ') + uhr;
            })(m.timestamp);
            // Eigene Nachricht, die nirgends abgelegt werden konnte. Ohne
            // dieses Zeichen steht sie im Verlauf wie jede andere — der
            // Absender haelt sie fuer angekommen, und niemand hat sie.
            // Das laufende Urteil hat Vorrang; nach einem Neuladen ist der
            // Speicher von network leer, dann traegt das eingefrorene.
            const nichtZu = (m.msg_id && network.istUnzustellbar
                            && network.istUnzustellbar(m.msg_id))
                            || m.nicht_zugestellt === true;
            const zustellHinweis = nichtZu
                ? ' <span class="owlp-chat__unzustellbar" title="Kein Server und kein Peer hat diese Nachricht angenommen — sie ist NICHT angekommen. Erneut senden, sobald wieder Verbindung besteht.">nicht zugestellt</span>'
                : '';
            return `
              <div>
                <div class="owlp-chat__msg-meta owlp-chat__mono ${metaClass}">
                  <span>${who}</span><span>${time}${zustellHinweis}</span>
                </div>
                <div class="owlp-chat__msg-text${nichtZu ? ' owlp-chat__msg-text--blass' : ''}">${escapeHtml(m.text)}</div>
              </div>`;
        }).join('');
        el.log.scrollTop = el.log.scrollHeight;
    }

    // Ab wie vielen Knoten die Suchzeile eingeblendet wird. Darunter waere
    // sie nur Ballast — die Liste ist dann ohnehin komplett sichtbar.
    const PEER_SEARCH_AB = 6;
    let peerFilterText = '';

    function renderPeers() {
        const gesamt = knownPeers.length;

        // Suchzeile nur zeigen, wenn sie gebraucht wird (oder gerade benutzt
        // wird — sonst verschwaende sie mitten im Tippen, wenn der Filter
        // die Knotenzahl unter die Schwelle druecken wuerde).
        const sucheNoetig = gesamt >= PEER_SEARCH_AB || peerFilterText !== '';
        if (el.peerSearch) {
            el.peerSearch.classList.toggle('owlp-chat__peer-search--on', sucheNoetig);
        }
        el.peers.classList.toggle('owlp-chat__peers--searching', peerFilterText !== '');

        if (gesamt === 0) {
            el.peers.innerHTML = '';
            if (el.peerCount) el.peerCount.textContent = '';
            return;
        }

        // Name UND ID durchsuchbar: die ID ist das eigentliche
        // Identitaetsmerkmal, nach ihr muss man gezielt suchen koennen.
        const q = peerFilterText.toLowerCase();
        const treffer = q
            ? knownPeers.filter(p =>
                (p.nickname || '').toLowerCase().includes(q) ||
                p.id.toLowerCase().includes(q))
            : knownPeers;

        if (el.peerCount) {
            el.peerCount.textContent = q
                ? `${treffer.length} / ${gesamt}`
                : `${gesamt} Knoten`;
        }

        if (treffer.length === 0) {
            el.peers.innerHTML =
                '<div class="owlp-chat__peers-empty">Kein Knoten passt zu '
                + escapeHtml(peerFilterText) + '</div>';
            return;
        }

        el.peers.innerHTML = treffer.map(p => {
            const displayName = p.nickname
                ? `<span class="owlp-chat__peer-nick">${escapeHtml(p.nickname)}</span> <span class="owlp-chat__peer-id">(${escapeHtml(shortId(p.id))})</span>`
                : `<span class="owlp-chat__peer-id">${escapeHtml(shortId(p.id))}</span>`;
            return `
            <div class="owlp-chat__peer owlp-chat__mono ${p.id === dmTarget ? 'owlp-chat__peer--target' : ''}" data-peer="${escapeHtml(p.id)}" title="Peer-ID: ${escapeHtml(p.id)}">
              ${displayName}
              ${p.capabilities?.includes('compute') ? '<span class="owlp-chat__peer-badge">KI</span>' : ''}
            </div>`;
        }).join('');
    }

    const MESH_PREFIX = 'meshtastic';
    const LORA_MAX_BYTES = 228;  // Meshtastic-Hardlimit in UTF-8-Bytes

    // Bis August 2026 hiess der Notfall-Kanal auf dem Draht 'emergency',
    // waehrend Brücke und Stick bereits 'notfall' verwendeten — eine
    // Notfallmeldung fiel dadurch auf der LoRa-Strecke stillschweigend auf
    // den Allgemein-Kanal zurueck (KANAL_INDEX.get(kanal, 0) in
    // meshtastic_bridge.py). Kanonisch ist jetzt 'notfall'.
    //
    // Der alte Name wird beim Empfang weiter angenommen, damit ein Knoten
    // mit zwischengespeicherter alter Fassung nicht in einen zweiten,
    // unsichtbaren Notfall-Kanal sendet. Gesendet wird ausschliesslich der
    // neue Name. Diese Zeile darf erst weg, wenn keine alten Knoten mehr
    // laufen — im Zweifel stehen lassen: sie kostet nichts.
    const KANAL_ALIAS = { emergency: 'notfall' };

    function kanalNormalisieren(ch) {
        const roh = ch || 'general';
        return KANAL_ALIAS[roh] || roh;
    }

    // Anzeigename eines Kanals fuer den Eingabefeld-Platzhalter
    function channelLabel(ch) {
        if (ch === 'general') return 'Allgemein';
        if (ch === 'notfall') return 'Notfall';
        if (ch === KI_CHANNEL) return 'KI';
        if (ch.startsWith(MESH_PREFIX + ':')) return ch.slice(MESH_PREFIX.length + 1);
        if (ch === MESH_PREFIX) return 'Meshtastic/LoRa';
        return ch;
    }

    function byteLength(str) {
        return new TextEncoder().encode(str).length;
    }

    function updateLoraCounter() {
        const isMeshChannel = channel.startsWith(MESH_PREFIX);
        if (!isMeshChannel) {
            el.loraCounter.style.display = 'none';
            el.send.disabled = false;
            return;
        }
        const used = byteLength(el.input.value);
        const remaining = LORA_MAX_BYTES - used;
        el.loraCounter.style.display = 'inline';
        el.loraCounter.textContent = `${remaining}`;
        el.loraCounter.className = 'owlp-chat__lora-counter' +
            (remaining < 0 ? ' owlp-chat__lora-counter--over' :
             remaining < 40 ? ' owlp-chat__lora-counter--warn' : '');
        el.send.disabled = remaining < 0;
    }

    // Erstellt bei Bedarf einen neuen dynamischen Reiter fuer einen
    // noch unbekannten Meshtastic-Unterkanal (z.B. "meshtastic:Familie")
    function ensureTab(ch) {
        if (!ch.startsWith(MESH_PREFIX + ':')) return;  // nur Unterkanaele
        if (host.querySelector(`.owlp-chat__dial-pos[data-ch="${CSS.escape(ch)}"]`)) return;
        if (!history[ch]) history[ch] = [];
        const label = ch.slice(MESH_PREFIX.length + 1);  // "meshtastic:Familie" -> "Familie"
        const btn = document.createElement('button');
        btn.className = 'owlp-chat__dial-pos';
        btn.dataset.ch = ch;
        btn.setAttribute('role', 'tab');
        btn.setAttribute('aria-selected', 'false');
        btn.textContent = label;
        btn.addEventListener('click', () => setChannel(ch));
        el.dial.appendChild(btn);
    }

    /**
     * Schiebt einen Reiter in die Sicht, wenn die Leiste scrollt.
     *
     * Bewusst von Hand statt scrollIntoView(): Das wuerde auch die
     * uebergeordneten Elemente mitscrollen und im schlimmsten Fall die ganze
     * Seite verspringen lassen, waehrend jemand liest. Hier bewegt sich nur
     * die Reiterleiste, und nur so weit wie noetig.
     */
    function reiterInSicht(btn) {
        if (!btn || !el.dial || el.dial.scrollWidth <= el.dial.clientWidth) return;
        const links  = btn.offsetLeft;
        const rechts = links + btn.offsetWidth;
        if (links < el.dial.scrollLeft) {
            el.dial.scrollLeft = links;
        } else if (rechts > el.dial.scrollLeft + el.dial.clientWidth) {
            el.dial.scrollLeft = rechts - el.dial.clientWidth;
        }
    }

    function setChannel(ch) {
        channel = ch;
        dmTarget = null;
        el.root.dataset.armed = ch.startsWith(MESH_PREFIX) ? MESH_PREFIX : ch;
        host.querySelectorAll('.owlp-chat__dial-pos').forEach(btn => {
            const active = btn.dataset.ch === ch;
            btn.classList.toggle('owlp-chat__dial-pos--active', active);
            btn.setAttribute('aria-selected', String(active));
            // Nur beim Wechseln nachfuehren, nicht beim Anlegen neuer Reiter:
            // Ein Kanal, der gerade Verkehr bekommt, soll die Leiste nicht
            // unter dem Finger wegziehen.
            if (active) reiterInSicht(btn);
        });
        el.input.placeholder = ch === 'notfall' ? 'Notfallmeldung…'
                              : ch.startsWith(MESH_PREFIX) ? 'Nachricht Richtung Meshtastic/LoRa…'
                              : `Nachricht an ${channelLabel(ch)}…`;
        if (ch === 'notfall') el.dot.classList.remove('owlp-chat__dot--pulse');
        updateLoraCounter();
        renderLog();
        renderPeers();
    }

    host.querySelectorAll('.owlp-chat__dial-pos').forEach(btn => {
        btn.addEventListener('click', () => setChannel(btn.dataset.ch));
    });

    // Klick auf KI-Hinweis-Zeile wechselt direkt zum KI-Kanal
    el.log.addEventListener('click', (e) => {
        const hint = e.target.closest('[data-goto-ki]');
        if (hint) {
            setChannel(KI_CHANNEL);
            const kiBtn = host.querySelector('.owlp-chat__dial-pos[data-ch="ki"]');
            if (kiBtn) { kiBtn.style.color = ''; kiBtn.click(); }
        }
    });

    el.peers.addEventListener('click', (e) => {
        const row = e.target.closest('[data-peer]');
        if (!row) return;
        dmTarget = dmTarget === row.dataset.peer ? null : row.dataset.peer;
        el.input.placeholder = dmTarget
            ? `Direktnachricht an ${shortId(dmTarget)}…`
            : (channel === 'notfall' ? 'Notfallmeldung…'
               : channel.startsWith(MESH_PREFIX) ? 'Nachricht Richtung Meshtastic/LoRa…'
               : `Nachricht an ${channelLabel(channel)}…`);
        renderPeers();
        renderLog();
    });

    el.input.addEventListener('input', updateLoraCounter);

    el.form.addEventListener('submit', (e) => {
        e.preventDefault();
        const text = el.input.value.trim();
        if (!text) return;
        // Die msg_id mitschreiben: Nur damit laesst sich die eigene
        // Nachricht spaeter wiederfinden, wenn die Zustellung scheitert.
        if (dmTarget) {
            const mid = network.sendChatDirect(dmTarget, text);
            if (!dmThreads.has(dmTarget)) dmThreads.set(dmTarget, []);
            dmThreads.get(dmTarget).push({ from: 'ich', text, timestamp: Date.now(), msg_id: mid });
            verlaufSpeichern();
        } else {
            const mid = network.broadcastChat(text, channel);
            history[channel].push({ from: 'ich', text, timestamp: Date.now(), msg_id: mid });
            verlaufSpeichern();
        }
        el.input.value = '';
        renderLog();
    });

    // Scheitert eine eigene Nachricht endgueltig, sofort neu zeichnen —
    // sonst erschiene das Kennzeichen erst beim naechsten Anlass, und der
    // Absender saehe genau in dem Moment nichts, in dem es darauf ankommt.
    if (network.onUnzustellbar) {
        network.onUnzustellbar(() => renderLog());
    }

    network.onChat((peerId, msg) => {
        if (msg.type === 'chat_direct') {
            const from = msg.from || peerId;
            if (!dmThreads.has(from)) dmThreads.set(from, []);
            // Die Kennzeichnung gehoert hier genauso hin wie beim Broadcast
            // weiter unten — dieselben drei Felder, dieselbe Begruendung.
            //
            // Bis 06.08.2026 fehlten sie: Eine Direktnachricht wurde ohne
            // jedes Merkmal in den privaten Verlauf gelegt. Solange ueber
            // Funk keine Direktnachrichten hereinkamen, fiel das nicht auf.
            // Mit der Weiterleitung per [OWLP:kennung]-Praefix kommen sie —
            // und saehen sonst aus wie eine signierte Nachricht eines echten
            // Peers, obwohl ueber Funk niemand signieren kann (§3.1: eine
            // Signatur waere 192 der 228 Bytes). Genau die Verwechslung,
            // gegen die Bug 7 abgesichert wurde, nur an anderer Stelle:
            // Die Pruefung in network.js lief korrekt, die Anzeige warf ihr
            // Ergebnis weg. Ein privater Verlauf weckt hoehere Erwartungen
            // an Echtheit als ein Funkkanal — hier darf das Merkmal am
            // wenigsten fehlen.
            dmThreads.get(from).push({
                from, text: msg.text, timestamp: msg.timestamp || Date.now(),
                unsigniert:  msg.verifiziert === false && !msg.schmalband,
                schmalband:  msg.schmalband  === true,
                psk_ok:      msg.psk_ok      === true,
                psk_fehler:  msg.psk_fehler  === true,
            });
            verlaufSpeichern();
            if (dmTarget === from) renderLog();
            return;
        }
        const ch = kanalNormalisieren(msg.channel);
        ensureTab(ch);  // dynamischen Reiter anlegen falls noch nicht vorhanden
        if (!history[ch]) history[ch] = [];
        const isKiHint = msg.sender_name === '[KI-HINT]';
        history[ch].push({
            from: msg.from || peerId,
            senderName: msg.sender_name || null,
            text: msg.text,
            timestamp: msg.timestamp || Date.now(),
            // Gefaelschte Nachrichten kommen hier gar nicht mehr an — die
            // verwirft network.js. Uebrig bleiben geprueft (Signatur passt
            // zur Absender-ID) und ungeprueft (aelterer Knoten ohne
            // Schluessel). Der Unterschied gehoert sichtbar gemacht.
            unsigniert:  msg.verifiziert === false && !msg.schmalband,
            schmalband:  msg.schmalband  === true,
            psk_ok:      msg.psk_ok      === true,
            psk_fehler:  msg.psk_fehler  === true,
            ...(isKiHint ? { isKiHint: true } : {}),
        });
        verlaufSpeichern();
        if (!dmTarget && ch === channel) renderLog();
        const currentlyViewingNotfall = !dmTarget && channel === 'notfall';
        if (ch === 'notfall' && !currentlyViewingNotfall) {
            el.dot.classList.add('owlp-chat__dot--pulse');
        }
        // Neuer Meshtastic-Unterkanal der gerade nicht sichtbar ist -> Puls
        if (ch.startsWith(MESH_PREFIX + ':') && ch !== channel) {
            el.dot.classList.add('owlp-chat__dot--pulse');
        }

        // Freiwilliger Antwort-Helfer: auf "general" UND "meshtastic",
        // bewusst NICHT auf "notfall" — automatische, ungeprüfte
        // KI-Antworten haben in einer echten Notlage nichts zu suchen.
        // NIEMALS auf eine bereits KI-markierte Nachricht antworten —
        // sonst könnten sich zwei Helfer-Browser gegenseitig endlos
        // "Antworten" zuschieben.
        const alreadyAiTagged = (msg.sender_name || '').startsWith('[KI]');
        const helpableChannel = ch === 'general' || ch === 'meshtastic'
                                || ch === KI_CHANNEL
                                || ch.startsWith(MESH_PREFIX + ':');
        // Kurze Nachrichten ignorieren: Gruesse ("Hallo"), Bestaetigungen
        // ("OK", "Danke"), Geraete-Vorstellungen ("Ich bin ein S10") haben
        // typisch < 20 Zeichen. Echte Anfragen sind fast immer laenger
        // oder enthalten '?' — auch ohne Satzzeichen bei Zeitdruck.
        const istAnfrage = msg.text.length > 20 || msg.text.includes('?');
        if (meshHelpEnabled && helpableChannel && !alreadyAiTagged && istAnfrage) {
            handleMeshHelp(msg, ch);
        }
    });

    function pollStats() {
        try {
            const stats = network.getStats ? network.getStats() : null;
            if (!stats) return;
            knownPeers = stats.peers || [];
            const connected = stats.total_connected || 0;
            el.peercount.textContent = `${connected} verbunden`;
            el.dot.classList.toggle('owlp-chat__dot--live', connected > 0);
            // Eigene ID nachtragen, sobald sie feststeht. Sie kommt erst mit
            // dem Beitritt zum Netz, das Widget wird aber vorher gemountet
            // (earlyMount) — deshalb hier bei jedem Durchlauf und nicht einmalig
            // beim Aufbau.
            if (el.eigeneId) {
                el.eigeneId.textContent = stats.my_id ? shortId(stats.my_id) : '';
                el.eigeneId.title = stats.my_id
                    ? `Deine vollstaendige Knoten-ID: ${stats.my_id}`
                    : 'Noch keine ID — Netz nicht beigetreten';
            }
            renderPeers();
        } catch (e) { /* Netzwerk evtl. noch nicht beigetreten */ }
    }
    pollStats();
    setInterval(pollStats, 3000);

    // Erst jetzt laden: ensureTab() und renderLog() sind hier bekannt.
    verlaufLaden();
    renderLog();

    // Beim Schliessen des Tabs noch einmal sichern - der 800-ms-Aufschub
    // koennte sonst genau die letzte Nachricht verlieren.
    window.addEventListener('pagehide', () => {
        clearTimeout(verlaufTimer);
        try {
            const kanaele = {};
            for (const [ch, liste] of Object.entries(history)) {
                if (liste && liste.length) kanaele[ch] = liste.slice(-VERLAUF_JE_KANAL).map(verlaufEintragKlein);
            }
            const dm = {};
            for (const [id, liste] of dmThreads) {
                if (liste && liste.length) dm[id] = liste.slice(-VERLAUF_JE_KANAL).map(verlaufEintragKlein);
            }
            localStorage.setItem(VERLAUF_SPEICHER, JSON.stringify({ gespeichert: Date.now(), kanaele, dm }));
        } catch (e) { /* Verlauf ist Bequemlichkeit, kein Dienst */ }
    });

    return { setChannel, refresh: pollStats, verlaufLoeschen };
}
