"""Shared runtime state: the C-Gate client, settings and the closed-network gate."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from .addressing import Addressing
from .audit import audited
from .cgate.client import CGateClient
from .cgate.protocol import CGateError, CGateUnavailable
from .config import Settings

log = logging.getLogger("cbus_mcp.service")

_OPEN_CACHE_S = 5.0
_READY_TIMEOUT_S = 3.0


class NetworkNotOpen(Exception):
    """A configured C-Gate network is not open (see docs/protocol-notes.md section 4)."""


class CGateService:
    def __init__(
        self,
        settings: Settings,
        client: CGateClient,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.client = client
        self.addressing = Addressing(settings.cgate_project, frozenset(settings.cgate_networks))
        self._clock = clock
        self._open_until: dict[int, float] = {}

    async def start(self) -> None:
        await self.client.start()

    async def stop(self) -> None:
        await self.client.close()

    async def ensure_open(self, network: int, *, use_cache: bool = True) -> None:
        """Raise NetworkNotOpen unless ``network`` is open.

        With ``auto_open_network`` the server itself issues ``NET OPEN`` for the configured
        network, once, when a read-only check shows it closed. Positive results are cached
        briefly so a burst of tool calls does one ``NET LIST``.
        """
        now = self._clock()
        if use_cache and self._open_until.get(network, 0.0) > now:
            return
        state = await self.client.network_state(network)
        if (state is None or not state.is_open) and self.settings.auto_open_network:
            log.warning("network %s is not open: issuing NET OPEN (auto_open_network)", network)
            async with audited("auto_open_network", {"network": network}):
                await self.client.open_network(network)
            state = await self.client.network_state(network)
        if state is None or not state.is_open:
            detail = "not listed" if state is None else f"{state.state}/{state.interface_state}"
            raise NetworkNotOpen(f"C-Gate network {network} is not open ({detail})")
        self._open_until[network] = now + _OPEN_CACHE_S

    async def readiness(self) -> tuple[bool, dict[str, Any]]:
        """(ready, JSON body) for /readyz.

        Runs a real ``NET LIST`` per configured network every time, bypassing the open-state
        cache: a dead socket must show up now, not when the next keepalive fires. The attempt
        also drives the lazy reconnect, so the probe itself heals the link (subject to backoff).
        """
        networks: dict[str, str] = {}
        ready = True
        for net in sorted(self.settings.cgate_networks):
            try:
                await asyncio.wait_for(self.ensure_open(net, use_cache=False), _READY_TIMEOUT_S)
                networks[str(net)] = "open"
            except NetworkNotOpen:
                networks[str(net)] = "closed"
                ready = False
            except CGateUnavailable, CGateError, TimeoutError:
                networks[str(net)] = "unknown"
                ready = False
        body: dict[str, Any] = {
            "ready": ready,
            "read_only": self.settings.read_only,
            "cgate_connected": self.client.connected,
            "networks": networks,
        }
        return ready, body
