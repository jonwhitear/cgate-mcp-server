# cbus-mcp

An [MCP](https://modelcontextprotocol.io) server that lets an AI agent read and control a
Clipsal C-Bus installation through an existing C-Gate server. It talks to C-Gate's TCP
command port only; it never talks to the C-Bus network or the CNI/PCI directly.

**Status:** read and write tools verified against a live C-Gate; container image and Helm chart built (not yet published or deployed).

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

## Tested units

`get_unit` has been run against these units on one live installation with C-Gate 3.8.0. Other
types and firmware versions should return their raw parameters, but the decoded fields are
untested on them.

| Unit type | Catalogue number | Firmware | What `get_unit` decodes beyond the raw parameters |
|---|---|---|---|
| `KEYB2`, `KEYB4` | 5082NL, 5084NL | 2.4, 2.5 | keys to groups, trigger group, local scenes |
| `KEYE1`, `KEYE4` | 5031NMML | 2.4 | keys to groups, trigger group, local scenes |
| `KEYEIR1` | 5031NMMIRL | 2.3 | keys to groups, local scenes |
| `KEY1` | 5031N | 1.2 | keys to groups |
| `KEYGL5` (touchscreen) | 5055EDL | 5.4 | nothing: raw parameters only |
| `SENPIRIA`, `SENPIRIB` | 5751L, 5753L | 1.2, 2.3, 2.4 | block and key groups |
| `SENPILL` | 5753PEIRL | 2.3 | block and key groups |
| `SENPIROA` | 5750WPL | 2.4 | block and key groups |
| `DIMDN8` | L5508D1A | 1.3, 2.7 | channel groups, channel logic |
| `RELDN4`, `RELDN12` | L5504RVF, L5512RVF | 2.7 | channel groups (logic decoder untested: none set) |
| `RELAY4` | 5504RDP | 1.0 | channel groups |
| `RELDF1` (fan controller) | L5501RFCP | 2.6 | channel group, fan settings |
| `PCLOCALU` (PC interface) | 5500PCU | 5.4 | none needed |

The decoding comes from undocumented tag-database parameters and is only partly confirmed
against the hardware. Only some press commands are named, and
sensor timers, light levels and `RELAY4` logic are not decoded. Values
come from C-Gate's tag database, not the unit itself, so they can be out of date.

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

## Container image

```
docker build --build-arg VERSION=0.1.0 -t cbus-mcp .
docker run -d --read-only -p 8080:8080 -e CBUS_MCP_CGATE_HOST=<host> -e CBUS_MCP_CGATE_PROJECT=HOME \
  -e CBUS_MCP_CGATE_NETWORKS=254 -e CBUS_MCP_AUTH_TOKEN=<token> cbus-mcp
# stdio instead: docker run -i --rm -e CBUS_MCP_TRANSPORT=stdio -e CBUS_MCP_CGATE_HOST=<host> ... cbus-mcp
```

The image is Alpine-based and holds only the server: no C-Gate binaries, config, secrets, pip
or package tools. It runs as UID 10001 by default and works as any UID (`--user`, or Kubernetes
`runAsUser`) with a read-only root filesystem. If a runtime forces root (`--user 0`) the server
drops privileges itself, to `CBUS_MCP_UID`/`CBUS_MCP_GID` (integers 1-65534, default 10001),
before doing anything else, and never continues as root; 0 or a non-integer fails startup.
Released images are `jonwhitear/cbus-mcp:vX.Y.Z` (exact and immutable: pin this), `X.Y` (newest
patch of that minor) and `latest`, for linux/amd64 and linux/arm64. In Docker Hub, set the
immutable-tags pattern to `^v[0-9]+\.[0-9]+\.[0-9]+$` so only the exact tags are locked.

## Kubernetes (Helm)

```
kubectl -n <ns> create secret generic cbus-mcp --from-literal=token="$(openssl rand -hex 32)"
helm upgrade --install cbus-mcp charts/cbus-mcp -n <ns> -f my-values.yaml
```

`my-values.yaml` must set `cgate.host`, `cgate.project` and `cgate.networks`, and should pin `image.tag` (see `charts/cbus-mcp/values.example.yaml`). Keep it
out of this repo. The chart never creates the Secret. It deploys one replica with `Recreate`,
a ClusterIP Service `cbus-mcp` on 8080 (selector label `app: cbus-mcp`), liveness on
`/healthz` and readiness on `/readyz`. `readOnly` defaults to true. An optional NetworkPolicy
(egress to C-Gate and DNS only) is off by default.

C-Gate authorises by source IP. From inside a cluster that is normally the pod IP, which is not
stable, so confirm that C-Gate accepts the pod (`/readyz` returns 200 with the network `open`)
and ask the C-Gate owner to widen `access.txt` if it does not.

Releases: push a tag `vX.Y.Z` that matches `appVersion` in `charts/cbus-mcp/Chart.yaml`.
`release.yml` builds the multi-arch image and pushes it to Docker Hub using the repository
secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`.

## Python version

Developed on Python 3.15 with `requires-python >=3.14`. CI runs a 3.14 and 3.15 matrix.
Phase 1 check (2026-12-18): every runtime dependency resolves to binary wheels for Python
3.15 on linux amd64 and arm64 (glibc and musl), so no fallback to 3.14 was needed.

## Agent skill: openHAB audit

[`skills/cbus-openhab-audit`](skills/cbus-openhab-audit/SKILL.md) is a skill that has an agent compare
C-Bus with openHAB using this server and an openHAB MCP server, and report unmapped, misnamed,
doubled and stale items, and compare the scenes different switches store for the same trigger. It
only reads. Copy the folder into your agent's skills directory (for
Claude Code, `~/.claude/skills/`).

## Development

```
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

Probe and fixture tooling is described in [scripts/README.md](scripts/README.md); protocol
findings are in [docs/protocol-notes.md](docs/protocol-notes.md).

## Licence

MIT, see [LICENSE](LICENSE).
