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


class SceneGroupLevel(BaseModel):
    group: int
    level: int = Field(description="Target level 0-255 when this scene is recalled")
    percent: int
    name: str | None = Field(
        default=None, description="Tag-database name of this group, if it has one"
    )


class Scene(BaseModel):
    action: int = Field(
        description="Action number on control_app_group that recalls this scene. Confirmed by "
        "decoding slot position (action = slot index + 1) and cross-checked against live group "
        "levels observed after firing trigger_action with that exact action number. Action 0 "
        "was not exercised in that check and may not use a stored slot at all."
    )
    groups: list[SceneGroupLevel]


class UnitDetail(BaseModel):
    network: int
    unit: int
    parameters: dict[str, str]
    programming_parameters: dict[str, str] = Field(
        default_factory=dict,
        description="Raw <PP> name=value pairs from the tag database (DBGETXML), as C-Gate "
        "returns them (hex strings, space-separated for arrays). Undocumented and unit-type "
        "specific; empty if the unit has none. control_app_group and button_groups below "
        "decode the two fields of this block known to matter for scene/button wiring.",
    )
    control_app_group: int | None = Field(
        default=None,
        description="Group address on the unit's secondary application (commonly Trigger "
        "Control/202) that a control/scene button on this unit fires into, decoded from the "
        "ControlAppGroupAddress programming parameter. Null if none is assigned.",
    )
    control_app_group_name: str | None = Field(
        default=None,
        description="Tag-database name of control_app_group on the unit's secondary "
        "application, if there is one.",
    )
    button_groups: list[int] = Field(
        default_factory=list,
        description="Lighting (app 56) group address per key/button/output slot, decoded from "
        "the GroupAddress programming parameter; 255 means that slot is unused. Index = key "
        "number - 1 (key 1 is index 0), confirmed by a differential test on a KEYB2 unit; not "
        "yet verified on other unit/key-count types. See docs/spike-unit-programming.md 6.1.",
    )
    scenes: list[Scene] = Field(
        default_factory=list,
        description="The unit's locally stored scenes (up to 4 on units seen so far), decoded "
        "from the SceneTable/SceneTablePointer programming parameters. Each scene is recalled by "
        "an action number on control_app_group (see Scene.action). Only slots with real "
        "(non-padding) data are included: the number of listed pointer slots is not itself a "
        "reliable count, two units with the same pointer pattern can have different numbers of "
        "configured scenes. See docs/spike-unit-programming.md 6.2.",
    )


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


def _pp_byte(raw: str | None) -> int | None:
    """First hex byte of a PP value, e.g. ``"0x7"`` -> 7. None if missing or malformed."""
    if not raw:
        return None
    try:
        return int(raw.split()[0], 16)
    except ValueError, IndexError:
        return None


def _pp_byte_list(raw: str | None) -> list[int]:
    """All hex bytes of a PP array value. [] if missing, empty, or any token is malformed."""
    if not raw:
        return []
    try:
        return [int(tok, 16) for tok in raw.split()]
    except ValueError:
        return []


def _pp_secondary_application(raw: str | None) -> int | None:
    """Second byte of the PP ``Application`` field (primary, secondary). None if unassigned."""
    bytes_ = _pp_byte_list(raw)
    app = bytes_[1] if len(bytes_) >= 2 else None
    return None if app == _UNUSED_GROUP else app


def _scene_slots(
    pointer_raw: str | None, table_raw: str | None
) -> list[tuple[int, list[tuple[int, int]]]]:
    """[(action_number, [(group, level), ...]), ...] for slots that actually hold data.

    SceneTablePointer lists byte offsets of up to 4 slots in SceneTable; the number of non-0xff
    pointer entries is NOT a reliable count of configured scenes (seen on real units of the same
    model: identical pointer patterns, different amounts of real data) - only a slot whose bytes
    are not all 0xff is counted as a scene. action = slot index + 1 (slot 0 = action 1), confirmed
    by decoding against live-observed group levels after firing that action; action 0 untested.

    A slot's size is not fixed: it runs from its own offset to the next valid pointer's offset
    (20 bytes was only ever observed because 4 pointers were evenly spaced; a unit with just one
    valid pointer has no such boundary and its slot can run to the end of the table).
    """
    pointers = _pp_byte_list(pointer_raw)
    table = _pp_byte_list(table_raw)
    if not pointers or not table or pointers[0] == _UNUSED_GROUP:
        return []
    valid = [(slot, p) for slot, p in enumerate(pointers) if p != _UNUSED_GROUP]
    base = valid[0][1]
    out: list[tuple[int, list[tuple[int, int]]]] = []
    for i, (slot, pointer) in enumerate(valid):
        start = pointer - base
        end = (valid[i + 1][1] - base) if i + 1 < len(valid) else len(table)
        chunk = table[start:end]
        pairs = list(zip(chunk[0::2], chunk[1::2], strict=False))
        entries = [
            (g, lvl) for g, lvl in pairs if not (g == _UNUSED_GROUP and lvl == _UNUSED_GROUP)
        ]
        if entries:
            out.append((slot + 1, entries))
    return out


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

        Also decodes button/scene wiring from the tag database's programming parameters, where
        present: control_app_group (which trigger/scene a control button fires), button_groups
        (lighting group per button/output slot), and scenes (groups and levels this unit's local
        scene sets when recalled). See docs/spike-unit-programming.md for how these were worked
        out and their limits.

        Keep this output before changing a unit's configuration: it is the restore point.
        """
        address = addr.unit(network, unit)
        await service.ensure_open(network)
        parameters = await client.get(address, "*")

        db = await client.tag_database(network)
        unit_tag = next((u for u in db.units if u.address == unit), None)
        pp = unit_tag.parameters if unit_tag else {}

        control_app_group = _pp_byte(pp.get("ControlAppGroupAddress"))
        if control_app_group == _UNUSED_GROUP:
            control_app_group = None
        control_app_group_name = None
        if control_app_group is not None:
            secondary_app = _pp_secondary_application(pp.get("Application"))
            application = db.application(secondary_app) if secondary_app is not None else None
            if application is not None:
                group = next(
                    (g for g in application.groups if g.address == control_app_group), None
                )
                control_app_group_name = group.name if group else None

        lighting_app = db.application(LIGHTING_APP)
        lighting_names = {g.address: g.name for g in lighting_app.groups} if lighting_app else {}
        scenes = [
            Scene(
                action=action,
                groups=[
                    SceneGroupLevel(
                        group=g, level=lvl, percent=_percent(lvl), name=lighting_names.get(g)
                    )
                    for g, lvl in entries
                ],
            )
            for action, entries in _scene_slots(pp.get("SceneTablePointer"), pp.get("SceneTable"))
        ]

        return UnitDetail(
            network=network,
            unit=unit,
            parameters=parameters,
            programming_parameters=pp,
            control_app_group=control_app_group,
            control_app_group_name=control_app_group_name,
            button_groups=_pp_byte_list(pp.get("GroupAddress")),
            scenes=scenes,
        )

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
