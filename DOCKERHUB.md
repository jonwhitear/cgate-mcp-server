# cbus-mcp

An [MCP](https://modelcontextprotocol.io) server that lets an AI agent (Claude Code, Claude
Desktop, or any MCP client) read and control a **Clipsal C-Bus** installation through an
existing **C-Gate** server.

It speaks only to C-Gate's TCP command port. It never talks to the C-Bus network or the
CNI/PCI directly, and it does not include or replace C-Gate.

**Read-only by default.** Write tools are not even registered unless you turn them on.

Source, docs and Helm chart: https://github.com/jonwhitear/cgate-mcp-server

## What it can do

| Tool | Purpose | Mode |
|---|---|---|
| `list_networks`, `list_units`, `get_unit` | Networks, units and every parameter C-Gate holds for a unit | read |
| `list_groups`, `get_group_level`, `get_tag` | Named lighting groups, current levels, tag-database names | read |
| `list_triggers` | Trigger-control groups and their named actions (scenes) | read |
| `set_group` | Switch, ramp or terminate a lighting group | write |
| `trigger_action` | Fire a trigger-control action (scene) | write |
| `set_tag` | Rename a group or unit in the C-Gate tag database | write |

Lighting (application 56) and trigger control (application 202) are supported.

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

## Safety

- `CBUS_MCP_READ_ONLY` defaults to `true`. In that mode the C-Gate client refuses any command
  that is not on a fail-closed read allowlist before it writes a byte to the socket.
- Write tools carry the MCP `destructiveHint`, so clients ask before running them.
- Every write is audit-logged as JSON (what, by which tool, the exact C-Gate command, the
  previous and resulting values). Config writes return the previous value as a restore point.
- Inputs are validated: configured networks only, bounded numbers, no injection into commands.
- The HTTP transport requires a bearer token and refuses to start without one. Run it on a
  trusted LAN or VPN only, never on the public internet: C-Gate's command port is unencrypted
  and authorises clients by source IP.

## Quick start

```
docker run -d --read-only -p 8080:8080 \
  -e CBUS_MCP_CGATE_HOST=<c-gate host> \
  -e CBUS_MCP_CGATE_PROJECT=<project name> \
  -e CBUS_MCP_CGATE_NETWORKS=<network number> \
  -e CBUS_MCP_AUTH_TOKEN=<a long random token> \
  jonwhitear/cbus-mcp:v0.1.5
```

Then point an MCP client at it:

```
claude mcp add --transport http cbus http://<host>:8080/mcp \
  --header "Authorization: Bearer <token>"
```

For a local client without HTTP, use stdio (no token needed; the process that starts it is
the trust boundary):

```
docker run -i --rm -e CBUS_MCP_TRANSPORT=stdio \
  -e CBUS_MCP_CGATE_HOST=<c-gate host> -e CBUS_MCP_CGATE_PROJECT=<project> \
  -e CBUS_MCP_CGATE_NETWORKS=<network> jonwhitear/cbus-mcp:v0.1.5
```

`GET /healthz` is liveness. `GET /readyz` returns 200 only when C-Gate is reachable and every
configured network is open.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `CBUS_MCP_CGATE_HOST` | required | C-Gate host or IP |
| `CBUS_MCP_CGATE_PORT` | `20023` | plain command port |
| `CBUS_MCP_CGATE_PROJECT` | required | C-Gate project name |
| `CBUS_MCP_CGATE_NETWORKS` | required | comma list; other networks are rejected |
| `CBUS_MCP_READ_ONLY` | `true` | set `false` to enable the write tools |
| `CBUS_MCP_AUTO_OPEN_NETWORK` | `false` | let the server issue `NET OPEN` for a closed configured network |
| `CBUS_MCP_TRANSPORT` | `http` | `http` (Streamable HTTP) or `stdio` |
| `CBUS_MCP_AUTH_TOKEN` | required for `http` | bearer token |
| `CBUS_MCP_ALLOWED_HOSTS` | empty | Host allowlist for `/mcp` |
| `CBUS_MCP_UID` / `CBUS_MCP_GID` | `10001` | only if the container is forced to run as root: drop to this user (1-65534) |

## The image

- Multi-arch: `linux/amd64` and `linux/arm64`. `vX.Y.Z` is an exact, immutable release: pin
  this. `X.Y` follows the newest patch of that minor version, and `latest` the newest release.
- Alpine-based, with no pip or package tools left in it. Runs as a non-root user (10001) and
  works as any UID with a read-only root filesystem. Contains only the server: no C-Gate,
  no configuration, no secrets.
- Needs C-Gate to accept the container's source IP (C-Gate's `access.txt`).

## Kubernetes

A generic Helm chart is in the repository under `charts/cbus-mcp`. Keep your site-specific
values in your own deployment repo.

MIT licensed. Not affiliated with Clipsal or Schneider Electric.
