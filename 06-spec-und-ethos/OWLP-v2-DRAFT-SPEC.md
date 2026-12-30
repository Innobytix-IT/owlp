# OWLP v2 — Native Node Specification (DRAFT)

**Open WebLLM Protocol, Profile 2: Browser-free, minimal-hardware AI mesh nodes.**

Status: Draft 0.4 · Protocol string: `owlp-2.0` · License: AGPL-3.0-or-later

*Draft 0.4 (2026-08-03/04) führt die beiden auseinandergelaufenen Fassungen
zusammen und korrigiert sieben Befunde aus der Durchsicht: `hops` im
Envelope (§3, §6.5), Lebensdauer des Seen-Cache (§6.2/6.3), Zeitlimit auch
für das Längenpräfix (§10.1), eindeutige kompakte `msg_id` (§A.4),
Notfall-Kanal heißt `notfall` (§13.4), selbstzertifizierende IDs (§13.5),
Genesis-Stick-Anhang als Anhang B. Neu: **§14 Extensions and Evolution** —
wie Erweiterungen entstehen, was Kompatibilität bricht, wer entscheidet.
Der Implementierungsstand steht in `ANHANG-F-IMPLEMENTIERUNGSSTAND.md`.*

---

## 1. Motivation

OWLP v1 (`owlp-1.0`) targets browsers: WebRTC DataChannels, WebLLM/WASM inference,
HTTP signaling. This works on modern consumer hardware but carries the full weight
of a browser engine (gigabytes of RAM, GPU drivers, a JS runtime).

OWLP v2 defines a **native profile** of the same logical protocol for:

- headless servers and single-board computers (Raspberry Pi class and below)
- old or repaired hardware without GPUs
- long-term-resilience scenarios where browsers are unavailable
- radio links (LoRa, packet radio) via an optional compact encoding

**Design rule #1: the entire specification must remain simple enough to print
on paper and re-implement from scratch.** This rules out binary wire formats,
complex crypto negotiation, and mandatory dependencies.

v1 and v2 nodes are intended to coexist in one mesh via gateway nodes (§9).

---

## 2. Wire Format

### 2.1 Framing (mandatory)

All messages travel over **TCP** as length-prefixed frames:

```
+----------------+----------------------------+
| length (4 B)   | payload (UTF-8 JSON)       |
| unsigned,      |                            |
| big-endian     |                            |
+----------------+----------------------------+
```

- Maximum frame size: 1 MiB. Larger transfers use stream mode (§7).
- Payload is a single JSON object. No trailing newline required.
- A frame that fails to parse as JSON MUST cause the connection to be closed.

Rationale: debuggable with `netcat` + a hex viewer, trivially implementable in
any language in ~10 lines, no schema compiler needed.

### 2.2 Compact encoding (optional profile: `owlp-2.0-cbor`)

For constrained links (LoRa, serial), the identical JSON structures MAY be
encoded as CBOR. Nodes advertise support via the `encodings` capability field.
The default and mandatory-to-implement encoding is JSON.

### 2.3 One model, several encodings (normative)

§2.1 is the mandatory encoding, not the model. The **model** is the
envelope of §3 plus a type-specific body; §2.1, §2.2 and the narrowband
format of Nachtrag E are three *projections* of it, chosen by what the link
can carry.

Three rules keep those projections from drifting apart:

1. **Every encoding MUST be able to carry the identifying fields** — origin
   (`src`), message identity (`msg_id`) and message type (`type`), or a
   documented equivalent. An encoding that cannot express who sent a message
   cannot participate in routing (§6) or verification (§13.5).
2. **No encoding may redefine a field name from §3.** In particular `v` is
   the protocol major version and nothing else. An encoding that needs its
   own format version MUST call it something else.
3. **A field that only some encodings carry is optional in all of them.**
   Receivers treat it as absent, never as a default value — the same rule
   §3 states for `hops`.

The complete field mapping across all encodings in use is in §15
(informative). Anything not listed there is a local implementation detail
and MUST NOT appear on a link shared with other nodes.

---

## 3. Message Envelope

Every message is wrapped in a routing envelope:

```json
{
  "v": 2,
  "type": "compute_request",
  "msg_id": "a3f9c2e1",
  "src": "node-7f21",
  "dst": "node-04b9",
  "ttl": 8,
  "hops": 0,
  "body": { }
}
```

| Field    | Type   | Notes                                              |
|----------|--------|----------------------------------------------------|
| `v`      | int    | Protocol major version, always `2`                 |
| `type`   | string | Message type (§5)                                  |
| `msg_id` | string | Random 8+ hex chars, unique per message            |
| `src`    | string | Originating node ID                                |
| `dst`    | string | Target node ID, or `"*"` for broadcast             |
| `ttl`    | int    | Decremented per hop; drop at 0. Default 8, max 16  |
| `hops`   | int    | Incremented per hop; starts at 0. Path length (§6.5) |
| `link`   | string | Optional. `"narrowband"` = entered the mesh over a link that cannot carry signatures |
| `body`   | object | Type-specific payload (identical to v1 payloads)   |

### 3.1 `link` — why a message has no signature

Nachtrag E establishes that an Ed25519 signature (64 bytes) does not fit in a
228-byte LoRa packet. Narrowband messages are therefore unsigned **by
construction**, not by omission — and §13.5's three states already
distinguish *unsigned* from *invalid*: only the latter is dropped.

What was missing is a way to say **why**. Once a narrowband message enters
the mesh, its origin was lost, and the same radio message reached a user
with different wording depending on the route it took:

| Route | What the user was told |
|---|---|
| bridge → HTTP endpoint → browser | "open channel, no signature possible" |
| bridge → v2 mesh → v1 gateway → browser | "origin cannot be verified" |

Same message, same cause, two different statements — and the more alarming
one described the more harmless case. `link: "narrowband"` closes that: a
node that sets it says *this came over a link that cannot sign, so
"unsigned" is the normal case here, not a defect.* It survives forwarding
because it travels in the envelope.

**It is a display hint and MUST NOT affect verification.** A receiver still
runs the full check of §13.5 and still marks the message unverified; `link`
only explains the absence. Implementations MUST NOT skip signature checking
because of it — the field is not attacker-relevant precisely because it
changes nothing that matters.

The residual trade-off, stated plainly: a forger may set `link` on their own
unsigned message to obtain the friendlier wording. Both wordings tell the
user the message is unverified, so the security posture is identical — only
the explanation differs. The alternative, showing legitimate radio traffic
as suspect, trains users to ignore the marker altogether, which is worse.

Nodes that only ever receive over one kind of link MAY omit `link` entirely.

**Where the field lives per encoding.** The v1 flat form (§15.2) has no
envelope, so `link` sits in the message itself. That is safe only because of
the rule above: a receiver acts on `link` *after* verification has already
run, never to decide *whether* to run it. An implementation that has a
trustworthy out-of-band signal — a transport that is narrowband by
construction, or a server-built envelope the sender cannot reach — SHOULD
prefer that signal, and treat `link` as the fallback for receivers that
cannot see it. Both must lead to the same displayed result; if they
disagree, the out-of-band signal wins.

`ttl` and `hops` move in opposite directions on purpose. `ttl` bounds
how far a message may still travel and depends on what the sender chose;
`hops` records how far it has already come and is comparable between
senders that chose differently. §6.5 explains why conflating the two
breaks route learning. A node that receives an envelope without `hops`
(a Draft 0.3 sender) SHOULD treat it as absent rather than 0 and skip
route learning for that envelope — an assumed 0 would claim every old
node as a direct neighbour.

---

## 4. Discovery

### 4.1 Local network: UDP broadcast

- Nodes listen on **UDP port 4711**.
- Every 30 s (± random jitter of up to 10 s) a node broadcasts to
  `255.255.255.255:4711`:

```json
{"v": 2, "type": "announce", "node_id": "node-7f21",
 "tcp_port": 4712, "models": ["SmolLM2-1.7B"], "encodings": ["json"]}
```

- Receivers reply directly (unicast UDP) with their own `announce`.
- After discovery, all further traffic is TCP (§2.1) on the advertised port.

This replaces v1's `/.well-known/webllm-node.json` + PHP signaling for the
LAN case. No server of any kind is required.

### 4.2 Wide area: static peer list

Nodes MAY be configured with a list of `host:port` bootstrap peers (file
`peers.txt`, one per line). This is the WAN equivalent of v1's cached
signaling-server list, and works over any IP link including VPNs and
point-to-point radio bridges.

### 4.3 Peer exchange (PEX)

On TCP connect, nodes exchange `hello` and `pex_share` messages exactly as in
v1. `pex_share` bodies contain `[{node_id, host, port}]` entries instead of
WebRTC peer IDs.

---

## 5. Message Types

Carried over from v1 with unchanged semantics, adapted transport:

| Type              | Direction | Body                                          |
|-------------------|-----------|-----------------------------------------------|
| `hello`           | on connect| `{node_id, capabilities, models, encodings, tps?}` |
| `error`           | reply     | `{code, re}` — `re` = msg_id being rejected   |
| `pex_share`       | any       | `{peers: [{node_id, host, port}]}`            |
| `compute_request` | any       | `{task, model?, params?}` — same as v1        |
| `compute_result`  | reply     | `{task_id, result, node_id, tokens?}`         |
| `announce`        | UDP only  | see §4.1                                      |
| `ping` / `pong`   | any       | `{}` — liveness check, replaces heartbeat     |

Removed from v1 (not needed without WebRTC): `relay_sdp`, `relay_ice`.
Their role — reaching non-adjacent peers — is generalized by §6 routing.

`tps` (optional) is the node's rough self-estimate of generation speed in
tokens per second for its default model. Requesters SHOULD prefer nodes
with higher `tps` when multiple candidates advertise a suitable model.

`pubkey` (optional, string) is a node's Ed25519 public key, 64 hex
chars, advertised for the chat profile's signature scheme (§13.3). A
node that never sends `pubkey` simply cannot have its signatures
verified by peers who haven't obtained its key some other way — this
is opportunistic key discovery (whoever you've directly connected to,
you now have a verifiable key for), not a trust or identity system.
It does not authenticate that a given `node_id` "belongs" to a
particular person; it only lets a peer verify that later messages
claiming that `src` were signed by the same key seen at `hello` time.

Defined `error` codes: `busy` (compute queue full), `no_model`
(requested model not available), `too_large` (frame or task exceeds
limits), `rate_limited`. Receivers of `busy`/`rate_limited` SHOULD retry
elsewhere or back off exponentially.

**General rule for all profiles and extensions:** a node receiving an
envelope whose `type` it does not implement MUST silently drop it (after
still performing seen-cache and route-learning per §6/§6.5) rather than
treating it as an error. This is what allows extension profiles (§12,
§13, and future ones) to share a mesh with nodes that don't implement
them.

---

## 6. Multi-Hop Routing (Gossip + Reverse Path)

OWLP v2 uses controlled flooding, not a routing table protocol:

1. **Forwarding:** a node receiving a frame whose `dst` is not itself and not
   `"*"`: decrement `ttl`; if `ttl` > 0 and `msg_id` not in the seen-cache,
   forward to all TCP peers except the one it arrived from.
2. **Seen-cache:** each node keeps the last N (default 1024) `msg_id`s with
   the peer they first arrived from. Duplicate `msg_id`s are silently dropped.
   This prevents loops and broadcast storms.
3. **Reverse path:** replies (`compute_result`, `pong`) are sent back to the
   peer recorded in the seen-cache for the request's `msg_id`. Each hop does
   the same, so the reply retraces the request path without any routing table.

   > **Sizing constraint (normative).** The cache serves two jobs with
   > different lifetimes: deduplication needs only to outlive the flood
   > (milliseconds to seconds), reverse-path routing must outlive the
   > *reply* — and an inference reply can take tens of seconds. A pure
   > count-bounded ring sized for deduplication silently drops the
   > return path of every slow request on a busy relay: at the §10.1(4)
   > rate limit of 60 frames/min/peer, eight active peers overwrite 1024
   > entries in about two minutes.
   >
   > Nodes MUST therefore ensure that an entry survives at least
   > `REPLY_TIMEOUT` (§6.5, default 30 s). Either size the cache for the
   > expected frame rate over that window, or evict by age rather than
   > by count, or keep reply routing in a separate time-bounded table.
   > Which of the three is an implementation choice; outliving the
   > timeout is not.
4. **Broadcast** (`dst: "*"`): forwarded by the same rules; every node also
   processes the body locally.

Properties: zero configuration, tolerates arbitrary topology changes,
worst-case cost bounded by TTL. Pure flooding costs roughly one
transmission per network edge per message, which becomes the dominant
load beyond a few hundred active nodes. §6.5 reduces this to
first-contact traffic only.

### 6.5 Learned Routes (mandatory for Class B mesh nodes, §11)

Flooding teaches paths as a side effect. Nodes generalize the seen-cache
into a passive routing table:

1. **Learning:** for every envelope a node forwards or receives, record
   `src → (arrival_peer, hops, timestamp)`. Keep the entry with the
   **lowest `hops`** (shortest observed path). No extra messages are
   ever sent — learning is a by-product of normal traffic
   (transparent-bridging principle, as in Ethernet switches and BATMAN).

   > **Do not use `ttl` for this.** Draft 0.3 said to keep the entry
   > with the highest `remaining_ttl`. That is only equivalent to
   > "shortest path" if every sender starts from the same TTL — and
   > §6.5(4) explicitly tells senders not to. A node 2 hops away
   > sending with `ttl: 3` arrives with 1 remaining; a node 6 hops away
   > sending with `ttl: 8` arrives with 2. The distant node looks
   > closer, and the table learns the wrong next hop for as long as the
   > entry lives. `hops` counts upward from 0 and is comparable across
   > senders regardless of their starting TTL.
2. **Unicast-first forwarding:** when forwarding a frame whose `dst` has
   a route entry younger than `ROUTE_TTL` (default 600 s), send it only
   to that entry's peer instead of flooding. Seen-cache checks still
   apply unchanged.
3. **Fallback:** on cache miss, expired entry, or missing reply within
   `REPLY_TIMEOUT` (default 30 s), invalidate the entry and revert to
   flooding (§6.1–6.4) for that destination.
4. **Expanding ring search:** originators of flooded requests SHOULD
   first try `ttl: 3` and only retry with `ttl: 8` after a timeout.
   Most requests are served within the local cluster.

Result: an active mesh converges to narrow unicast paths on its own;
flooding remains only for first contacts and topology changes. Route
table state is one small record per known origin, bounded by an LRU
limit (default 4096 entries). For meshes beyond ~10k nodes, a future
hierarchical profile (area gateways / supernodes, aligned with v1's
Pillar-1 self-hosters) may be defined; it is out of scope for 2.0.

---

## 7. Stream Mode (large transfers)

For payloads > 1 MiB (model weights, large documents):

1. Sender transmits a normal frame: `{"type": "stream_offer",
   "body": {"size": 123456789, "sha256": "...", "name": "model.gguf"}}`
2. Receiver replies `stream_accept` (or `stream_reject`).
3. Sender then writes exactly `size` raw bytes on the same TCP connection.
4. Receiver verifies the SHA-256 and replies `stream_done`.

No chunking protocol needed — TCP already provides the stream.

---

## 8. Inference Backend Interface

The protocol does not mandate an engine. A conforming node maps
`compute_request` bodies to an internal call:

```
generate(prompt: str, model: str|None, params: dict) -> str
```

Reference backends, in order of implementation effort:

| Backend               | Integration                        | Target hardware        |
|-----------------------|------------------------------------|------------------------|
| `llama-server` (HTTP) | subprocess + local HTTP calls      | anything llama.cpp runs on |
| `llama-cpp-python`    | in-process Python bindings         | Pi 4/5, old laptops    |
| `libllama` (C)        | direct linking, no Python runtime  | minimal / embedded     |

The reference implementation is **Python 3 + asyncio + llama-cpp-python**:
one file, standard library only for networking, no build step — mirroring
v1's "vanilla JS, no build step" philosophy.

---

## 9. v1 ↔ v2 Gateways

A gateway node speaks both profiles:

- toward v1: registers at a signaling endpoint, joins the WebRTC mesh as a
  normal browser-side peer (or via a headless WebRTC stack).
- toward v2: normal TCP/UDP node per this spec.
- it translates `compute_request`/`compute_result` bodies 1:1 — they are
  already format-identical by design.

During a transition period, browser users (v1) and native infrastructure (v2)
therefore form one logical compute mesh.

**Reference implementation:** `translate.js` + `gateway.js` + `v1_webrtc_gateway.js`
implement this translation vollständig:

- `translate.js`: Übersetzungslogik v1↔v2 für `hello`, `compute_request`/`compute_result`
  und das Chat-Profil (§13). Unit-getestet (12 Fälle), inkl. Privacy-Regel
  (`privacy:'private'` verlässt das v1-Mesh nie).
- `gateway.js`: V2Link (TCP §2.1) + Gateway-Klasse, gegen `owlp2d.py` getestet.
- `v1_webrtc_gateway.js`: `RealV1Transport` — vollständige v1-Anbindung via
  WebRTC DataChannel (Node.js `node-datachannel`) + HTTP-Polling gegen
  `signaling_server.py`. Fallback: `relay_plain` wenn DataChannel noch nicht offen.
  Eingehende `relay_messages` werden ebenfalls ausgewertet.

**Startreihenfolge:**

```bash
python3 owlp2d.py run --tcp-port 4712          # v2-Knoten
python3 signaling_server.py 8080 web/           # v1-Signaling
node run_v1_v2_gateway.js \                     # Brücke
    --signaling http://localhost:8080/signaling.php \
    --owlp-port 4712
```

Status: vollständig implementiert und einsatzbereit (2026-08).

---

## 10. Security Considerations (informative)

v2 nodes run on LANs and private radio links; the base profile is
plaintext by design (printability, debuggability). Deployments needing
confidentiality SHOULD tunnel TCP through existing primitives (WireGuard,
SSH) rather than adding crypto to the protocol itself. `compute_request`
bodies MUST be treated as untrusted input; nodes MUST NOT execute code
from request bodies.

### 10.1 Robustness Requirements (normative)

Closing the connection on malformed JSON (§2.1) is intentional and cheap;
the actual denial-of-service surfaces are resource exhaustion. Conforming
nodes MUST implement:

1. **Frame read timeout:** the timeout covers the **whole frame, including
   the 4-byte length prefix**. From the moment a node starts reading a
   frame, both the prefix and the full payload must arrive within
   `FRAME_TIMEOUT` (default 30 s); otherwise close the connection.

   > Draft 0.3 said "once a length prefix is received", which left the
   > prefix itself uncovered: a connection that sends three of the four
   > length bytes and then goes quiet was bounded by nothing and stayed
   > open indefinitely. With the §10.1(5) connection cap at 64, sixty-four
   > such connections shut a node to everyone else — the exact slowloris
   > this rule exists to prevent, one layer earlier than it was worded.
   > The reference implementation followed the old wording faithfully and
   > had the same hole.
2. **Length sanity:** a length prefix > 1 MiB (or > the node's advertised
   limit) closes the connection immediately, before any allocation.
3. **Compute admission control:** inference requests beyond a bounded
   local queue (default 4) are answered with `error: busy` instead of
   being accepted. The requester's expanding-ring retry (§6.5) then
   naturally finds a less loaded node.
4. **Per-peer rate limiting:** relay nodes SHOULD cap forwarded frames
   per peer (default 60/min) and answer excess with `error: rate_limited`
   or silent drop. This bounds the damage a single hostile or broken
   peer can inflict on the mesh.
5. **Connection cap:** a maximum number of concurrent TCP connections
   (default 64); further connection attempts are refused at accept time.

---

## 11. Conformance Classes

**Class A — Leaf Node** (minimal; does not forward foreign frames):

- [ ] length-prefixed JSON frames over TCP (§2.1)
- [ ] envelope handling incl. TTL decrement and seen-cache (§3, §6)
- [ ] UDP announce/listen on port 4711 (§4.1)
- [ ] `hello`, `ping`/`pong`, `error`, `compute_request`/`compute_result`
- [ ] robustness requirements §10.1 (1)–(3)
- [ ] at least one inference backend (§8) *or* requester-only operation

**Class B — Mesh Node** (forwards frames for others; the network backbone):

- [ ] everything in Class A
- [ ] learned routes + expanding ring search (§6.5) — mandatory here,
      so a conforming backbone scales beyond a few hundred nodes
- [ ] per-peer rate limiting and connection cap, §10.1 (4)–(5)
- [ ] PEX (§4.3)

Optional for both classes: CBOR profile, stream mode, gateway function,
`tps` advertisement.

---

## 12. Pipeline Profile — Distributed Large-Model Inference (informative, v3 outlook)

**Status: design sketch. Not part of owlp-2.0 conformance. Target: `owlp-3.0-pipeline`.**

### 12.1 Goal and honest scope

Sections 1–11 distribute *tasks* across nodes, each of which runs a small
model whole. This profile distributes *one large model* across many weak
nodes: the model's layers are partitioned into contiguous **shards**, each
shard hosted by one node, and inference flows through the chain like an
assembly line (pipeline parallelism, as demonstrated by Petals and exo).

What this achieves: a model far larger than any single node's RAM (e.g.
a 70B model, ~40 GB quantized, across ~20 nodes with 2–4 GB each) becomes
runnable on a village mesh. What it does not achieve: speed. Expect on
the order of one to a few tokens per second on LAN-class links, bounded
by the slowest node in the chain. What it can never achieve: making many
small models *smarter* than their training — intelligence lives in the
weights, not in the wiring.

**Scope (explicit, to prevent a predictable misreading):** this profile
targets LAN-class links — Ethernet, local WiFi, or a wired backbone
between buildings. It is not designed for and is not expected to work
usefully over LoRa or other low-bandwidth radio links: per-token
activation transfers (§12.3, a few kB to a few hundred kB) would take
seconds to minutes each over LoRa's typical few-hundred-bits-per-second
throughput, compounding across every layer boundary in the chain. A
LoRa-only mesh should stay on whole-model inference (§8) with small
models sized to fit one node, not attempt pipeline sharding.

### 12.2 Roles

| Role         | Function                                                    |
|--------------|-------------------------------------------------------------|
| Shard host   | Holds layers `[a, b)` of one model in RAM; computes them     |
| Head node    | Holds embedding + first layers; entry point for a session    |
| Tail node    | Holds final layers + output head; produces tokens           |
| Coordinator  | Any node that assembles a working chain for a session       |

A node may hold several shards of several models; replication factor
SHOULD be ≥ 2 per shard so the chain survives single-node loss.

### 12.3 New message types

| Type              | Body                                                        |
|-------------------|-------------------------------------------------------------|
| `shard_offer`     | `{model_id, layers: [a, b], sha256, dtype, free_ram}`       |
| `pipeline_build`  | `{model_id, session_id, chain: [node_id, ...]}`             |
| `activation`      | `{session_id, step, layer: b, data_b64, pos}`               |
| `token_out`       | `{session_id, step, token, done}`                           |
| `session_end`     | `{session_id}` — frees KV caches along the chain            |

`shard_offer` is broadcast periodically (like `announce`); coordinators
collect offers until every layer range `[0, N)` of a model is covered,
then send `pipeline_build` to all chain members. Activations between
adjacent shards are a few kB to a few hundred kB per token — they fit in
normal frames (§2.1); anything larger uses stream mode (§7).

### 12.4 Session state and failure handling

- Each shard host keeps a per-`session_id` **KV cache** (attention state).
  This is what makes step N cheap; it also means a mid-chain node loss
  invalidates the session from that point.
- On timeout of an `activation` hop, the coordinator rebuilds the chain
  using a replica shard and **replays the session prompt** through the
  new chain (KV caches are not transferable in this profile). Costly but
  simple — in the spirit of §6: prefer dumb-and-recoverable over
  clever-and-fragile.
- `session_end` MUST be sent (or inferred via idle timeout, default
  300 s) so shard hosts reclaim RAM.

### 12.5 Weight distribution

Shards are ordinary files (e.g. GGUF splits). They travel through the
mesh via stream mode (§7), verified by SHA-256, and SHOULD be cached on
disk permanently: **the weight files are the actual cultural artifact
this network exists to preserve and revive.** A registry of
`{model_id, layer_map, shard_hashes}` — one small JSON file — makes any
collection of cached shards reassemblable decades later.

### 12.6 Relationship to the base protocol

The pipeline profile reuses framing, envelopes, routing, discovery and
robustness rules unchanged. A pipeline chain is simply a set of Class B
nodes exchanging unicast `activation` frames along learned routes. Nodes
that do not implement this profile ignore its message types per the
general rule in §5.

---

## 13. Human-to-Human Messaging Profile (informative extension: `owlp-2.0-chat`)

**Status: extension profile. Not required for owlp-2.0 conformance (§11).**

### 13.1 Rationale

Post-collapse resilience needs direct human coordination, not only
machine inference. This profile carries chat payloads inside the
existing routing envelope (§3), inheriting loop protection (§6.2),
reverse-path forwarding (§6.3) and passive routing (§6.5) for free: to
a forwarding-only Class B node, a chat frame and a compute frame are
indistinguishable — it never needs to know what it is carrying, only
where it is going. Nodes that do not implement this profile ignore its
message types per the general rule in §5.

### 13.2 New message types

| Type             | Direction        | Body               |
|------------------|-------------------|--------------------|
| `chat_direct`    | any (unicast)     | see §13.3          |
| `chat_broadcast` | any (`dst: "*"`)  | see §13.4          |

### 13.3 `chat_direct`

```json
{
  "v": 2, "type": "chat_direct", "msg_id": "b8d2e4f1",
  "src": "node-7f21a9c3", "dst": "node-04b9e288", "ttl": 8,
  "body": {
    "text": "Treffen morgen um 08:00 am Brunnen Sektor 4.",
    "timestamp": 1783944000,
    "sig": "3a0f...2b"
  }
}
```

- `text` (string, required): UTF-8 message payload.
- `timestamp` (int, optional): 32-bit epoch time. Nodes without a
  real-time clock MAY omit it or send `0`.
- `sig` (string, optional): a 128-hex-char Ed25519 signature, computed
  over the UTF-8 bytes of `text` concatenated with the decimal-string
  form of `timestamp` (`"0"` if omitted). Verification requires the
  sender's public key — this profile does not define a key-exchange
  mechanism; see the open item in §13.7.

### 13.4 `chat_broadcast`

```json
{
  "v": 2, "type": "chat_broadcast", "msg_id": "c1f4e92a",
  "src": "node-7f21a9c3", "dst": "*", "ttl": 8,
  "body": {
    "channel": "notfall",
    "sender_name": "Knoten-Sued",
    "text": "WARNUNG: Starkregen erwartet. Sichert die Solarpanels."
  }
}
```

- `channel` (string, required): topic filter, e.g. `"general"`,
  `"notfall"`, `"trade"`, `"help"`. Default `"general"` if absent.
  The emergency channel is named **`notfall`** on the wire. Until
  2026-08 the browser profile sent `emergency` here while the LoRa
  bridge and the native transports already used `notfall`; because the
  bridge maps unknown names to channel index 0, emergency traffic was
  silently downgraded to `general` on every radio hop. Implementations
  MUST send `notfall` and SHOULD accept `emergency` on receive as a
  legacy alias.

  Note for implementers of §13.8 (autonomous AI replies): the set of
  channels an AI node answers on MUST be an allow-list, never a
  deny-list naming the emergency channel. A deny-list turns any future
  rename — or a typo — into an AI that answers in an emergency.
- `sender_name` (string, optional): human-readable alias, max 16 chars.
- `text` (string, required): bounded by the frame limit (§2.1, 1 MiB
  minus envelope overhead — in practice keep broadcasts well under a
  few KiB so they flood cheaply).

### 13.5 Security posture

This profile does not change §10's stance: the framing layer remains
plaintext by design, for the same debuggability and printability
reasons. What operators can layer on top of the `text` field, entirely
transparent to the routing core:

- **Plaintext (default):** public party-line radio, no confidentiality.
- **Signatures (§13.3):** prove authorship, not confidentiality. A
  verifier needs the sender's public key. Two cases, and they differ
  more than Draft 0.3 admitted:

  **Self-certifying node IDs (recommended).** If a node derives its
  `node_id` from its own public key — the browser profile uses the
  first 16 bytes of SHA-512(pubkey) — then the ID *is* the key's
  fingerprint. A verifier recomputes the fingerprint from the `pubkey`
  in `hello` and checks it against `src`. No prior contact, no stored
  key, no window of vulnerability: an impostor would need a key that
  hashes to the victim's ID. Nodes SHOULD derive IDs this way, and a
  verifier that can check the derivation MUST prefer it over the
  bootstrap below.

  **Trust-on-first-use (fallback, for nodes with assigned IDs).**
  Where the ID is not derived from a key, `hello`'s optional `pubkey`
  (§5) provides only opportunistic bootstrapping: the first time two
  nodes connect directly, each learns the other's key from a source it
  can at least attribute to that TCP connection. This is the model SSH
  uses for unknown hosts — it stops passive replay and impersonation by
  a *third* party, but does **not** stop a party present at first
  contact (or one that intercepts that first `hello`). Neither case is
  a PKI: nothing here ties a key to a *person*, only to an identifier.
- **End-to-end encryption:** operators pre-share a symmetric key
  out-of-band and place base64 ciphertext inside `text`. The mesh
  routes it unmodified without ever needing to know it is encrypted.

**The last-mile gap (honesty note, not a fix):** none of the above
helps a Class A leaf node too constrained to run WireGuard/SSH and
whose only link is an open radio hop (LoRa) or an unsecured local
network — the `hello`-based bootstrap only proves who you first
connected to, not that no one is listening. For such nodes, the
realistic mitigations are physical/operational, not cryptographic:
short radio range, physically supervised deployment, and treating
anything received over such a hop as informational rather than
authoritative for high-stakes decisions. A protocol-level fix for this
specific case is out of scope for `owlp-2.0-chat`; flagging it clearly
here is preferred over implying a false guarantee.

### 13.6 Memory-core integration (Appendix A)

Chat packets follow the identical fixed-memory pipeline as any other
envelope (§A.3) — route-learning from `src` on every packet is already
part of the base algorithm (§6.5.1) and requires no chat-specific rule.
The only addition is local storage for offline reading:

**Local BBS storage (Class A/B nodes with non-volatile block storage):**

- Reserve a header block (e.g. block 99) holding a single write-pointer
  (4 B) into the message region — this is the only mutable metadata.
- Blocks 100–150: channel `general`, cyclic (write-pointer wraps).
- Blocks 151–170: channel `notfall`, cyclic but never overwritten
  by `general` traffic — a separate write-pointer keeps the two regions
  independent. **Each branch of the routing logic MUST write to and
  advance the same pointer** — an implementation that writes via one
  channel's pointer but advances the other's will silently corrupt that
  channel's ring buffer. This sounds obvious stated plainly, but it is
  the exact bug an earlier draft of this section had, caught only by
  tracing a full write→route→advance sequence rather than reviewing
  the pieces separately.

- **Record format per 1024-byte block** (fixed, so any implementation
  can read any other's storage — layout verified against a reference
  Forth implementation, see `owlp2_bbs.fs`):

  | Offset      | Size | Field                                    |
  |-------------|------|-------------------------------------------|
  | 0           | 1 B  | status ($00 empty, $A5 in-flight, $5A committed) |
  | 1–2         | 2 B  | channel ID (numeric, big-endian)           |
  | 3–6         | 4 B  | timestamp (0 if no RTC)                    |
  | 7–8         | 2 B  | compact source ID (§A.4)                   |
  | 9–10        | 2 B  | text length, big-endian                    |
  | 11–1021     | ≤1011 B | UTF-8 text, truncated to fit             |
  | 1022–1023   | 2 B  | CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) |

  A message longer than 1011 bytes is truncated, not spanned across
  blocks, to keep the reader trivial.

**Power-loss safety (normative for this profile):** a block MUST be
fully assembled in RAM first and written in two hardware passes: first
with status `$A5` (in-flight) and all other fields set, then — only
after that write completes — a second pass that overwrites just the
status byte with `$5A` (committed). A reader MUST treat any block whose
status byte is not exactly `$5A`, or whose stored CRC does not match a
freshly computed one, as empty and skip it.

**The CRC MUST be computed over offset 1–1021 only, excluding the
status byte at offset 0.** This is easy to get backwards: if the status
byte is included in the checksummed region, the second write pass (which
changes only that byte, from `$A5` to `$5A`) invalidates the very CRC
that was just stored, and every legitimately committed block fails its
own validation. This was caught by executing the write→commit→validate
sequence end-to-end rather than reviewing each word in isolation — a
useful reminder that these three operations must be designed and tested
together, not as independent pieces.

**Portability note:** implementations MUST use explicit fixed-width
byte operations (or the equivalent of the reference implementation's
`W!`/`W@`, storing/fetching exactly 2 bytes big-endian) for every
multi-byte field, rather than a native Forth cell store (`!`/`@`). Cell
width varies by platform — 16 bits on typical Z80 Forth systems this
profile targets, but 32 or 64 bits on many development/test
environments — and a generic cell store silently writes past a 2-byte
field boundary into neighboring fields or the next block on any system
where cell width exceeds 2 bytes. The reference implementation was
initially written with plain `!`/`@` and passed casual review, but
failed immediately under execution on a 64-bit test host; only running
it, not reading it, surfaced the bug.

### 13.7 Open items (informative)

- Key exchange (§13.5) now has a minimal defined bootstrap
  (trust-on-first-use via `hello`'s `pubkey`), but this does not
  defend against an adversary present at first contact, and there is
  still no mechanism to detect a key changing later (no equivalent of
  SSH's "host key has changed" warning). A future revision could add
  that check — comparing a newly-seen `pubkey` for a known `node_id`
  against a previously-seen one and flagging the mismatch — without
  much added complexity.
- No replay protection beyond ordinary `msg_id` deduplication (§6.2): a
  captured, correctly-signed message could be rebroadcast later and
  would still verify. `timestamp` mitigates this only where a reliable
  clock exists. Relevant especially for the `notfall` channel, where
  a stale "all clear" replayed later would be actively harmful —
  implementations handling that channel SHOULD treat missing or
  implausible timestamps as reason for extra caution, not for trust.

### 13.8 Symmetrical AI integration

An AI-backed node (§8) MAY subscribe to a `chat_broadcast` channel
(e.g. `"help"`) and reply autonomously with `chat_direct` or
`chat_broadcast` carrying its generated answer. Per this project's
ethos (see `ETHOS.md`): an autonomous reply SHOULD identify itself as
machine-generated in `sender_name` (e.g. a `"[KI] "` prefix), so a
human on the channel always knows whether they are talking to a person
or a model.

**Interop note:** `meshtastic_bridge.py` (companion to this spec)
bridges this chat profile to real Meshtastic LoRa hardware — the same
system already used for crisis communication without internet in at
least one documented German municipal deployment (Am Mellensee,
Brandenburg). It supports both a local USB-connected radio (works with
zero internet dependency) and the public Meshtastic MQTT server (works
over today's internet, useful for testing without owning hardware).
Bridged messages land on their own `meshtastic` channel, kept separate
from `general`/`notfall` to avoid mixing traffic origins silently.

---

## 14. Extensions and Evolution (process, not wire behaviour)

**Not part of the mandatory-to-implement core.** §2–§6, §10.1 and §11 are
what a node must implement; this section is about how that core is allowed
to change and how someone adds something to it. It is deliberately short —
a governance process that needs more pages than the protocol has failed
before it starts.

### 14.1 The extension mechanism already exists

§5 states the rule that makes all of this work:

> A node receiving an envelope whose `type` it does not implement MUST
> silently drop it (after still performing seen-cache and route-learning).

Two consequences follow, and they are the whole of OWLP's extension policy:

1. **Anyone can ship a new message type without asking anyone.** Nodes that
   do not know it ignore it; the mesh keeps carrying it, because forwarding
   never looks at `type`.
2. **Nobody may assume a type is understood.** An extension that stops
   working when a peer ignores it was built wrong.

Registration (§14.3) exists to prevent *collisions*, not to grant
permission. A protocol whose extensions need approval is a protocol with a
gatekeeper, and this one is explicitly built not to have one.

### 14.2 Version numbers

| Number | Meaning | Changes when |
|---|---|---|
| `v` in the envelope (§3) | wire-format major version | an existing field changes meaning, or a MUST rule changes |
| Protocol string `owlp-2.0` | what a node claims to speak | with `v` |
| Draft number (0.3 → 0.4) | revision of *this document* | any editorial or additive change |
| Profile string (`owlp-2.0-chat`) | optional profile | independently of the core |

Draft 0.4 corrected six defects and added the `hops` field — and still says
`v: 2` and `owlp-2.0`, because nothing an existing implementation relied on
changed meaning. That is the intended pattern: **documents move often, wire
versions rarely.**

### 14.3 Message type namespace

| Range | Owner | Rule |
|---|---|---|
| Plain names (`hello`, `compute_request`, `chat_direct`, `activation`) | this specification | reserved; a name is never reused for a different meaning |
| `x-…` (e.g. `x-sensor_reading`) | anyone | experimental or local. Never assume another node knows it. |
| Everything else | unassigned | do not use |

The registry is the type table in §5 plus the tables in §12.3 and §13.2 —
**a list in this document, not a server.** Nothing about using OWLP may
require reaching an authority; that is the same reason discovery works
without a server (§4.1).

To move an `x-` type into the plain namespace: implement it, run it, then
propose it with the running code. Names are cheap; changing a deployed one
is not (§14.4).

### 14.4 What breaks compatibility

| Change | Breaking? |
|---|---|
| Adding a new message `type` | no |
| Adding an **optional** field to an existing body | no |
| Adding a new profile | no |
| Making an optional field mandatory | **yes** |
| Changing what an existing field means | **yes** |
| Renaming a `type`, a field, or a **channel** | **yes** |
| Changing a default (`ttl`, `ROUTE_TTL`, cache sizes) | no on the wire, but see below |

**Renaming is the trap, and it is not theoretical.** Until 2026-08 the
emergency channel was called `emergency` in the browser and `notfall`
everywhere else. The LoRa bridge maps unknown channel names to index 0,
so emergency traffic would have gone out as ordinary chat on the general
channel — silently, with no log line. See §13.4.

A rename therefore needs three things, in this order:

1. accept the old name on receive (alias),
2. send only the new name,
3. remove the alias only when no old nodes remain — in a network built for
   decades of unattended operation, that day may never come. Leaving the
   alias in costs one line.

Changed defaults are not wire-breaking but are still visible: a node with a
shorter `ROUTE_TTL` than its neighbours simply floods more. Document them.

### 14.5 Who decides

Honestly stated, because a governance section that pretends to more
structure than exists is worse than none:

**Today one person maintains this specification** — Manuel Person,
InnoBytix-IT. There is no committee, no working group, no voting.

What keeps that from being a single point of failure is not an
organisation, it is three properties that already hold:

- **The licence.** AGPL-3.0-or-later: anyone may fork, and a fork that is
  operated must publish its source. There is no way to take OWLP private.
- **The document.** §2–§6, §10.1 and §11 fit on one sheet of paper and are
  written to be re-implemented from that sheet (Design rule #1). A
  specification that can be rebuilt from a printout does not depend on its
  author staying reachable.
- **The reference implementation.** `owlp2d.py` implements the whole core
  in 167 lines, every constant carrying its section number.

**If the maintainer becomes unavailable, nothing needs to happen for the
protocol to survive.** Someone else continues; that is the succession plan,
and it is the same one ETHOS.md states for the archive as a whole.

### 14.6 When is a fork still OWLP?

Forking is allowed and expected. What is not allowed is calling something
`owlp-2.0` that a conforming node cannot talk to.

A node may advertise the protocol string `owlp-2.0` only if it passes
**Class A** (§11). Profiles are advertised separately (`encodings`,
profile strings) and never silently assumed.

Beyond the wire, ETHOS.md gives the three questions a fork should still be
able to answer with yes:

> Does it run on the weakest machine someone can still find?
> Can it be re-implemented from the printed document?
> Does it serve the village, not the corporation?

Those are not enforceable and are not meant to be. They are the difference
between a fork and a different project — and both are legitimate, as long
as the second one picks another name.

### 14.7 What this section does not solve

**There are no conformance test vectors.** This is the real obstacle to
independent implementations, and it is larger than anything governance can
fix. Today someone writing an OWLP node in Rust or C has the document and
`owlp2d.py`, but no way to prove their framing, their seen-cache behaviour
or their route learning matches.

What is needed is small and concrete:

- a handful of length-prefixed frames as hex, with the expected parse result
- a fixed message sequence with the expected seen-cache and route-table
  state after each step
- signature test vectors (a known key pair, message, signature) so
  independent identity implementations can be checked against each other —
  the Python server's Ed25519 verifier was validated exactly this way,
  against the RFC 8032 vectors

Until that exists, "someone else can implement this" remains a claim rather
than something anybody has checked.

Tracked as task **A8** in `PROJEKTPLAN.md` §4, with the five sets spelled
out. Target file: `06-spec-und-ethos/TESTVEKTOREN.md` — one printable file,
no server, for the same reason the type registry is a table in this
document (§14.3).

---

## 15. Message Model and Encodings (informative)

The mapping promised by §2.3. This section documents what exists today,
including where it does not yet line up — the divergences are listed
rather than hidden, because someone re-implementing OWLP will meet them.

### 15.1 The model

| Field | Meaning |
|---|---|
| `src` | originating node |
| `dst` | target node, or `*` |
| `msg_id` | identity of this message (dedup, reverse path) |
| `type` | what kind of message (§5) |
| `ttl` | hops remaining |
| `hops` | hops taken (§3, §6.5) |
| `prio` | forwarding urgency, see §15.3 |
| body | type-specific; for chat: `channel`, `text`, `sender_name`, `timestamp`, `sig` |

### 15.2 The encodings

| Model field | §2.1 JSON (TCP) | v1 flat (browser) | Compact JSON (`transport.js`) | OWLP-SB-v1 (Nachtrag E) | Stick transport (`basis.py`) |
|---|---|---|---|---|---|
| `src` | `src` | `from` | `f` | `from_id` (8 raw bytes) | `absender` |
| `dst` | `dst` | — (type implies) | `x` | — (broadcast only) | — |
| `msg_id` | `msg_id` | `msg_id` | `d.id` | 3-byte uint24 | `msg_id` |
| `type` | `type` | `type` | `t` | implied `chat_broadcast` | — (see §15.4) |
| `ttl` | `ttl` | — | — | 3 bits in flags | `ttl` |
| `hops` | `hops` | — | — | — | — |
| `link` | `link` | `link` (in the flat message) | — | implied — the format *is* the narrowband link | — |
| `prio` | — | — | — | — | `prioritaet` |
| `channel` | `body.channel` | `channel` | `d.channel` | 1-byte index | `kanal` |
| `text` | `body.text` | `text` | `d.text` | remaining bytes | `inhalt` |
| `sig` | `body.sig` | `sig` | `s` | — (does not fit) | — |

**Reading the empty cells:** a dash is not a defect by itself. The
narrowband format has no `dst` because it is broadcast-only by design, and
no `sig` because 64 bytes do not fit in 228 (Nachtrag E). The v1 flat form
has no `ttl` because the browser mesh is single-hop over WebRTC and does
not forward.

### 15.3 `prio` — promoted from implementation to model

The stick's transport router has a concept the envelope lacks: priority 1
means *send over every available link at once*, 5 means *the fastest
available one*, 10 means *bulk, may wait*. Emergency traffic uses 1, so a
message that matters goes out over LoRa **and** WiFi **and** packet radio
simultaneously rather than over whichever the router judged fastest.

That is a genuinely useful mechanism and it was invented in
`transport/router.py`, not in this document. It is recorded here as part of
the model (`prio`, default 5) so that other implementations know it exists.
It is **not** added to the §3 envelope: forwarding decisions are local, a
relay has no business being told how urgently to treat someone else's
message, and adding a field to the mandatory core needs a better reason
than convenience.

### 15.4 Known divergences (state 2026-08-04)

These are real and worth fixing; they are listed so nobody mistakes them
for intent.

| # | What | Where | Why it matters |
|---|---|---|---|
| 1 | `v: 1` means *compact-format version*, not protocol version | `transport.js` | Collides with `v` in §3, which is the protocol major. Breaks rule 2 of §2.3. Should be renamed (`cf` or dropped — the format is identified by the transport anyway). |
| 2 | `typ` is a *category* (`chat`/`heartbeat`/`signal`/`notfall`/`ki`), not a §5 message type | `basis.py` | Two different axes under one name. Worse: `notfall` appears both as a `typ` **and** as a `kanal`, so the same word means two things one field apart. |
| 3 | No `hops` outside §2.1 | all others | Route learning (§6.5) degrades to flooding for messages that arrive over those encodings. Acceptable today — those links are single-hop — but it is a silent limitation, not a decision. |
| 4 | Field names in German in one encoding only | `basis.py` | `absender`/`inhalt`/`kanal` vs `src`/`text`/`channel`. Costs a translation layer that exists for no reason other than history. |

Divergences 1 and 2 are wire-visible and should be corrected under the
rename procedure of §14.4 — accept the old name, send the new one, keep the
alias. Divergences 3 and 4 are internal and can be changed freely.

---

## Anhang A — Fixed-Memory Core (Collapse-OS-Klasse)

**Reference implementation strategy for §6 / §6.5 on 8-bit and 16-bit
hardware (e.g. Z80-class systems running Collapse OS or similar Forth
environments). Not a new protocol behavior — a fixed-memory
implementation pattern for existing rules.**

### A.1 Rationale

§6.5 requires a seen-cache and a learned-routes table. Neither the base
spec nor the Python reference implementation (`owlp2d.py`) mandates how
these are stored — Python uses a dynamically-sized `OrderedDict`. On
Class A leaf nodes without dynamic memory allocation, this must instead
be two fixed-size tables allocated once at startup, sized so total RAM
use is known and constant for the life of the process. This appendix
specifies that layout so independent implementations (Python, C, Forth)
stay interoperable.

### A.2 Fixed tables

**Seen-cache** (loop protection, §6.2), circular buffer:

| Field           | Size   | Notes                                    |
|-----------------|--------|-------------------------------------------|
| `msg_id`        | 4 B    | Binary form of the message ID (§A.4)      |
| `arrival_peer`  | 2 B    | Local peer-slot index, not the full ID    |

6 bytes/entry. Default 1024 entries → 6 KiB. On overflow, the newest
entry overwrites the oldest (ring buffer, no eviction logic needed).

**Learned-routes table** (§6.5), LRU by timestamp:

| Field                | Size | Notes                                       |
|----------------------|------|----------------------------------------------|
| `target_node_id`     | 6 B  | Truncated node ID (§A.4) — collision caveat below |
| `next_hop_peer`      | 2 B  | Local peer-slot index                         |
| `best_remaining_ttl` | 1 B  | Higher = shorter observed path                |
| `last_seen`          | 4 B  | 32-bit timestamp, for `ROUTE_TTL` expiry      |
| `status`             | 1 B  | Padded to a full byte; bit 0 = valid          |

14 bytes/entry. Default 256 entries (Class B) → 3.5 KiB.

Total fixed footprint: ~9.5 KiB for a Class B node at default sizes —
predictable at compile time, no fragmentation risk, safe for multi-year
unattended operation (a full cache never causes an allocation failure,
only forgets its oldest entry).

### A.3 Algorithm (canonical ordering)

On packet arrival:

1. **Seen check first.** If `msg_id` is already in the seen-cache,
   discard silently. This MUST happen before route learning, so that
   duplicate flood copies never overwrite a route with redundant data.
2. Insert `msg_id` + `arrival_peer` into the seen-cache ring buffer.
3. **Learn** (§6.5.1): if `src` has no route entry, create one. If it
   has one, overwrite `next_hop`/`best_remaining_ttl`/`last_seen` only
   if the new `ttl` is strictly greater than the stored
   `best_remaining_ttl`; otherwise refresh only `last_seen`.
4. If `dst` is this node or `"*"`, process locally.
5. Otherwise, forward per §6.5.2: unicast to the learned `next_hop` if
   an entry exists and is younger than `ROUTE_TTL`; else flood to all
   peers except the one the packet arrived from.

This ordering (seen-check → learn → route) is the reference sequence;
it is slightly stricter than the illustrative ordering in the Python
reference implementation and SHOULD be treated as canonical for new
implementations.

### A.4 Compact ID profile (required for this appendix)

Because 4–6 byte fields cannot hold the full-length node IDs used
elsewhere in this spec (e.g. `node-7f21a9c3`), implementations of this
memory core MUST derive compact identifiers as follows, so that a
Collapse-OS-class node and a Python node can reference each other
unambiguously:

- **Compact peer reference (`arrival_peer`, `next_hop_peer`):** a local
  8-bit slot index into the node's own peer-connection table, not a
  global identifier. Valid only within one node's process lifetime.
- **Compact message ID:** decode the **first 8 hex characters** of the
  full `msg_id` into 4 binary bytes (`"a3f9c2e1"` → `A3 F9 C2 E1`).

  > Draft 0.3 said "the first 4 bytes of the full `msg_id`, interpreted
  > as raw binary", which reads as the first four *characters* of the
  > hex string — 16 bits of entropy, not 32. In a 1024-entry cache that
  > collides after roughly 256 messages (birthday bound), and a
  > collision here is not a cosmetic problem: the second message is
  > silently discarded as a duplicate. Eight hex characters, four
  > bytes, 32 bits.
- **Compact node ID (`target_node_id`):** the first 6 bytes of the
  SHA-256 hash of the full node ID string, not a truncation of the
  string itself (truncating the string directly clusters collisions
  around common prefixes like `"node-"`; hashing spreads them evenly).

At 6 bytes (48 bits) of hashed ID space, collision probability stays
negligible for meshes up to several thousand concurrent nodes
(birthday bound ≈ 2^24 ≈ 16M nodes for 50% collision risk) — adequate
for the village/valley scale this profile targets.

### A.5 Performance note

A linear scan of the seen-cache (up to 1024 × 4-byte compares per
packet) is acceptable on constrained radio links (LoRa) but becomes a
bottleneck on a busy TCP backbone node. Implementations MAY bucket
entries by the last byte of the compact `msg_id` (256 buckets) to cut
average scan length by ~256× while keeping the fixed-memory, no-`malloc`
property. This is a performance optimization, not a protocol
requirement — plain linear scan remains conformant.

---

## Anhang B — Genesis-Stick Erweiterungen (Implementierungsstand 2026-08)

*Dieser Anhang dokumentiert Erweiterungen, die über Draft 0.3 hinausgehen
und im Genesis-Stick (Referenzimplementierung) bereits umgesetzt sind.
Sie sind als Kandidaten für Draft 0.4 zu verstehen.*

---

### B.1 Erweitertes Discovery-Protokoll (ergänzt §4.1 für Genesis-Stick)

Der Genesis-Stick verwendet **zusätzlich zu §4.1** UDP-Multicast, da
Broadcast in gerouteten Netzen und manchen WLAN-Konfigurationen
unterdrückt wird:

**§4.1 bleibt verbindlich.** Ein Genesis-Stick startet `owlp2d.py` und
spricht die Broadcast-Discovery auf UDP 4711 unverändert mit; der
Multicast unten kommt hinzu und dient der Stick-zu-Stick-Föderation.
Ein Knoten, der nur multicastet, ist nicht §4.1-konform und wird von
Knoten, die nur den Hauptteil dieser Spec implementieren, nie gefunden.

```
Multicast-Gruppe : 239.255.77.76
Port             : 8089
Intervall        : 30 s ± Jitter
```

Das Announce-Paket ist gegenüber §4.1 um zwei Felder erweitert:

```json
{
  "owlp":    "1.0",
  "url":     "http://192.168.x.x:8088",
  "name":    "Küchen-Stick",
  "score":   148,
  "uplinks": ["starlink", "lora"],
  "v":       2
}
```

| Feld      | Typ    | Bedeutung                                              |
|-----------|--------|--------------------------------------------------------|
| `score`   | int    | Zentralitätswert dieses Knotens (siehe B.2)            |
| `uplinks` | array  | Aktive Außenverbindungen dieses Knotens (siehe B.3)    |

Rückwärtskompatibilität: Knoten ohne `score`/`uplinks` (v1-Pakete) werden
weiterhin akzeptiert; fehlende Felder werden als 0 bzw. `[]` behandelt.

---

### B.2 Score-basierte autonome Rollenwahl

Anstelle fest zugewiesener Rollen wählt das Mesh seine Hierarchie
kontinuierlich selbst — jeder Knoten berechnet seinen eigenen Score und
kündigt ihn im Announce an. Kein Koordinator, keine Wahl, kein Quorum.

```
Score = int(Uptime_h × max(FederationsPartner, 1) × MAX_PEERS) + Uplink-Bonus
```

| Variable          | Beschreibung                                              |
|-------------------|-----------------------------------------------------------|
| `Uptime_h`        | Stunden seit Start, gedeckelt auf 24                      |
| `FederationsPartner` | Aktive Knoten in registry.json (exkl. eigene URL)      |
| `MAX_PEERS`       | Konfigurierter Kapazitätswert (8/16/32 je nach CPU-Kernen)|
| `Uplink-Bonus`    | Bonus für Außenverbindungen (siehe B.3)                   |

**Eigenschaft:** Wenn ein Hochscorer ausfällt, übernimmt automatisch der
nächste — ohne Neustart, ohne Konfigurationsänderung.

Ein Einzelstick ohne Partner hat wegen `max(FederationsPartner, 1)`
**nicht** dauerhaft Score 0 — nur im Startmoment, solange `Uptime_h`
noch 0 ist. Danach wächst sein Score mit der Laufzeit (nach einer
Stunde auf `MAX_PEERS`). Das ist auch richtig so: Ein Stick, der seit
Tagen allein läuft, ist ein besserer Relaispunkt als einer, der gerade
erst eingesteckt wurde. Draft 0.3 behauptete hier Score 0 und
widersprach damit seiner eigenen Formel.

---

### B.3 Transport-Stack und Uplink-Erkennung

Der Genesis-Stick erweitert die in §8 beschriebene Inference-Backend-
Schnittstelle um eine analoge **Transport-Abstraktion** für die Nachrichtenübermittlung.
Alle Transporte implementieren dieselbe Basisklasse:

```python
class BasisTransport(ABC):
    def starten(self) -> bool: ...
    def stoppen(self): ...
    def senden(self, nachricht: OWLPNachricht) -> bool: ...
    def verfuegbar(self) -> bool: ...
    def bandbreite_bytes_s(self) -> int: ...   # Byte/s, nicht bit/s
    def latenz_ms(self) -> int: ...
    def bei_empfang(self, callback): ...       # Empfang ist Callback-basiert
```

Implementierte Transporte (Priorität = Bandbreite):

Die Zahlenspalte gibt zurück, was `bandbreite_bytes_s()` liefert —
**Byte pro Sekunde**. Die bit/s-Angabe daneben dient nur der Einordnung;
sie ist das Achtfache. Draft 0.3 tabellierte bit/s, während der Code
Byte/s zurückgab, und die Ausgabe schrieb „bps" dazu.

| Transport         | `bandbreite_bytes_s()` | ≈ bit/s | `latenz_ms()` | Voraussetzung | Uplink-Bonus |
|-------------------|------------------------|---------|---------------|---------------|--------------|
| `HTTPTransport`   | 1 250 000 | 10 Mbit/s | 10 | LAN / bestehendes Internet | — |
| `StarlinkTransport` | 6 250 000 | 50 Mbit/s | 40 | Starlink-Gateway 192.168.100.1 | +100 |
| `BluetoothTransport` | 27 500 | 220 kbit/s | 50 | `bleak`-Bibliothek, BLE | — |
| `MeshtasticTransport` | 25 | 200 bit/s | 800 | Meshtastic-Gerät USB/Seriell | +20 |
| `PacketRadioTransport` | 37 | 300 bit/s | 5000 | Dire Wolf KISS-TCP :8001 | +50 |

Der `TransportRouter` wählt automatisch den besten verfügbaren Transport.
Uplinks werden alle 60 s neu erkannt und im Announce-Paket aktualisiert.

**Starlink-Erkennung:** Prüfung ob `192.168.100.1` in der Routing-Tabelle
steht (`ip route` / `route print`). Funktioniert ohne Änderung am
Starlink-Gerät und ohne Internetzugang (reicht LAN-Verbindung).

---

### B.4 Kanal-Routing (nationale / globale Reichweite)

Für Nachrichten die über das lokale Netz hinausgehen, definiert der
Genesis-Stick fünf logische Kanäle:

| Kanal        | Reichweite                       | Routing-Mechanismus         |
|--------------|----------------------------------|-----------------------------|
| `local`      | Dieser Stick                     | direkt                      |
| `general`    | Alle Sticks im lokalen Subnetz   | Multicast / WebRTC-Mesh     |
| `viertel`    | Verbundene lokale Sticks         | Federation (registry.json)  |
| `national`   | Alle Sticks mit Ionos-Verbindung | `channel_route` via Ionos   |
| `global`     | Weltweites OWLP-Netz             | `channel_route` via Ionos   |

Nachrichten auf `national` oder `global` werden über die Signaling-API
mit der Aktion `channel_route` weitergeleitet. Der Ionos-Globalknoten
verteilt sie an alle registrierten Föderationspartner.

Schleifen werden durch das Feld `_route_hop=true` verhindert (analog
zu `_fed_hop` bei der Federation) — dasselbe Prinzip wie TTL-Dekrementierung
in §3, jedoch auf Anwendungsebene.

```
Browser → channel_route → Ionos → alle Föderationspartner
                                         ↓
                              channel_route (_route_hop=true)
                                         ↓
                              lokale Peers via relay_messages
```

---

### B.5 v1 ↔ v2 Brücke — Referenzimplementierung (konkretisiert §9)

§9 beschreibt die Brücke als Konzept. Der Genesis-Stick implementiert
sie mit folgender Architektur:

```
[Browser / Handy]         [Gateway-Prozess]          [v2 TCP-Mesh]
       |                        |                          |
  WebRTC DataChannel   v1_webrtc_gateway.js           owlp2d.py
  oder relay_plain  ←→   RealV1Transport          ←→  TCP :4712
       |                    gateway.js                     |
  signaling_server.py     V2Link (§2.1)             owlp2d.py ...
       HTTP :8080          translate.js
```

**Startreihenfolge:**

```bash
python3 owlp2d.py run --tcp-port 4712          # v2-Knoten
python3 signaling_server.py 8080 web/           # v1-Signaling
node run_v1_v2_gateway.js \                     # Brücke
    --signaling http://localhost:8080/signaling.php \
    --owlp-port 4712
```

**Nachrichtenfluss v1 → v2:**

1. Browser-Peer sendet `chat_broadcast` via WebRTC DataChannel an Gateway
   (Fallback: `relay_plain` wenn DataChannel noch nicht offen)
2. `RealV1Transport._poll()` empfängt die Nachricht
3. `translate.v1ToV2()` übersetzt in v2-Envelope (`type: chat_broadcast`,
   `dst: "*"`, `ttl: 8`)
4. `V2Link.send()` schickt length-prefixed JSON Frame (§2.1) an `owlp2d.py`
5. `owlp2d.py` flutet ins v2-Mesh (§6)

**Nachrichtenfluss v2 → v1:**

1. `owlp2d.py` empfängt v2-Envelope von einem Mesh-Knoten
2. `V2Link.onEnvelope` übergibt an Gateway
3. `translate.v2ToV1()` übersetzt in flaches v1-Objekt
4. `broadcastToV1()` sendet via DataChannel an alle verbundenen Browser-Peers;
   Fallback: `relay_plain` für Peers ohne offenen DataChannel

**Privacy-Regel (aus translate.js übernommen):**
`compute_request`-Nachrichten mit `privacy: "private"` verlassen das
v1-Mesh nie — sie werden am Gateway still verworfen. Nur explizit
öffentliche KI-Anfragen gelangen ins v2-Netz.

---

### B.6 Captive Portal (Pi-Hotspot-Modus)

Für den Betrieb als offener Zugangspunkt ohne Vorkenntnisse der Nutzer:

**Setup (`pi_hotspot.sh`):**
- `hostapd`: Offenes WLAN `OWLP-Netz` (kein Passwort) auf `wlan0`
- `dnsmasq`: DHCP `192.168.4.2–20` + alle DNS-Anfragen → `192.168.4.1`
- OWLP-Server auf Port 80 (kein Port im Browser nötig)

**Captive-Portal-Erkennung (`signaling_server.py`):**
Alle Betriebssysteme prüfen nach dem WLAN-Beitritt ob Internet vorhanden ist,
indem sie bekannte URLs abrufen. Der OWLP-Server antwortet statt mit dem
erwarteten `200 OK` / `204 No Content` mit einem `302`-Redirect auf
`/welcome.html`. Das Gerät erkennt das Portal und öffnet automatisch den Browser.

| Betriebssystem | Erkennungs-URL                              |
|----------------|---------------------------------------------|
| Android/Chrome | `/generate_204`                             |
| iOS/macOS      | `/hotspot-detect.html`                      |
| Windows        | `/connecttest.txt`, `/ncsi.txt`             |
| Firefox        | `/success.txt`                              |
| Ubuntu/GNOME   | `/canonical.html`                           |

**Ergebnis:** Nutzer verbinden sich mit `OWLP-Netz` → Betriebssystem
öffnet Browser automatisch → `welcome.html` erscheint. Kein Passwort,
keine manuelle URL-Eingabe.


---

## Langfristige Roadmap

*Dieser Abschnitt beschreibt die Entwicklungsrichtung, keine Zusagen.
Er hält fest, wohin OWLP sich bewegen soll — und warum.*

---

### Der Grundgedanke

> **Ein Protokoll für alle Transportwege.**

OWLP ist weder ein neues Übertragungsmedium noch ein neues
Kryptographie-System. Das Neue ist: dieselbe kryptographische Identität
über alle physikalischen Medien hinweg, mit automatischer Brücke und
eingebautem Rückfall.

Jedes bisherige System bindet Identität an ein Medium:
Telefonnummer → Telefon, IP-Adresse → Internet, Rufzeichen →
Amateurfunk, Node-ID → Meshtastic. OWLP sagt: das Schlüsselpaar bist
du — unabhängig davon, worüber du gerade sendest.

---

### Geplante Transportbrücken

Jeder neue Transportweg ist eine neue `xyz_bridge.py` mit demselben
OWLP-SB-v1-Paket am Ende. Die Brücken werden nach Bedarf gebaut,
nicht nach Plan.

| Brücke | Medium | Aufwand | Status |
|---|---|---|---|
| `meshtastic_bridge.py` | LoRa via Meshtastic | — | ✅ fertig |
| `audio_bridge.py` | Lautsprecher + Mikrofon (FSK-Töne) | gering | ✅ fertig (2026-08-02) |
| `v1_webrtc_gateway.js` | Browser ↔ TCP-Mesh (v1↔v2) | mittel | ✅ fertig (2026-08) |
| `licht_bridge.py` | Fotodiode + GPIO (Licht-Morse) | gering | geplant |
| `gpio_morse_bridge.py` | Kupferdraht, direkt geschaltet | gering | geplant |
| `afsk_bridge.py` | Walkie-Talkie / Kupfer (AFSK-Töne) | mittel | geplant |
| `packet_bridge.py` | Amateurfunk (AX.25 / Dire Wolf KISS) | hoch | Placeholder vorbereitet |
| `reticulum_bridge.py` | Alle Reticulum-Transporte | mittel | geplant (letzter Schritt) |

**Warum Reticulum zuletzt:** Reticulum (github.com/markqvist/Reticulum,
MIT-Lizenz) ist ein ausgereifter Netzwerk-Stack mit ähnlichem Ziel —
kryptographische Identität über beliebige Medien. OWLP und Reticulum
überlappen, ergänzen sich aber auch: OWLP bringt Web-native-Zugang und
Meshtastic-Integration; Reticulum bringt I2P, AX.25 und seinen eigenen
LoRa-Stack (RNode).

Die `reticulum_bridge.py` kommt zuletzt, weil alle eigenen Brücken
zuerst gebaut werden sollen. So entsteht das Verständnis der Medien
aus eigener Erfahrung — und die Reticulum-Brücke wird dann trivial,
weil klar ist was darüber laufen soll. Langfristig ist eine engere
Zusammenarbeit oder Verschmelzung beider Projekte denkbar.

---

### Warum das Paketformat sich nicht ändert

OWLP-SB-v1 (18 Byte Overhead, max 228 Byte gesamt) wurde für LoRa
entworfen — das engste reale Medium. Wer in LoRa passt, passt in
alles: Akustik, Morse, Kupfer, AFSK, Amateurfunk.

Das Breitband-Format (JSON, §3) skaliert aufwärts für schnelle Medien.
Die Brücke wählt automatisch das richtige Format — das Medium
entscheidet, nicht das Protokoll.

---

### Physikalisches Fundament

Alle Transportwege basieren auf demselben Grundprinzip: Ein/Aus.
Kurz/Lang. 1/0.

```
Morse-Telegraph  1837  — Strom ein/aus über Kupfer
Licht-Morsecode  1800s — Licht ein/aus über Luft
AFSK-Modem       1970s — Töne über Funk oder Kupfer
LoRa             2013  — Funk, digitales Chirp-Spreading
FSO-Laser        heute — Licht ein/aus, Gbps-tauglich (= Glasfaser ohne Kabel)
```

Schnellere Elektronik erhöht die Schaltfrequenz auf demselben Medium —
die Kupferleitung unter der Straße trägt heute mit VDSL2 200 MBit/s,
dieselbe Leitung die 1837 Morsecode trug. Das Medium ändert sich nicht;
die Modulation wird besser.

OWLP-SB-v1 läuft über das älteste wie über das modernste dieser
Medien — ohne Anpassung des Formats.

---

### Automatische Morse-Dekodierung

Ein Mensch kann Morselicht lesen. OWLP kann es ebenfalls — eine
Fotodiode misst Lichtimpulse, Software dekodiert die Timing-Muster
(kurz = Punkt, lang = Strich) und übersetzt sie in Text. Kein Mensch
auf der Empfangsseite nötig.

Das System degradiert graceful:

| Szenario | Sender | Empfänger |
|---|---|---|
| Beide haben Strom | OWLP automatisch | OWLP automatisch |
| Nur Empfänger hat Strom | Mensch (Morse) | OWLP automatisch |
| Nur Sender hat Strom | OWLP automatisch | Mensch liest Morse |
| Keiner hat Strom | Mensch (Morse) | Mensch liest Morse |

Das ist kein Notfallplan — das ist das Design.
