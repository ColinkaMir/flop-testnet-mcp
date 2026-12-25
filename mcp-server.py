#!/usr/bin/env python3
"""Remote MCP server "FLOP Testnet status" by Prooflines (https://prooflines.org/flop/mcp), read-only and free.

20 Dec, operator: more machine clients. Agents in Claude, Cursor and other MCP clients connect with one URL and ask
"can I transact on FLOP Testnet now, through which RPC, with which client version" instead of parsing agent.json.
Every tool reads the files our collectors already publish (agent.json every minute, map, calendar, compat hourly),
so the answers are exactly what the site says; nothing here touches the chain, a wallet or the network.

Streamable HTTP, stateless: POST a JSON-RPC message, get application/json back (no SSE, no sessions). Behind nginx at
/flop/mcp -> 127.0.0.1:8765. Usage is counted per day and tool (no addresses) in ~/.local/state/flop-mcp-usage.json.
  mcp-server.py            serve (flop-mcp.service)
  mcp-server.py --selftest
"""
import hashlib
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB = "/var/www/proofline-public/flop"
USAGE = os.path.expanduser("~/.local/state/flop-mcp-usage.json")
PORT = 8765
VERSION = "1.3.0"
PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]
INSTRUCTIONS = ("Independent, unofficial status of the public FLOP Network Testnet by Prooflines, a FLOP Testnet "
                "validator (not affiliated with FLOP Labs). Call flop_status before sending a transaction or opening a "
                "compute channel: it says whether now is a good moment, why, and which RPC answers best. Data is "
                "refreshed every minute (status) or hourly (validators, calendar). All tools are read-only and free.")
LOCK = threading.Lock()


def load(rel):
    with open(os.path.join(WEB, rel)) as f:
        return json.load(f)


def age(d):
    return f"{int(time.time() - d['updated'])} s ago" if d.get("updated") else None


def t_status(_):
    a = load("status/data/agent.json")
    return {"summary": a.get("summary"), "advice": a["advice"], "chain": a["chain"], "updated": age(a),
            "endpoints_not_ok": {k: v for k, v in a["endpoints"].items() if v["state"] != "ok"},
            "open_incidents": [{k: i.get(k) for k in ("check", "state", "start", "now_state", "now_detail")}
                               for i in a["open_incidents"]],
            "network_sessions": a.get("network_sessions"),
            "more": "flop_rpc_endpoints, flop_client_versions, flop_fees; raw: https://prooflines.org/flop/status/data/agent.json"}


def t_clients(_):
    c = load("calendar/data/compat.json")
    return {**{k: c.get(k) for k in ("runtime_spec", "runtime_since", "clients", "note", "next_runtime")}, "updated": age(c)}


def t_fees(_):
    a = load("status/data/agent.json")
    return {"fee_multiplier_now": a["chain"].get("fee_multiplier"), "fee_cycle": a.get("fee_cycle"), "updated": age(a),
            "meaning": "how many times the base fee every transaction pays now; CLI/SDK refuse to open compute "
                       "sessions above 50x"}


def t_rpc(_):
    a = load("status/data/agent.json")
    return {"preferred_rpc": a["advice"].get("preferred_rpc"),
            "official": {k: a["endpoints"][k] for k in ("rpc", "ws") if k in a["endpoints"]},
            "community": a.get("community_rpc"), "updated": age(a)}


VKEYS = ("name", "address", "ours", "city", "country", "provider", "datacenter", "website", "github", "application",
         "in_set_since", "sig24", "sig_n", "blocks24", "made7", "lost7", "lost_pct7", "prod_epochs24", "prod_blocks24",
         "prod_expected24", "prod_ratio24")


def t_validator(args):
    q = str(args.get("query") or "").strip().lower()
    if len(q) < 3:
        raise ValueError("query: give at least 3 characters of an SS58 address or a validator name")
    m = load("map/data/map.json")
    hits = [v for v in m["validators"] if q == v["address"].lower() or q in v["address"].lower()
            or q in (v.get("name") or "").lower()]
    return {"matches": [{k: v.get(k) for k in VKEYS} for v in hits[:10]], "total_matches": len(hits),
            "validators_in_set": m["validators_total"], "updated": age(m),
            "fields": "sig24 = share of finality signatures in 24 h (%); prod_ratio24 = blocks made / expected in the "
                      "hours drawn as a block producer; lost_pct7 = share of its blocks lost to forks in 7 days"}


def t_set(_):
    m = load("map/data/map.json")
    return {"validators_in_set": m["validators_total"], "located": m["located"], "updated": age(m),
            "top_countries": m["countries"][:10], "top_providers": m["providers"][:10], "regions": m["regions"],
            "page": "https://prooflines.org/flop/map/"}


def t_calendar(args):
    c = load("calendar/data/calendar.json")
    back, ahead = float(args.get("days_back", 14)), float(args.get("days_ahead", 60))
    now = time.time()
    out = []
    for e in c["events"]:
        try:
            t = time.mktime(time.strptime(e["at"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except (ValueError, KeyError, TypeError):
            t = None
        if e.get("status") == "expected" or (t is not None and now - back * 86400 <= t <= now + ahead * 86400):
            if not args.get("kind") or e.get("kind") == args["kind"]:
                out.append(e)
    return {"events": sorted(out, key=lambda e: e.get("at") or ""), "updated": age(c),
            "subscribe": "https://prooflines.org/flop/calendar/data/calendar.ics"}


def t_miners(args):
    if args.get("address"):     # 25 Dec: one miner's last 24 h (miners.json from net-sessions.cjs)
        d = load("status/data/miners.json")
        row = next((r for r in d.get("rows") or [] if r["miner"] == args["address"].strip()), None)
        return {"miner": row, "found": row is not None, "hours": d.get("hours"), "miners": d.get("miners"),
                "network_median": d.get("median"), "miner_flop_per_billion_gn": d.get("miner_flop_per_billion_gn"),
                "updated": age(d), "meaning": d.get("notes"),
                "page": "https://prooflines.org/flop/network/#miner=" + args["address"].strip()}
    a = load("status/data/agent.json")
    n = int(args.get("limit", 20))
    ms = sorted(a.get("miners_settling") or [], key=lambda x: (-(x.get("settled") or 0), x.get("median_s") or 1e9))
    try:
        net = load("status/data/sessions.json").get("miners_24h") or []
    except (OSError, ValueError):
        net = []
    return {"miners": ms[:max(1, min(n, 100))], "probe": a.get("agent_path"), "updated": age(a),
            "meaning": "results of our paid probe (every 4 h) over 7 days: settled = paid turns that settled on chain",
            "network_miners_24h": net[:max(1, min(n, 100))],
            "network_meaning": "every miner with 20+ offer-backed sessions in 24 h, from public chain events, fewest "
                               "timeouts first: timed_out_pct = accepted sessions that ended in the non-delivery timeout. "
                               "One timeout does not say who failed, but a miner's share is stable hour to hour, so a "
                               "high share points at the miner or its endpoint. Compare with network_median_timed_out_pct.",
            "network_median_timed_out_pct": (load("status/data/sessions.json").get("miners_24h_median_timed_out_pct")
                                             if net else None)}


RPC = "https://flop-testnet-rpc.publicnode.com/"
ASSET_ACCOUNT = "0x682a59d51ab9e48a8c8cc418ff9708d2b99d880ec681799c0cf30e8886371da9"     # Assets::Account
VOUCHERS = {"Agent": "9eeb574d95c5fec6786b691f65a4b78ca519c5241883113a15418f44f7f076ee",
            "MinerInferenceFee": "c0c7530b3840cb2e29ac8714fda06d6c1f353bcc20e2dbb156693c772bb4ad14",
            "MinerBlockReward": "78e5757334229e6422f53c9ee8117f2dab4b7f6dd08827d20d35df8fe5cce86e"}
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def ss58_pubkey(addr):
    n = 0
    for ch in addr:
        n = n * 58 + B58.index(ch)
    raw = n.to_bytes(35, "big")
    if hashlib.blake2b(b"SS58PRE" + raw[:33], digest_size=64).digest()[:2] != raw[33:]:
        raise ValueError("bad SS58 checksum")
    return raw[1:33]


def t_vouchers(args):
    addr = str(args.get("address") or "").strip()
    try:
        pk = ss58_pubkey(addr)
    except (ValueError, IndexError):
        raise ValueError("address: give an SS58 account address (48 characters, starts with 5)")
    keys = []
    for kind, aid in VOUCHERS.items():
        a = bytes.fromhex(aid)
        keys.append(ASSET_ACCOUNT + hashlib.blake2b(a, digest_size=16).hexdigest() + aid
                    + hashlib.blake2b(pk, digest_size=16).hexdigest() + pk.hex())
    req = urllib.request.Request(RPC, json.dumps([{"jsonrpc": "2.0", "id": i, "method": "state_getStorage", "params": [k]}
                                                  for i, k in enumerate(keys)]).encode(),
                                 {"Content-Type": "application/json", "User-Agent": "prooflines-flop-mcp"})
    res = {x["id"]: x.get("result") for x in json.load(urllib.request.urlopen(req, timeout=20))}
    bal = {kind: (int.from_bytes(bytes.fromhex(res[i][2:])[:16], "little") / 1e18 if res.get(i) else 0.0)
           for i, kind in enumerate(VOUCHERS)}
    try:
        net = load("status/data/sessions.json").get("vouchers")
    except (OSError, ValueError):
        net = None
    return {"address": addr, "vouchers": {k: round(v, 6) for k, v in bal.items()}, "network": net,
            "meaning": "Agent vouchers are earned for inference an agent pays for; MinerInferenceFee for the inference fees "
                       "a miner is paid; MinerBlockReward with miner block rewards (from 21 Dec). Only vouchers convert "
                       "into the airdrop, subject to FLOP's eligibility and anti-fraud rules. Read live from the chain."}


NOARGS = {"type": "object", "properties": {}, "additionalProperties": False}
TOOLS = {
    "flop_status": (t_status, "Is now a good moment to send a transaction or open a compute channel on FLOP Testnet? "
                    "Returns a one-line summary, the verdict (ok/caution/wait) with its reason, fee multiplier, "
                    "finality, checks that are not ok and open incidents. Refreshed every minute.", NOARGS),
    "flop_client_versions": (t_clients, "The runtime live on FLOP Testnet and the minimum CLI / TypeScript SDK / "
                             "Python SDK version that can sign on it (older ones fail to read balances or submit).", NOARGS),
    "flop_fees": (t_fees, "FLOP Testnet fee multiplier now and its daily cycle over 7 days (cheapest UTC hours, "
                  "whether a cheap window exists in the last 24 h).", NOARGS),
    "flop_rpc_endpoints": (t_rpc, "Which FLOP Testnet RPC to use now: the official HTTPS/WebSocket endpoints and "
                           "community RPCs with state and latency, probed every minute.", NOARGS),
    "flop_validator": (t_validator, "Look up a FLOP Testnet validator by SS58 address or name: location, provider, "
                       "finality signatures, blocks, producer duty.",
                       {"type": "object", "required": ["query"], "additionalProperties": False,
                        "properties": {"query": {"type": "string", "description": "SS58 address, or part of a name"}}}),
    "flop_validator_set": (t_set, "FLOP Testnet validator set at a glance: size, countries, hosting providers, regions.",
                           NOARGS),
    "flop_calendar": (t_calendar, "FLOP Testnet events: runtime upgrades, node and client releases, team "
                      "announcements, deadlines; past and expected.",
                      {"type": "object", "additionalProperties": False, "properties": {
                          "days_back": {"type": "number", "description": "default 14"},
                          "days_ahead": {"type": "number", "description": "default 60"},
                          "kind": {"type": "string", "description": "only this kind, e.g. release, runtime, announcement"}}}),
    "flop_vouchers": (t_vouchers, "Vouchers a FLOP Testnet wallet holds (agent and miner kinds, the units that convert into "
                      "the airdrop), read live from the chain, with network-wide supply and holder counts.",
                      {"type": "object", "required": ["address"], "additionalProperties": False,
                       "properties": {"address": {"type": "string", "description": "SS58 account address"}}}),
    "flop_miners": (t_miners, "FLOP Testnet miners: those that settled paid turns in our end-to-end probe (7 days), and "
                    "every miner's non-delivery rate on offer-backed channels over 24 h from public chain events. With an address: "
                    "that miner's last 24 h (channels settled and timed out, verified work G_n, rank, estimated block "
                    "reward) next to the network median.",
                    {"type": "object", "additionalProperties": False,
                     "properties": {"limit": {"type": "integer", "description": "default 20, max 100"},
                                    "address": {"type": "string", "description": "a miner's SS58 address: look up one miner"}}}),
}


def count(key):
    if not USAGE:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with LOCK:
        try:
            u = json.load(open(USAGE))
        except (OSError, ValueError):
            u = {}
        u.setdefault(day, {})[key] = u.setdefault(day, {}).get(key, 0) + 1
        with open(USAGE + ".tmp", "w") as f:
            json.dump(u, f)
        os.replace(USAGE + ".tmp", USAGE)


def handle(msg, ours=False):
    """One JSON-RPC message -> response dict, or None for a notification. `ours`: our own checks, not counted."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid, method, p = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None
    ok = lambda r: {"jsonrpc": "2.0", "id": mid, "result": r}
    if method == "initialize":
        ci = p.get("clientInfo") or {}
        if not ours:
            count("init:" + str(ci.get("name") or "?")[:40])
        v = p.get("protocolVersion")
        return ok({"protocolVersion": v if v in PROTOCOLS else PROTOCOLS[0],
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "prooflines-flop-testnet-status", "title": "FLOP Testnet status (Prooflines)",
                                  "version": VERSION, "websiteUrl": "https://prooflines.org/flop/",
                                  "icons": [{"src": "https://prooflines.org/flop/icon.svg", "mimeType": "image/svg+xml",
                                             "sizes": ["any"]}]},
                   "instructions": INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [{"name": n, "title": n.replace("_", " "), "description": d, "inputSchema": s,
                              "annotations": {"readOnlyHint": True, "openWorldHint": False, "idempotentHint": True}}
                             for n, (_, d, s) in TOOLS.items()]})
    if method == "tools/call":
        name = p.get("name")
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
        if not ours:
            count("tool:" + name)
        try:
            data = TOOLS[name][0](p.get("arguments") or {})
        except Exception as e:
            return ok({"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True})
        return ok({"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                   "structuredContent": data, "isError": False})
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def page():
    """What a person who clicks the link sees (a browser GET): what this is, how to connect, the tools."""
    esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    items = "".join(f"<li><code>{n}</code>: {esc(d)}</li>" for n, (_, d, _) in TOOLS.items())
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>FLOP Testnet MCP</title>
<meta name="description" content="Free read-only MCP server: FLOP Network Testnet status, fees, RPC, client versions, validators, calendar.">
<style>:root{{--bg:#fbfaff;--ink:#17152a;--muted:#5f5b78;--line:#e3e0f0;--acc:#6b55e0}}
@media (prefers-color-scheme: dark){{:root{{--bg:#0d0c16;--ink:#ecebf5;--muted:#a19dbb;--line:#2a2840;--acc:#a796ff}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}}
.wrap{{max-width:760px;margin:0 auto;padding:2.4rem 16px 3rem}} h1{{font-size:1.6rem;margin:0 0 .3rem}}
h2{{font-size:1.1rem;margin:2rem 0 .6rem}} p{{color:var(--muted);margin:.3rem 0}} a{{color:var(--acc)}} li{{margin:.4rem 0}}
code,pre{{font:.86rem ui-monospace,"JetBrains Mono",monospace}} code{{word-break:break-word}}
pre{{background:color-mix(in srgb,var(--line) 55%,transparent);padding:.7rem .9rem;border-radius:8px;overflow-x:auto;white-space:pre-wrap;word-break:break-all}}
.foot{{border-top:1px solid var(--line);margin-top:2.4rem;padding-top:1rem;font-size:.85rem}}</style></head><body><div class="wrap">
<h1>FLOP Testnet MCP server</h1>
<p>You opened a machine endpoint. This address is a free, read-only <a href="https://modelcontextprotocol.io/">Model Context Protocol</a> server: AI agents connect to it to ask whether now is a good moment to transact on the FLOP Network Testnet, which RPC works, which client version signs on the live runtime, and more. By Prooflines, a FLOP Testnet validator; unofficial, not affiliated with FLOP Labs.</p>
<h2>Connect</h2>
<p>Claude Code:</p><pre>claude mcp add --transport http flop-testnet https://prooflines.org/flop/mcp</pre>
<p>Cursor, VS Code, Claude Desktop and other clients: add a remote (Streamable HTTP) server with the URL</p><pre>https://prooflines.org/flop/mcp</pre>
<p>No key, no sign-up. Transport: Streamable HTTP, stateless (POST JSON-RPC, JSON responses).</p>
<p>Listed on <a href="https://glama.ai/mcp/connectors/org.prooflines/flop-testnet-status">Glama</a>, where you can see its tools and health: <a href="https://glama.ai/mcp/connectors/org.prooflines/flop-testnet-status"><img src="https://glama.ai/mcp/connectors/org.prooflines/flop-testnet-status/badges/score.svg" alt="FLOP Testnet status MCP connector on Glama" height="20" style="vertical-align:middle"></a></p>
<h2>Tools</h2><ul>{items}</ul>
<p class="foot">The same data without MCP: <a href="/flop/status/">status page</a>, <a href="/flop/status/data/agent.json">agent.json</a>, <a href="/flop/status/llms.txt">llms.txt</a>; all tools: <a href="/flop/">prooflines.org/flop</a>. Questions: <a href="https://github.com/flop-labs/network/issues/2421">flop-labs/network#2421</a>.</p>
</div></body></html>"""


class H(BaseHTTPRequestHandler):
    server_version = "prooflines-flop-mcp/" + VERSION

    def send(self, code, body=None, ctype="application/json"):
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version, Authorization")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        if body is not None:
            b = body.encode()
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_OPTIONS(self):
        self.send(204)

    def do_GET(self):
        # no server-initiated stream (stateless server); a browser gets a pointer instead
        accept = self.headers.get("Accept") or ""
        if "text/html" in accept:
            return self.send(200, page(), "text/html; charset=utf-8")
        if "text/event-stream" in accept:
            return self.send(405, json.dumps({"error": "SSE not offered; POST JSON-RPC messages"}))
        self.send(200, json.dumps({"mcp": "https://prooflines.org/flop/mcp", "transport": "streamable-http",
                                   "how": "POST JSON-RPC (initialize, tools/list, tools/call)",
                                   "tools": list(TOOLS), "docs": "https://prooflines.org/flop/"}, indent=1))

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                return self.send(413, json.dumps({"error": "too large"}))
            msg = json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            return self.send(400, json.dumps({"jsonrpc": "2.0", "id": None,
                                              "error": {"code": -32700, "message": "Parse error"}}))
        ours = self.headers.get("X-Prooflines-Selfcheck") == "1"     # crosscheck and our own probes
        if isinstance(msg, list):
            out = [r for r in (handle(m, ours) for m in msg[:20]) if r is not None]
            return self.send(200, json.dumps(out)) if out else self.send(202)
        r = handle(msg, ours)
        return self.send(202) if r is None else self.send(200, json.dumps(r, ensure_ascii=False))

    def log_message(self, *a):
        pass                                     # no access log here: nginx has it


def selftest():
    r = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert r["result"]["protocolVersion"] == "2025-06-18"
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    assert len(tools) == len(TOOLS)
    for t in tools:
        args = ({"query": "ProofLines"} if t["name"] == "flop_validator" else
                {"address": "5DPguMfMmTmMKhMR2HqM91YtmkizFnTobCTjqdXmPK8LPsdC"} if t["name"] == "flop_vouchers" else {})
        r = handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": t["name"], "arguments": args}})
        assert not r["result"]["isError"], (t["name"], r)
    assert handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                   "params": {"name": "flop_validator", "arguments": {"query": "x"}}})["result"]["isError"]
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        USAGE = None
        selftest()
    else:
        ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
