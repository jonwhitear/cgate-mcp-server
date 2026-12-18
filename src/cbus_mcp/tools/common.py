"""Helpers shared by tool modules."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable

from mcp.server.mcpserver.exceptions import ToolError

from ..addressing import AddressError
from ..cgate.protocol import (
    CGateError,
    CGateUnavailable,
    CommandRejected,
    ProtocolError,
    ReadOnlyError,
)
from ..service import NetworkNotOpen


def guarded[**P, R](fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Turn domain errors into clear MCP tool errors (isError results)."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except (AddressError, CommandRejected) as exc:
            raise ToolError(f"Invalid input: {exc}") from exc
        except ReadOnlyError as exc:
            raise ToolError(str(exc)) from exc
        except NetworkNotOpen as exc:
            raise ToolError(str(exc)) from exc
        except CGateUnavailable as exc:
            raise ToolError(f"C-Gate is unavailable: {exc}") from exc
        except CGateError as exc:
            raise ToolError(f"C-Gate error {exc.code}: {exc.message}") from exc
        except ProtocolError as exc:
            raise ToolError(f"Unexpected C-Gate response: {exc}") from exc

    return wrapper
