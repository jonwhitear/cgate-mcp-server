# cbus-mcp

An [MCP](https://modelcontextprotocol.io) server that lets an AI agent read and control a
Clipsal C-Bus installation through an existing C-Gate server. It talks to C-Gate's TCP
command port only; it never talks to the C-Bus network or the CNI/PCI directly.

**Status:** under construction (Phase 1 skeleton). No tools exist yet.

## Safety

- Read-only by default: `CBUS_MCP_READ_ONLY` defaults to `true`, so write tools are not
  registered and the C-Gate client refuses any command not on a read allowlist.
- Write tools (when enabled) are annotated as destructive and audit-logged.
- The server is intended for a trusted LAN or VPN, never the public internet. C-Gate's
  command port is unencrypted and authorises clients by source IP (`access.txt`).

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
