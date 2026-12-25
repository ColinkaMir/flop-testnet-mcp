# FLOP Testnet status — MCP server

Free, read-only [Model Context Protocol](https://modelcontextprotocol.io/) server for the public
**FLOP Network Testnet**, run by [Prooflines](https://prooflines.org/flop/), a FLOP Testnet validator.
Unofficial, not affiliated with FLOP Labs.

Before an agent sends a transaction or opens a compute channel on FLOP Testnet it can ask: is now a good
moment, why, which RPC answers, and which CLI/SDK version signs on the live runtime.

- **Endpoint:** `https://prooflines.org/flop/mcp` (Streamable HTTP, stateless, no key)
- **Registry:** [`org.prooflines/flop-testnet-status`](https://registry.modelcontextprotocol.io/v0.1/servers/org.prooflines%2Fflop-testnet-status/versions/latest)

## Connect

Claude Code:

```
claude mcp add --transport http flop-testnet https://prooflines.org/flop/mcp
```

Cursor, VS Code, Claude Desktop and other clients: add a remote (Streamable HTTP) server with the URL
`https://prooflines.org/flop/mcp`.

## Tools

| Tool | What it answers |
|---|---|
| `flop_status` | Verdict (ok / caution / wait) with its reason, one-line summary, fee multiplier, finality, checks that are not ok, open incidents. Call it before a transaction. |
| `flop_client_versions` | The live runtime and the minimum CLI / TypeScript SDK / Python SDK that can sign on it. |
| `flop_fees` | Fee multiplier now and its daily cycle over 7 days. |
| `flop_rpc_endpoints` | Official and community RPC endpoints with state and latency. |
| `flop_validator` | A validator by SS58 address or name: location, provider, finality signatures, blocks, producer duty. |
| `flop_validator_set` | Set size, countries, hosting providers, regions. |
| `flop_calendar` | Runtime upgrades, node and client releases, team announcements, deadlines. |
| `flop_vouchers` | Vouchers a wallet holds (Agent, MinerInferenceFee, MinerBlockReward), read live from the chain, with network supply and holders. |
| `flop_miners` | Miners that settled paid turns in our end-to-end probe (7 days), and every miner's non-delivery rate over 24 h from public chain events. With `address`: one miner's last 24 h (settled, timed out, verified work G_n, rank, estimated block reward) next to the network median. |

All tools are marked read-only. Nothing here signs, sends or holds funds.

## Where the data comes from

The server reads the files that Prooflines' collectors publish, so its answers are exactly what the
[status page](https://prooflines.org/flop/status/) shows:

- [`agent.json`](https://prooflines.org/flop/status/data/agent.json): endpoints probed every minute,
  finality from our own validator node, fees read from the chain
  ([field guide](https://prooflines.org/flop/status/llms.txt));
- [`map.json`](https://prooflines.org/flop/map/data/map.json): the validator set, hourly;
- [`calendar.json`](https://prooflines.org/flop/calendar/data/calendar.json) and `compat.json`: events and
  client versions for the live runtime, hourly.

## Run it yourself

Python 3.10+, standard library only. It expects those files under `/var/www/proofline-public/flop`
(change `WEB` at the top) and listens on `127.0.0.1:8765` behind a reverse proxy.

```
python3 mcp-server.py --selftest
python3 mcp-server.py
```

Questions or something looks wrong: [flop-labs/network#2421](https://github.com/flop-labs/network/issues/2421).

## License

MIT
