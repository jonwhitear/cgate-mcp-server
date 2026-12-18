"""Read-only MCP tools. All carry readOnlyHint and never send a write command."""

from __future__ import annotations

import logging
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from ..addressing import LIGHTING_APP, TRIGGER_APP
from ..cgate.protocol import BadObjectError, NotSupportedError, OperationFailedError
from ..cgate.xml import UnitInfo
from ..service import CGateService
from .common import guarded

log = logging.getLogger("cbus_mcp.tools")

READ_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

Network = Annotated[int, Field(ge=0, le=255, description="C-Bus network number, e.g. 254")]
Group = Annotated[int, Field(ge=0, le=255, description="Group address 0-255")]
Unit = Annotated[int, Field(ge=0, le=255, description="Unit address 0-255")]

_UNUSED_GROUP = 255


class UnitSummary(BaseModel):
    unit: int
    name: str = Field(description="Unit part name as programmed")
    type: str
    catalogue_number: str
    version: str
    applications: list[int]
    groups: list[int]


class NetworkSummary(BaseModel):
    network: int
    state: str
    interface_state: str
    open: bool
    units: list[UnitSummary]
    applications: list[int]


class GroupInfo(BaseModel):
    group: int
    name: str
    level: int | None = Field(
        default=None,
        description="0-255; only with include_levels, null if C-Gate has no live object",
    )
    percent: int | None = None


class GroupLevel(BaseModel):
    network: int
    group: int
    level: int = Field(description="0-255")
    percent: int


class UnitDetail(BaseModel):
    network: int
    unit: int
    parameters: dict[str, str]


class TriggerAction(BaseModel):
    action: int
    name: str


class TriggerGroup(BaseModel):
    group: int
    name: str
    actions: list[TriggerAction]


class TagValue(BaseModel):
    path: str
    name: str


def _unit_summary(u: UnitInfo) -> UnitSummary:
    return UnitSummary(
        unit=u.address,
        name=u.part_name,
        type=u.unit_type,
        catalogue_number=u.catalogue_number,
        version=u.version,
        applications=list(u.applications),
        groups=list(u.groups),
    )


def _percent(level: int) -> int:
    return round(level * 100 / 255)


def register_read_tools(mcp: MCPServer, service: CGateService) -> None:
    client, addr = service.client, service.addressing

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def list_networks() -> list[NetworkSummary]:
        """List the configured C-Bus networks with their state and the units on each.

        A network that is not open is still listed (open=false) so the problem is visible.
        """
        out: list[NetworkSummary] = []
        for net in sorted(service.settings.cgate_networks):
            state = await client.network_state(net)
            units: list[UnitSummary] = []
            if state is not None and state.is_open:
                units = [_unit_summary(u) for u in (await client.tree_xml(net)).units]
            apps = sorted({a for u in units for a in u.applications})
            out.append(
                NetworkSummary(
                    network=net,
                    state=state.state if state else "unknown",
                    interface_state=state.interface_state if state else "unknown",
                    open=bool(state and state.is_open),
                    units=units,
                    applications=apps,
                )
            )
        return out

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def list_units(network: Network) -> list[UnitSummary]:
        """List the units on a network: address, part name, type, applications and groups."""
        addr.network(network)
        await service.ensure_open(network)
        return [_unit_summary(u) for u in (await client.tree_xml(network)).units]

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def list_groups(
        network: Network,
        app: Annotated[int, Field(description="56 (lighting) or 202 (trigger control)")] = (
            LIGHTING_APP
        ),
        include_levels: Annotated[
            bool, Field(description="Also read each group's current level (one query per group)")
        ] = False,
    ) -> list[GroupInfo]:
        """List the named groups of an application, from the C-Gate tag database."""
        addr.app(app)
        addr.network(network)
        await service.ensure_open(network)
        application = (await client.tag_database(network)).application(app)
        if application is None:
            return []
        groups = [g for g in application.groups if g.address != _UNUSED_GROUP]
        out: list[GroupInfo] = []
        for g in groups:
            info = GroupInfo(group=g.address, name=g.name)
            if include_levels and app == LIGHTING_APP:
                try:
                    values = await client.get(addr.group(network, g.address, app), "level")
                except (BadObjectError, NotSupportedError, OperationFailedError) as exc:
                    # Named in the tag database but C-Gate has no live object for it (seen on a
                    # real install): keep the group, leave the level unknown.
                    log.debug("no level for group %s: %s", g.address, exc)
                else:
                    level = int(values["level"])
                    info.level, info.percent = level, _percent(level)
            out.append(info)
        return out

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def get_group_level(network: Network, group: Group) -> GroupLevel:
        """Read the current level of a lighting group (0-255, with percentage)."""
        address = addr.group(network, group)
        await service.ensure_open(network)
        values = await client.get(address, "level")
        if "level" not in values:
            raise ToolError(f"C-Gate returned no level for group {group}")
        level = int(values["level"])
        return GroupLevel(network=network, group=group, level=level, percent=_percent(level))

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def get_unit(network: Network, unit: Unit) -> UnitDetail:
        """Read every parameter C-Gate holds for a unit (name, type, firmware, groups, state).

        Keep this output before changing a unit's configuration: it is the restore point.
        """
        address = addr.unit(network, unit)
        await service.ensure_open(network)
        return UnitDetail(network=network, unit=unit, parameters=await client.get(address, "*"))

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def list_triggers(network: Network) -> list[TriggerGroup]:
        """List trigger-control (application 202) groups with their named actions."""
        addr.network(network)
        await service.ensure_open(network)
        application = (await client.tag_database(network)).application(TRIGGER_APP)
        if application is None:
            return []
        return [
            TriggerGroup(
                group=g.address,
                name=g.name,
                actions=[TriggerAction(action=a.action, name=a.name) for a in g.actions],
            )
            for g in application.groups
            if g.address != _UNUSED_GROUP
        ]

    @mcp.tool(annotations=READ_ANNOTATIONS)
    @guarded
    async def get_tag(
        network: Network,
        group: Annotated[int | None, Field(ge=0, le=255, description="Group address")] = None,
        unit: Annotated[int | None, Field(ge=0, le=255, description="Unit address")] = None,
        app: Annotated[int, Field(description="Application for a group: 56 or 202")] = (
            LIGHTING_APP
        ),
    ) -> TagValue:
        """Read the tag-database name of a group or a unit (give exactly one of group, unit).

        Keep this output before renaming: it is the restore point.
        """
        if (group is None) == (unit is None):
            raise ToolError("Invalid input: give exactly one of group or unit")
        base = (
            addr.group(network, group, app) if group is not None else addr.unit(network, unit or 0)
        )
        await service.ensure_open(network)
        path = f"{base}/TagName"
        return TagValue(path=path, name=await client.db_get(path))
