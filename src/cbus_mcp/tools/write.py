"""Write tools. Registered only when READ_ONLY is false; every one is audited.

Each tool that changes stored state reads the current value itself first and returns
``previous`` / ``requested`` / ``applied`` so a restore point exists even if the agent skipped
the read-before-write advice in the descriptions.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from ..addressing import LIGHTING_APP, TRIGGER_APP
from ..audit import audited
from ..cgate.protocol import CGateError, ProtocolError
from ..service import CGateService
from .common import guarded
from .read import Group, Network

WRITE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
SCENE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)


# C-Gate updates its cached level only when the C-Bus network echoes the command, so a read
# straight after a write sees the old value (observed live). Poll briefly instead.
SETTLE_TIMEOUT_S = 2.0
SETTLE_INTERVAL_S = 0.1
RAMP_PEEK_S = 0.5


class SetGroupResult(BaseModel):
    network: int
    group: int
    action: str
    previous_level: int = Field(description="Level read just before the command (0-255)")
    requested_level: int | None = Field(
        description="Level the command asked for; null for terminate"
    )
    applied_level: int = Field(description="Last level observed after the command (0-255)")
    applied_percent: int
    settled: bool | None = Field(
        description="True if applied_level reached requested_level; false if it had not "
        "within the wait (ramp still running, or C-Gate slow to update); null for terminate"
    )
    note: str = ""


class TriggerResult(BaseModel):
    network: int
    group: int
    action: int
    sent: bool
    note: str = "The scene's effect on lights is not read back; check the installation."


class SetTagResult(BaseModel):
    path: str
    previous: str = Field(description="Name before the change: the restore point")
    requested: str
    applied: str = Field(description="Name read back after the change")
    changed: bool
    saved: bool = Field(description="True once PROJECT SAVE succeeded")


def _percent(level: int) -> int:
    return round(level * 100 / 255)


def register_write_tools(mcp: MCPServer, service: CGateService) -> None:
    client, addr = service.client, service.addressing

    async def read_level(address: str) -> int:
        values = await client.get(address, "level")
        if "level" not in values:
            raise ProtocolError(f"no level in response for {address}")
        return int(values["level"])

    async def settle(address: str, target: int) -> tuple[int, bool]:
        """Poll until the level equals ``target`` or SETTLE_TIMEOUT_S passes."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SETTLE_TIMEOUT_S
        while True:
            level = await read_level(address)
            if level == target:
                return level, True
            if loop.time() >= deadline:
                return level, False
            await asyncio.sleep(SETTLE_INTERVAL_S)

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    @guarded
    async def set_group(
        network: Network,
        group: Group,
        action: Annotated[
            Literal["on", "off", "ramp", "terminate"],
            Field(
                description="on=100%, off=0%, ramp=to level over duration_s, terminate=stop a ramp"
            ),
        ],
        level: Annotated[
            int | None, Field(ge=0, le=255, description="Target level 0-255; required for ramp")
        ] = None,
        duration_s: Annotated[
            int | None, Field(ge=0, le=1020, description="Ramp time in seconds (max 17 min)")
        ] = None,
    ) -> SetGroupResult:
        """Switch or ramp a lighting group. This changes a real light.

        Check the current state with get_group_level first and tell the user what you are about
        to change. The result reports the level before (previous_level) and as observed after
        (applied_level); check "settled" and "note", because C-Gate can be slow to report the new
        level and a timed ramp is still in progress when the tool returns.
        """
        if action == "ramp":
            if level is None:
                raise ToolError("Invalid input: level is required when action is ramp")
        elif level is not None or duration_s is not None:
            raise ToolError("Invalid input: level and duration_s are only valid with action=ramp")
        address = addr.group(network, group)
        await service.ensure_open(network)
        requested: int | None = {"on": 255, "off": 0, "terminate": None}.get(action, level)
        async with audited(
            "set_group",
            {
                "network": network,
                "group": group,
                "action": action,
                "level": level,
                "duration_s": duration_s,
            },
        ) as entry:
            previous = await read_level(address)
            settled: bool | None
            note = ""
            if action == "on":
                await client.on(address)
            elif action == "off":
                await client.off(address)
            elif action == "ramp":
                assert level is not None  # noqa: S101 - checked above
                await client.ramp(address, level, duration_s or 0)
            else:
                await client.terminate_ramp(address)
            if action == "terminate":
                await asyncio.sleep(SETTLE_INTERVAL_S * 3)
                applied, settled = await read_level(address), None
                note = "Ramp terminated; applied_level is the level it stopped at."
            elif action == "ramp" and duration_s:
                await asyncio.sleep(RAMP_PEEK_S)
                applied = await read_level(address)
                settled = applied == requested
                note = f"Ramp of {duration_s}s started; applied_level is an in-progress reading."
            else:
                assert requested is not None  # noqa: S101 - on/off/ramp always have a target
                applied, settled = await settle(address, requested)
                if not settled:
                    note = "C-Gate still reports the old level; check the light and re-read it."
            entry.note(previous=previous, requested=requested, applied=applied, settled=settled)
        return SetGroupResult(
            network=network,
            group=group,
            action=action,
            previous_level=previous,
            requested_level=requested,
            applied_level=applied,
            applied_percent=_percent(applied),
            settled=settled,
            note=note,
        )

    @mcp.tool(annotations=SCENE_ANNOTATIONS)
    @guarded
    async def trigger_action(
        network: Network,
        group: Annotated[int, Field(ge=0, le=255, description="Trigger-control group (app 202)")],
        action: Annotated[int, Field(ge=0, le=255, description="Action selector 0-255")],
    ) -> TriggerResult:
        """Fire a trigger-control (application 202) action, which usually runs a scene.

        Use list_triggers to find groups and action names. A scene can change many lights at
        once and its effect is not read back, so confirm with the user before firing it.
        """
        address = addr.group(network, group, TRIGGER_APP)
        await service.ensure_open(network)
        async with audited(
            "trigger_action", {"network": network, "group": group, "action": action}
        ):
            await client.trigger(address, action)
        return TriggerResult(network=network, group=group, action=action, sent=True)

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    @guarded
    async def set_tag(
        network: Network,
        name: Annotated[
            str,
            Field(
                min_length=1, max_length=64, description="New name, no quotes or control characters"
            ),
        ],
        group: Annotated[int | None, Field(ge=0, le=255, description="Group address")] = None,
        unit: Annotated[int | None, Field(ge=0, le=255, description="Unit address")] = None,
        app: Annotated[int, Field(description="Application for a group: 56 or 202")] = LIGHTING_APP,
    ) -> SetTagResult:
        """Rename a group or unit in the C-Gate tag database (give exactly one of group, unit).

        Changes stored configuration. Before calling this, call get_tag for the same group or
        unit and keep its output so the change can be reverted, and tell the user the original
        name before you write. Never rename more than one object per request without
        confirmation. The result returns the previous name; to revert, call set_tag again with
        it. The change is saved to the project (PROJECT SAVE) only after it reads back correctly.
        """
        if (group is None) == (unit is None):
            raise ToolError("Invalid input: give exactly one of group or unit")
        base = (
            addr.group(network, group, app) if group is not None else addr.unit(network, unit or 0)
        )
        await service.ensure_open(network)
        path = f"{base}/TagName"
        async with audited(
            "set_tag", {"network": network, "group": group, "unit": unit, "app": app, "name": name}
        ) as entry:
            previous = await client.db_get(path)
            entry.note(previous=previous, requested=name)
            if previous == name:
                entry.note(applied=previous, saved=False, changed=False)
                return SetTagResult(
                    path=path,
                    previous=previous,
                    requested=name,
                    applied=previous,
                    changed=False,
                    saved=False,
                )
            await client.db_set(path, name)
            applied = await client.db_get(path)
            entry.note(applied=applied)
            if applied != name:
                reverted = False
                if previous:
                    try:
                        await client.db_set(path, previous)
                        reverted = await client.db_get(path) == previous
                    except CGateError:
                        reverted = False
                entry.note(saved=False, reverted=reverted)
                state = "restored" if reverted else "NOT restored"
                raise ToolError(
                    f"Tag read back as {applied!r}, not {name!r}; nothing was saved. "
                    f"Previous name was {previous!r} ({state})."
                )
            try:
                await client.project_save()
            except CGateError as exc:
                entry.note(saved=False)
                raise ToolError(
                    f"The tag changed in C-Gate memory but PROJECT SAVE failed "
                    f"({exc.code} {exc.message}). Previous name was {previous!r}."
                ) from exc
            entry.note(saved=True, changed=True)
        return SetTagResult(
            path=path, previous=previous, requested=name, applied=applied, changed=True, saved=True
        )
