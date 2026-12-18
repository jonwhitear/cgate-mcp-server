# cbus-mcp

An [MCP](https://modelcontextprotocol.io) server that lets an AI agent read and control a
Clipsal C-Bus installation through an existing C-Gate server. It talks to C-Gate's TCP
command port only; it never talks to the C-Bus network or the CNI/PCI directly.

**Status:** under construction. The read tools work against a live C-Gate; write tools, the container image and the Helm chart are not built yet.

## Safety

- Read-only by default: `CBUS_MCP_READ_ONLY` defaults to `true`, so write tools are not
  registered and the C-Gate client refuses any command not on a read allowlist.
- Write tools (when enabled) are annotated as destructive and audit-logged.
- The server is intended for a trusted LAN or VPN, never the public internet. C-Gate's
  command port is unencrypted and authorises clients by source IP (`access.txt`).

## Tools (read-only)

`list_networks`, `list_units`, `list_groups`, `get_group_level`, `get_unit`, `list_triggers`,
`get_tag`. All carry `readOnlyHint`. Inputs are structured (`network`, `group`, `unit`), never
raw C-Gate addresses, and are validated before anything is sent. Lighting (app 56) and trigger
control (app 202) only.

## Configuration

Environment variables, prefix `CBUS_MCP_`:

| Variable | Default | Notes |
|---|---|---|
| `CGATE_HOST` | required | C-Gate host or IP |
| `CGATE_PORT` | `20023` | plain command port |
| `CGATE_PROJECT` | required | e.g. `HOME` |
| `CGATE_NETWORKS` | required | comma list, e.g. `254`; tools reject any other network |
| `CGATE_TIMEOUT_S` | `10` | per-command timeout |
| `READ_ONLY` | `true` | when true no write command is ever sent (see below) |
| `AUTO_OPEN_NETWORK` | `false` | let the server itself issue `NET OPEN` for a configured network it finds closed (needs C-Gate Admin access) |
| `TRANSPORT` | `http` | `http` (Streamable HTTP) or `stdio`; `--transport` flag overrides |
| `AUTH_TOKEN` | required for `http` | bearer token; the server refuses to start without it. Not used for `stdio` |
| `HTTP_HOST` / `HTTP_PORT` | `0.0.0.0` / `8080` | http only |
| `ALLOWED_HOSTS` | empty | comma list of Host headers; non-empty turns on DNS-rebinding protection |
| `LOG_LEVEL` | `INFO` | |

`READ_ONLY` is enforced twice: write tools are not registered, and the C-Gate client refuses
any command not on a fail-closed read allowlist before it writes a byte to the socket.
`GET /healthz` is liveness. `GET /readyz` runs a real `NET LIST` per configured network and
returns 200 only if every network is open; its JSON body includes `"read_only"`.

## Running

stdio, for a local Claude Code (no token needed; the process that spawns it is the trust boundary):

```
claude mcp add cbus -e CBUS_MCP_CGATE_HOST=<host> -e CBUS_MCP_CGATE_PROJECT=HOME \
  -e CBUS_MCP_CGATE_NETWORKS=254 -- uv run --directory /path/to/cgate-mcp-server \
  python -m cbus_mcp --transport stdio
```

http, behind a bearer token (LAN or VPN only, never the public internet):

```
CBUS_MCP_AUTH_TOKEN=... CBUS_MCP_CGATE_HOST=<host> CBUS_MCP_CGATE_PROJECT=HOME \
  CBUS_MCP_CGATE_NETWORKS=254 uv run python -m cbus_mcp
claude mcp add --transport http cbus http://<addr>:8080/mcp --header "Authorization: Bearer <token>"
```

C-Gate authorises clients by source IP (`access.txt`). Reading needs Monitor access;
the later write tools need Operate, and `PROJECT SAVE` needs Admin.

## Python version

Developed on Python 3.15 with `requires-python >=3.14`. CI runs a 3.14 and 3.15 matrix.
Phase 1 check (2026-12-18): every runtime dependency resolves to binary wheels for Python
3.15 on linux amd64 and arm64 (glibc and musl), so no fallback to 3.14 was needed.

## Development

```
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

Probe and fixture tooling is described in [scripts/README.md](scripts/README.md); protocol
findings are in [docs/protocol-notes.md](docs/protocol-notes.md).

## Licence

MIT, see [LICENSE](LICENSE).
