#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Manuel Person, InnoBytix-IT
"""
owlp2d.py — OWLP v2 reference node ("Open WebLLM Protocol, native profile")

Single-file, stdlib-only implementation of OWLP-v2-DRAFT-SPEC.md (Draft 0.4).
Implements Class B (mesh node) behavior: framing (§2.1), envelopes (§3),
UDP discovery (§4.1), static peers (§4.2), gossip routing with seen-cache
(§6), learned routes + expanding ring (§6.5), robustness rules (§10.1).

Usage:
  Run a node:   python3 owlp2d.py run --name kitchen --tcp-port 4712
  Ask the mesh: python3 owlp2d.py ask "Hello, who is out there?" --peer 127.0.0.1:4712

No dependencies. Python 3.8+.
License: AGPL-3.0-or-later (siehe LICENSE im Projektwurzelverzeichnis).
"""

import argparse
import asyncio
import json
import os
import random
import socket
import sys
import time
from collections import OrderedDict

# ---------------------------------------------------------------- constants
PROTOCOL        = "owlp-2.0"
MAX_FRAME       = 1024 * 1024      # §2.1  1 MiB frame cap
FRAME_TIMEOUT   = 30               # §10.1(1) seconds to finish a started frame
QUEUE_LIMIT     = 4                # §10.1(3) concurrent inference jobs
RATE_LIMIT      = 60               # §10.1(4) forwarded frames per peer per minute
CONN_CAP        = 64               # §10.1(5) max concurrent TCP connections
SEEN_CACHE_SIZE = 1024             # §6 loop protection
REPLY_TIMEOUT   = 30               # §6.3/§6.5 a seen-entry must outlive this
ROUTE_TTL       = 600              # §6.5 route freshness in seconds
ROUTE_CACHE     = 4096             # §6.5 LRU bound
DEFAULT_TTL     = 8                # §3
RING_FIRST_TTL  = 3                # §6.5(4) expanding ring: first attempt
ANNOUNCE_EVERY  = 30               # §4.1 seconds, plus jitter
UDP_PORT        = 4711             # §4.1


def log(node, msg):
    print(f"[{time.strftime('%H:%M:%S')}] [{node}] {msg}", flush=True)


def new_id(prefix="node"):
    return f"{prefix}-{os.urandom(4).hex()}"


# ---------------------------------------------------------------- backends (§8)
class EchoBackend:
    """Test backend: pretends to think, then echoes the prompt."""
    name = "echo"
    models = ["echo-0"]
    tps = 1000

    async def generate(self, prompt, model, params):
        await asyncio.sleep(0.3)  # simulate work
        return f"ECHO: {prompt}"


class LlamaServerBackend:
    """Talks to a local llama.cpp 'llama-server' over its HTTP API."""
    name = "llama-server"

    def __init__(self, url, model_name="local-gguf", tps=5):
        self.url = url.rstrip("/")
        self.models = [model_name]
        self.tps = tps

    async def generate(self, prompt, model, params):
        import urllib.request
        body = json.dumps({
            "prompt": prompt,
            "n_predict": int(params.get("max_tokens", 256)),
            "temperature": float(params.get("temperature", 0.7)),
        }).encode()

        def call():
            req = urllib.request.Request(
                self.url + "/completion", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode())

        data = await asyncio.get_event_loop().run_in_executor(None, call)
        return data.get("content", "")


class OpenAICompatBackend:
    """Talks to any OpenAI-compatible chat API: OpenAI itself, Google's
    Gemini compat endpoint, Ollama, LM Studio, vLLM, and many others."""
    name = "openai"

    def __init__(self, url, api_key, model, tps=50):
        self.url = url.rstrip("/")
        self.api_key = api_key or ""
        self.models = [model]
        self.tps = tps

    async def generate(self, prompt, model, params):
        import urllib.request
        body = json.dumps({
            "model": model or self.models[0],
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": int(params.get("max_tokens", 512)),
            "temperature": float(params.get("temperature", 0.7)),
        }).encode()

        def call():
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = "Bearer " + self.api_key
            req = urllib.request.Request(
                self.url + "/chat/completions", data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode())

        data = await asyncio.get_event_loop().run_in_executor(None, call)
        return data["choices"][0]["message"]["content"]


class AnthropicBackend:
    """Talks to the Anthropic Messages API (Claude models)."""
    name = "anthropic"

    def __init__(self, api_key, model, tps=50):
        self.api_key = api_key or ""
        self.models = [model]
        self.tps = tps

    async def generate(self, prompt, model, params):
        import urllib.request
        body = json.dumps({
            "model": model or self.models[0],
            "max_tokens": int(params.get("max_tokens", 512)),
            "messages": [{"role": "user", "content": prompt}],
        }).encode()

        def call():
            req = urllib.request.Request(
                "https://api.anthropic.com/v1/messages", data=body,
                headers={"Content-Type": "application/json",
                         "x-api-key": self.api_key,
                         "anthropic-version": "2023-06-01"})
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode())

        data = await asyncio.get_event_loop().run_in_executor(None, call)
        return "".join(b.get("text", "") for b in data.get("content", []))


def make_backend(kind, llama_url, api_url="", api_key="", model=""):
    if kind == "echo":
        return EchoBackend()
    if kind == "llama-server":
        return LlamaServerBackend(llama_url or "http://127.0.0.1:8080")
    if kind == "openai":
        return OpenAICompatBackend(api_url or "https://api.openai.com/v1",
                                   api_key, model or "gpt-4o-mini")
    if kind == "anthropic":
        return AnthropicBackend(api_key, model or "claude-sonnet-4-6")
    return None  # requester-only node


# ---------------------------------------------------------------- framing (§2.1, §10.1)
async def read_frame(reader):
    """One length-prefixed JSON frame. Raises on any violation."""
    # The header needs the timeout too, not just the payload. §10.1(1) used
    # to say "once a length prefix is received" — so a connection that sends
    # three of the four length bytes and then goes quiet was covered by
    # nothing and stayed open forever. At CONN_CAP = 64, sixty-four such
    # connections shut the node to everyone else: exactly the slowloris the
    # rule exists to prevent, one layer earlier than it was worded.
    header = await asyncio.wait_for(                      # §10.1(1)
        reader.readexactly(4), FRAME_TIMEOUT)
    length = int.from_bytes(header, "big")
    if length == 0 or length > MAX_FRAME:                 # §10.1(2)
        raise ValueError(f"frame length {length} out of bounds")
    payload = await asyncio.wait_for(                     # §10.1(1)
        reader.readexactly(length), FRAME_TIMEOUT)
    return json.loads(payload.decode("utf-8"))


def encode_frame(obj):
    payload = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_FRAME:
        raise ValueError("frame too large")
    return len(payload).to_bytes(4, "big") + payload


# ---------------------------------------------------------------- peer link
class Peer:
    def __init__(self, node_id, reader, writer):
        self.node_id = node_id
        self.reader = reader
        self.writer = writer
        self.models = []
        self.tps = 0
        self.rate_window = time.monotonic()
        self.rate_count = 0

    def rate_ok(self):                                    # §10.1(4)
        now = time.monotonic()
        if now - self.rate_window >= 60:
            self.rate_window, self.rate_count = now, 0
        self.rate_count += 1
        return self.rate_count <= RATE_LIMIT

    async def send(self, envelope):
        self.writer.write(encode_frame(envelope))
        await self.writer.drain()


# ---------------------------------------------------------------- the node
class Node:
    def __init__(self, name, tcp_port, udp_port, backend, static_peers,
                 use_udp=True, quiet=False, token=""):
        self.node_id = new_id(name or "node")
        self.token = token
        self.tcp_port = tcp_port
        self.udp_port = udp_port
        self.backend = backend
        self.static_peers = static_peers          # [(host, port)]
        self.use_udp = use_udp
        self.quiet = quiet

        self.peers = {}                           # node_id -> Peer
        self.seen = OrderedDict()                 # msg_id -> (peer_id, ts)   §6.2
        self.routes = OrderedDict()               # src -> (peer_id, ttl, ts) §6.5
        self.pending = {}                         # msg_id -> asyncio.Future
        self.jobs = asyncio.Semaphore(QUEUE_LIMIT)
        self.busy_jobs = 0

    def say(self, msg):
        if not self.quiet:
            log(self.node_id, msg)

    # ---------------- envelopes
    def envelope(self, mtype, body, dst="*", ttl=DEFAULT_TTL, msg_id=None):
        # hops counts upward from 0 (§3). It is what route learning compares,
        # NOT ttl — see learn_route().
        return {"v": 2, "type": mtype, "msg_id": msg_id or os.urandom(4).hex(),
                "src": self.node_id, "dst": dst, "ttl": ttl, "hops": 0,
                "body": body}

    def hello_body(self):
        return {"node_id": self.node_id,
                "capabilities": ["compute"] if self.backend else [],
                "models": self.backend.models if self.backend else [],
                "encodings": ["json"],
                "tps": self.backend.tps if self.backend else 0}

    # ---------------- routing state
    def remember_seen(self, msg_id, peer_id):
        # The cache does two jobs with different lifetimes: deduplication
        # (§6.2, needs to outlive the flood) and reverse-path routing (§6.3,
        # must outlive the *reply* — an inference reply can take tens of
        # seconds). A purely count-bounded ring sized for deduplication
        # silently drops the return path of every slow request on a busy
        # relay. §6.3 therefore requires an entry to survive at least
        # REPLY_TIMEOUT; evicting by age as well as by count is the simplest
        # way to guarantee that.
        now = time.monotonic()
        self.seen[msg_id] = (peer_id, now)
        while len(self.seen) > SEEN_CACHE_SIZE:
            aeltester, (_, ts) = next(iter(self.seen.items()))
            if now - ts < REPLY_TIMEOUT:
                break          # noch jung genug — Rueckweg nicht wegwerfen
            self.seen.popitem(last=False)

    def learn_route(self, src, peer_id, hops):            # §6.5(1)
        """Learn src → peer_id, keeping the SHORTEST observed path.

        Compares `hops` (counts upward), not `ttl`. Draft 0.3 said to keep
        the highest remaining ttl, which is only equivalent to "shortest"
        if every sender starts from the same TTL — and §6.5(4) explicitly
        tells senders not to (expanding ring: try 3, then 8). A node 2 hops
        away sending with ttl 3 arrives with 1 remaining; a node 6 hops away
        sending with ttl 8 arrives with 2. The distant one looked closer and
        the table learned the wrong next hop.

        `hops` is None for a Draft 0.3 sender that does not carry the field.
        Per §3 that is treated as absent, not as 0 — assuming 0 would claim
        every old node as a direct neighbour.
        """
        if src == self.node_id or peer_id is None or hops is None:
            return
        old = self.routes.get(src)
        now = time.monotonic()
        if old is None or hops < old[1] or now - old[2] > ROUTE_TTL:
            self.routes[src] = (peer_id, hops, now)
            self.routes.move_to_end(src)
            while len(self.routes) > ROUTE_CACHE:
                self.routes.popitem(last=False)

    def route_for(self, dst):                             # §6.5(2)
        entry = self.routes.get(dst)
        if entry and time.monotonic() - entry[2] <= ROUTE_TTL:
            peer = self.peers.get(entry[0])
            if peer:
                return peer
        return None

    # ---------------- sending
    async def send_to_peer(self, peer, env):
        try:
            await peer.send(env)
        except Exception:
            await self.drop_peer(peer.node_id, "send failed")

    async def flood(self, env, except_peer=None):
        for pid, peer in list(self.peers.items()):
            if pid != except_peer:
                await self.send_to_peer(peer, env)

    async def dispatch(self, env, arrived_from=None):
        """Route an envelope: unicast if we know the way, else flood."""
        dst = env["dst"]
        if dst != "*":
            peer = self.peers.get(dst) or self.route_for(dst)
            if peer:
                await self.send_to_peer(peer, env)
                return
        await self.flood(env, except_peer=arrived_from)

    # ---------------- receiving (§6 core logic)
    async def handle_envelope(self, env, from_peer):
        pid = from_peer.node_id if from_peer else None
        msg_id, src, dst = env["msg_id"], env["src"], env["dst"]

        # Canonical ordering per §A.3: seen check FIRST, then learn.
        # A duplicate flood copy took a longer path by definition — letting
        # it through to learn_route() would overwrite a good route with a
        # worse one. Draft 0.3's reference implementation learned first.
        if msg_id in self.seen:                           # §6.2 duplicate
            return
        self.remember_seen(msg_id, pid)
        self.learn_route(src, pid, env.get("hops"))       # §6.5(1), passive

        for_me = (dst == self.node_id)
        broadcast = (dst == "*")

        if for_me or broadcast:
            await self.process(env, from_peer)

        if not for_me:                                    # §6.1 forward
            # ttl counts down (how far it may still go), hops counts up
            # (how far it has come). Both move on every hop — see §3.
            env = dict(env,
                       ttl=env.get("ttl", 0) - 1,
                       hops=env.get("hops", 0) + 1)
            if env["ttl"] > 0:
                if from_peer and not from_peer.rate_ok():
                    return                                # §10.1(4) silent drop
                await self.dispatch(env, arrived_from=pid)

    async def process(self, env, from_peer):
        t, body = env["type"], env.get("body", {})

        if t == "hello" and from_peer:
            from_peer.models = body.get("models", [])
            from_peer.tps = body.get("tps", 0)

        elif t == "ping":
            await self.reply(env, "pong", {})

        elif t == "compute_request":
            asyncio.create_task(self.handle_compute(env))

        elif t in ("compute_result", "pong", "error"):
            key = body.get("task_id") or body.get("re") or env["msg_id"]
            fut = self.pending.get(key)
            if fut and not fut.done():
                fut.set_result(env)

        elif t == "pex_share":                            # §4.3
            for p in body.get("peers", []):
                if p.get("node_id") not in self.peers and p.get("host"):
                    asyncio.create_task(
                        self.connect_out(p["host"], p["port"]))

        elif t == "chat_broadcast":                        # §13.4
            who = body.get("sender_name") or env["src"]
            self.say(f"[chat/{body.get('channel', 'general')}] {who}: {body.get('text', '')}")

        elif t == "chat_direct":                           # §13.3
            self.say(f"[chat direkt von {env['src']}] {body.get('text', '')}")

    async def reply(self, request_env, mtype, body, ttl=DEFAULT_TTL):
        env = self.envelope(mtype, body, dst=request_env["src"], ttl=ttl)
        # §6.3 reverse path: prefer the peer the request arrived from
        entry = self.seen.get(request_env["msg_id"])
        peer = self.peers.get(entry[0]) if entry and entry[0] else None
        if peer:
            await self.send_to_peer(peer, env)
        else:
            await self.dispatch(env)

    # ---------------- compute (§8, §10.1(3))
    async def handle_compute(self, env):
        body = env.get("body", {})
        task = body.get("task", {})
        direct = (env["dst"] == self.node_id)

        if not self.backend:
            if direct:
                await self.reply(env, "error",
                                 {"code": "no_model", "re": env["msg_id"]})
            return
        # token gate: protects nodes whose backend costs real money
        if self.token and body.get("token") != self.token:
            if direct:
                await self.reply(env, "error",
                                 {"code": "unauthorized", "re": env["msg_id"]})
            return
        # model targeting: only answer if we serve the requested model
        wanted = body.get("model")
        if wanted and wanted not in self.backend.models:
            if direct:
                await self.reply(env, "error",
                                 {"code": "no_model", "re": env["msg_id"]})
            return
        if self.busy_jobs >= QUEUE_LIMIT:                 # admission control
            if direct:
                await self.reply(env, "error",
                                 {"code": "busy", "re": env["msg_id"]})
            else:
                self.say("queue full — skipping broadcast task")
            return

        self.busy_jobs += 1
        try:
            async with self.jobs:
                prompt = task.get("prompt", "")
                self.say(f"computing task {env['msg_id']} "
                         f"({len(prompt)} chars) from {env['src']}")
                result = await self.backend.generate(
                    prompt, body.get("model"), body.get("params", {}))
        except Exception as e:
            if direct:
                await self.reply(env, "error",
                                 {"code": "backend_error", "re": env["msg_id"]})
            self.say(f"backend error: {e}")
            return
        finally:
            self.busy_jobs -= 1

        await self.reply(env, "compute_result",
                         {"task_id": env["msg_id"], "result": result,
                          "node_id": self.node_id})
        self.say(f"task {env['msg_id']} done, result sent to {env['src']}")

    # ---------------- asking the mesh (§6.5(4) expanding ring)
    async def ask(self, prompt, timeout_first=10, timeout_second=25,
                  model=None, token=""):
        body = {"task": {"type": "generate", "prompt": prompt}, "params": {}}
        if model:
            body["model"] = model
        if token:
            body["token"] = token
        for ttl, timeout in ((RING_FIRST_TTL, timeout_first),
                             (DEFAULT_TTL, timeout_second)):
            env = self.envelope("compute_request", dict(body),
                                dst="*", ttl=ttl)
            fut = asyncio.get_event_loop().create_future()
            self.pending[env["msg_id"]] = fut
            self.remember_seen(env["msg_id"], None)
            self.say(f"asking mesh (ttl={ttl}) ...")
            await self.flood(env)
            try:
                answer = await asyncio.wait_for(fut, timeout)
                return answer
            except asyncio.TimeoutError:
                self.say(f"no answer within {timeout}s at ttl={ttl}")
            finally:
                self.pending.pop(env["msg_id"], None)
        return None

    # ---------------- connection lifecycle
    async def drop_peer(self, node_id, reason=""):
        peer = self.peers.pop(node_id, None)
        if peer:
            self.say(f"peer {node_id} disconnected {('(' + reason + ')') if reason else ''}")
            try:
                peer.writer.close()
            except Exception:
                pass

    async def peer_session(self, reader, writer, initiated):
        """Shared logic for inbound and outbound connections."""
        if len(self.peers) >= CONN_CAP:                   # §10.1(5)
            writer.close()
            return
        try:
            hello = self.envelope("hello", self.hello_body(), ttl=1)
            writer.write(encode_frame(hello))
            await writer.drain()
            first = await asyncio.wait_for(read_frame(reader), FRAME_TIMEOUT)
            if first.get("type") != "hello" or first.get("v") != 2:
                writer.close()
                return
            their_id = first["src"]
            if their_id == self.node_id or their_id in self.peers:
                writer.close()
                return
            peer = Peer(their_id, reader, writer)
            peer.models = first["body"].get("models", [])
            peer.tps = first["body"].get("tps", 0)
            self.peers[their_id] = peer
            self.say(f"peer connected: {their_id} "
                     f"(models={peer.models or '—'}, tps={peer.tps})")
            # §4.3 PEX: tell the newcomer who else we know
            known = [{"node_id": pid, "host": None, "port": None}
                     for pid in self.peers if pid != their_id]
            if known:
                await peer.send(self.envelope("pex_share",
                                              {"peers": known}, ttl=1))
            while True:
                env = await read_frame(reader)
                if not isinstance(env, dict) or env.get("v") != 2:
                    break                                 # §2.1 close on garbage
                await self.handle_envelope(env, peer)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except (asyncio.TimeoutError, ValueError, json.JSONDecodeError) as e:
            self.say(f"protocol violation, closing: {e}")
        finally:
            for pid, p in list(self.peers.items()):
                if p.writer is writer:
                    await self.drop_peer(pid)
            try:
                writer.close()
            except Exception:
                pass

    async def connect_out(self, host, port):
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), 10)
        except Exception:
            return
        asyncio.create_task(self.peer_session(reader, writer, True))

    # ---------------- UDP discovery (§4.1)
    def announce_payload(self):
        return json.dumps({"v": 2, "type": "announce",
                           "node_id": self.node_id,
                           "tcp_port": self.tcp_port,
                           "models": self.backend.models if self.backend else [],
                           "encodings": ["json"]}).encode()

    async def udp_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", self.udp_port))
        sock.setblocking(False)
        loop = asyncio.get_event_loop()

        async def listen():
            while True:
                data, addr = await loop.sock_recvfrom(sock, 4096)
                try:
                    msg = json.loads(data.decode())
                except Exception:
                    continue
                if (msg.get("type") == "announce" and msg.get("v") == 2
                        and msg.get("node_id") not in (self.node_id,)
                        and msg.get("node_id") not in self.peers):
                    self.say(f"discovered {msg['node_id']} at "
                             f"{addr[0]}:{msg['tcp_port']} via UDP")
                    await self.connect_out(addr[0], msg["tcp_port"])

        async def shout():
            while True:
                payload = self.announce_payload()
                for target in ("255.255.255.255", "127.0.0.1"):
                    try:
                        sock.sendto(payload, (target, self.udp_port))
                    except Exception:
                        pass
                await asyncio.sleep(ANNOUNCE_EVERY + random.uniform(0, 10))

        await asyncio.gather(listen(), shout())

    # ---------------- main
    async def run(self):
        server = await asyncio.start_server(
            lambda r, w: self.peer_session(r, w, False),
            "0.0.0.0", self.tcp_port)
        self.say(f"OWLP v2 node up — TCP :{self.tcp_port}"
                 f"{', UDP :' + str(self.udp_port) if self.use_udp else ''}"
                 f", backend={self.backend.name if self.backend else 'none'}")
        tasks = [server.serve_forever()]
        if self.use_udp:
            tasks.append(self.udp_loop())
        for host, port in self.static_peers:
            asyncio.create_task(self.connect_out(host, port))
        await asyncio.gather(*tasks)


# ---------------------------------------------------------------- CLI
def parse_peers(s):
    out = []
    for part in (s or "").split(","):
        part = part.strip()
        if part:
            host, port = part.rsplit(":", 1)
            out.append((host, int(port)))
    return out


def main():
    ap = argparse.ArgumentParser(description="OWLP v2 reference node")
    sub = ap.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="run a mesh node")
    run_p.add_argument("--name", default="node")
    run_p.add_argument("--tcp-port", type=int, default=4712)
    run_p.add_argument("--udp-port", type=int, default=UDP_PORT)
    run_p.add_argument("--no-udp", action="store_true",
                       help="disable UDP discovery (use --peers instead)")
    run_p.add_argument("--peers", default="",
                       help="static peers, e.g. 10.0.0.5:4712,10.0.0.6:4712")
    run_p.add_argument("--backend",
                       choices=["echo", "llama-server", "openai",
                                "anthropic", "none"],
                       default="echo")
    run_p.add_argument("--llama-url", default="http://127.0.0.1:8080")
    run_p.add_argument("--api-url", default="",
                       help="base URL for openai backend "
                            "(default https://api.openai.com/v1)")
    run_p.add_argument("--api-key", default=os.environ.get("OWLP_API_KEY", ""),
                       help="API key (or set env OWLP_API_KEY)")
    run_p.add_argument("--model", default="",
                       help="model name to advertise and use")
    run_p.add_argument("--require-token", default="",
                       help="only accept tasks carrying this token "
                            "(strongly recommended for paid backends)")

    ask_p = sub.add_parser("ask", help="send one task into the mesh")
    ask_p.add_argument("prompt")
    ask_p.add_argument("--peer", required=True, help="entry node host:port")
    ask_p.add_argument("--model", default="",
                       help="only nodes serving this model may answer")
    ask_p.add_argument("--token", default="",
                       help="token for protected nodes")

    args = ap.parse_args()

    if args.cmd == "run":
        backend = make_backend(
            None if args.backend == "none" else args.backend, args.llama_url,
            args.api_url, args.api_key, args.model)
        node = Node(args.name, args.tcp_port, args.udp_port, backend,
                    parse_peers(args.peers), use_udp=not args.no_udp,
                    token=args.require_token)
        try:
            asyncio.run(node.run())
        except KeyboardInterrupt:
            print("\nbye.")

    elif args.cmd == "ask":
        async def do_ask():
            host, port = args.peer.rsplit(":", 1)
            node = Node("ask", 0, 0, None, [], use_udp=False, quiet=False)
            await node.connect_out(host, int(port))
            await asyncio.sleep(0.5)          # let hello complete
            if not node.peers:
                print("Could not reach entry node.", file=sys.stderr)
                sys.exit(1)
            answer = await node.ask(args.prompt,
                                    model=args.model or None,
                                    token=args.token)
            if answer is None:
                print("No node in the mesh answered.", file=sys.stderr)
                sys.exit(2)
            body = answer["body"]
            if answer["type"] == "error":
                print(f"Mesh replied with error: {body.get('code')}")
                sys.exit(3)
            print(f"\n--- answer from {body['node_id']} ---")
            print(body["result"])
        asyncio.run(do_ask())


if __name__ == "__main__":
    main()
