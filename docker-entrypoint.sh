#!/bin/sh
# Drops privileges when started as root, then execs the server.
# Nothing here may write to stdout: with CBUS_MCP_TRANSPORT=stdio it is the JSON-RPC channel.
set -eu

warn() { echo "docker-entrypoint: $*" >&2; }
die() { warn "$*"; exit 2; }

valid_id() { # integer 1-65534, digits only
    case "$1" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "$1" -ge 1 ] && [ "$1" -le 65534 ]
}

if [ -n "${CBUS_MCP_UID:-}" ]; then
    valid_id "$CBUS_MCP_UID" || die "CBUS_MCP_UID must be an integer 1-65534 (got '$CBUS_MCP_UID')"
fi
if [ -n "${CBUS_MCP_GID:-}" ]; then
    valid_id "$CBUS_MCP_GID" || die "CBUS_MCP_GID must be an integer 1-65534 (got '$CBUS_MCP_GID')"
fi

if [ "$(id -u)" = "0" ]; then
    uid="${CBUS_MCP_UID:-10001}"
    gid="${CBUS_MCP_GID:-$uid}"
    exec setpriv --reuid="$uid" --regid="$gid" --clear-groups -- python -m cbus_mcp "$@"
fi

# Already non-root: the runtime chose the user and the variables cannot change it.
if [ -n "${CBUS_MCP_UID:-}" ] && [ "$CBUS_MCP_UID" != "$(id -u)" ]; then
    warn "started as uid $(id -u); ignoring CBUS_MCP_UID=$CBUS_MCP_UID (set the user in the runtime)"
fi
if [ -n "${CBUS_MCP_GID:-}" ] && [ "$CBUS_MCP_GID" != "$(id -g)" ]; then
    warn "started as gid $(id -g); ignoring CBUS_MCP_GID=$CBUS_MCP_GID (set the group in the runtime)"
fi
exec python -m cbus_mcp "$@"
