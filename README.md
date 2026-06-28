# OWLP - Open WebLLM Protocol

**A discovery and mesh-networking standard for browser-native AI nodes.**

OWLP enables browsers running local LLMs via [WebLLM](https://github.com/mlc-ai/web-llm) to automatically discover each other, form a peer-to-peer compute mesh, and delegate inference tasks -- without any central infrastructure beyond an optional bootstrap server.

---

## The Problem

Every browser running WebLLM is an isolated compute island. There is no standard way for two browsers to:
- announce that they are running a local model
- discover each other
- delegate inference to one another
- survive the shutdown of any single server

OWLP solves this.

---

## How It Works

### 1. Discovery -- `/.well-known/webllm-node.json`

Any web server hosting a WebLLM-powered application publishes a JSON file at the well-known path:

```
https://your-domain.com/.well-known/webllm-node.json
```

```json
{
  "protocol": "owlp-1.0",
  "name": "My WebLLM Node",
  "signaling": "https://your-domain.com/signaling.php",
  "models": ["SmolLM2-1.7B", "Llama-3.2-1B"]
}
```

Any OWLP crawler scanning the web can find this node and add it to its registry.

### 2. Signaling -- WebRTC Handshake Endpoint

Each node exposes a lightweight signaling endpoint that coordinates WebRTC peer connections:

| Action | Method | Description |
|--------|--------|-------------|
| `?action=register` | POST | Join the mesh, receive a peer ID |
| `?action=peers` | GET | List active peers |
| `?action=offer` | POST | Send WebRTC offer to a peer |
| `?action=answer` | POST | Send WebRTC answer to a peer |
| `?action=ice` | POST | Send ICE candidate |
| `?action=poll` | POST | Fetch pending messages |
| `?action=heartbeat` | POST | Keep registration alive |
| `?action=stats` | GET | Node statistics (used by crawlers) |
| `?action=leave` | POST | Gracefully disconnect |

Stats response (used by OWLP crawlers to validate a node):
```json
{ "ok": true, "total_peers": 3, "compute_nodes": 2, "timestamp": 1735000000 }
```

### 3. P2P Mesh -- After the Handshake

Once two peers exchange SDP via the signaling server, all communication is direct browser-to-browser via WebRTC DataChannels. The signaling server sees nothing after the handshake.

**Peer Exchange (PEX):** On connect, peers share their known peer lists. New connections use relay signaling through existing peers -- the signaling server is not needed for subsequent connections.

**Relay Signaling:** Peer A wants to connect to Peer C, but only knows Peer B. A sends the SDP offer through B to C. B forwards it blindly. Once A and C are directly connected, B is out of the loop.

**Result:** One server contact bootstraps an unlimited mesh.

### 4. Failover and Promotion

OWLP clients cache all known signaling servers locally (localStorage). On startup, they attempt each server in sequence with a 5-second timeout. The first to respond becomes the active bootstrap server for that session. If the primary server goes permanently offline, any self-hosted OWLP node transparently takes over.

---

## Network Topology

OWLP supports three types of participants:

```
Pillar 1: SELF-HOSTERS
  Own server + own signaling endpoint
  Publish /.well-known/webllm-node.json
  Discovered automatically by OWLP crawlers
  Form the decentralized backbone

Pillar 2: WEB USERS
  Visit an OWLP-enabled web app (no install required)
  Connect via the app's bootstrap signaling server
  Entry point for non-technical users

Pillar 3: EXTENSION USERS
  Install a browser extension (1 click)
  Auto-join via bootstrap server on install
  Grow the compute mesh with every installation
```

If Pillar 2 goes offline: Pillar 3 clients fail over to cached Pillar 1 nodes.
If a Pillar 1 node goes offline: crawlers remove it within 12 hours.
As Pillar 3 grows: more compute in the mesh, zero additional server cost.

---

## Reference Implementation

A working implementation is live at **https://innobytix-it.de/ilija_wasm**

Source files in this repo:

- [`examples/webllm-node.json`](examples/webllm-node.json) -- well-known discovery file
- [`examples/signaling.php`](examples/signaling.php) -- PHP signaling server (shared hosting compatible, no dependencies)
- [`examples/network.js`](examples/network.js) -- client-side mesh (vanilla JS, no build step)

---

## Quick Start

**Add your node to the OWLP network:**

1. Copy `examples/signaling.php` to your web server
2. Create `/.well-known/webllm-node.json` (see format above)
3. In your WebLLM app, initialize the network client pointing at your signaling endpoint
4. Submit a PR to add your node to `registry.json` (optional -- crawlers will find you)

**Join from a browser extension:**

Point `SIGNALING_URL` in `network.js` to any active OWLP node. The client auto-registers, discovers peers via PEX, and becomes part of the compute mesh immediately.

---

## Protocol Version

Current: **owlp-1.0**

The `protocol` field in `webllm-node.json` must match `owlp-1.0` for a node to be recognized by OWLP crawlers.

---

## Why OWLP?

| Without OWLP | With OWLP |
|---|---|
| Each WebLLM app is isolated | Any WebLLM app can join a global mesh |
| Compute is wasted on idle browsers | Idle browsers contribute compute to others |
| One server going down kills the network | Any node can bootstrap the whole network |
| Discovery requires manual configuration | Crawlers find and register nodes automatically |
| Server costs scale with users | Server costs stay near zero as the mesh grows |

---

## Contributing

OWLP is an open community standard. Contributions welcome:

- Implement OWLP in your WebLLM project
- Add your node to `registry.json` via pull request
- Improve the specification
- Build crawlers, monitoring tools, or visualizations

---

## License

MIT
