---
name: cbus-openhab-audit
description: Audit C-Bus against openHAB (dead, misnamed, doubled, stale items) and compare switch scenes, using both MCP servers. Read-only.
---

# C-Bus / openHAB audit

Produce a report of where openHAB disagrees with C-Bus, and where switches disagree with each
other about scenes.

Needs this repository's C-Bus MCP server, an MCP server for openHAB, and an openHAB that uses the
C-Bus binding. Tool names below are unprefixed; your client may add a server prefix.

Change nothing. openHAB MCP servers usually have write tools (`set_item`, `manage_item`,
`manage_link`, rule tools), so use only reads, including `manage_link` with `action=get`. Suggest
fixes and let the user decide.

## Collect

1. `list_networks` (includes each network's units), then for each network `list_groups`
   (app 56, `include_levels=true`) and `list_triggers`.
2. `get_things` with `bindingId=cbus`. Things can appear at top level and nested under the network
   bridge; merge both by UID (`total` may not count nested ones).
3. `manage_link` with `action=get`, `channelUID=cbus:` for every link.
4. `get_item` with all linked item names, for label, type, state, tags and groups.
5. `get_unit` on every sensor unit (type `SEN*`), for the groups the unit list omits.

A thing UID ends in the group address. A channel UID has it second to last
(`...:<network>:<group>:level`, `:state` or `:value`). Trigger things refer to application 202,
not lighting.

## Which groups a unit references

A unit's listed `groups` are incomplete. Also count:

- `button_groups` (broadcast and some sensor blocks)
- in `programming_parameters`, hex group fields such as `PIREnablerGroup`, `PECEnablerGroup`,
  `EnableGroupAddress`, `CorridorLinkEnablerGroup` and `CorridorMasterGroup` (`0xff` means none)
- the `logic_groups` in a dimmer or relay's `logic`

## Compare

| Check | Finding |
|---|---|
| Group with no thing or linked item | Unmapped |
| Thing or item whose group is not in C-Bus | Broken mapping |
| Item on a group that no unit references | Possibly dead |
| Item on a sensor enable group whose name does not say "enable" | Misleading and writable: a command can disable the sensor |
| Item on a light limit (logic) group tagged as a light | A tag-based "all lights off" could hold the real light off |
| Other semantic tag that does not fit the device (a heater or fan tagged `Lighting`) | Wrong tag |
| Item or thing name that means something different from the C-Bus name | Naming conflict |
| More than one item on the same channel | Doubled, possibly a leftover |
| Link whose item does not exist | Orphaned link |
| Item state disagreeing with the live C-Bus level | Stale state |
| Trigger group with no thing | Unmapped trigger |

## Judge before reporting

- Corridor links, light-level maintenance and limit groups, mode flags, indicator brightness and
  spare relay channels are often deliberately unmapped or have no output channel. List them
  separately as likely deliberate.
- Different wording for one thing is not a conflict (a room known by a person's name, "fan light"
  for a bedroom light). Report it only when the two names suggest different devices, and do not
  guess which side is right.
- "Possibly dead": a group used by a key, sensor, enabler or broadcast but no output is a virtual
  group, not dead. Before reporting a candidate, read the output units that could drive it, and say
  which units you did not read. Touchscreens and logic units may not be decoded.
- Stale state: re-read both the level and the item just before reporting, since motion and sensor
  groups change quickly. Allow 1% rounding. Skip links whose profile rescales the value (gain or
  offset). A group with a null level and trigger values cannot be compared: list them as not
  checked.
- Beyond the sensors, use `get_unit` only to confirm a specific finding or to answer what a switch
  controls. A touchscreen (`KEYGL*`) returns a very large result, so read it only for a specific
  question.
- C-Bus names and unit wiring come from C-Gate's tag database, which can lag the installed units.

## Compare scenes

Switches can store different scenes for the same trigger. This needs `get_unit` on every key input
unit (type `KEY*`, except `KEYGL*`) and any other unit using application 202.

Group each unit's `scenes` by (`control_app_group`, `action`). Name them from `list_triggers`. For
each pair held by two or more units:

| Check | Finding |
|---|---|
| Same group, different levels | Conflict: the result may depend on which command arrives last |
| Group in some units' scenes but not others | Uneven: covered only if every holding unit responds |

Also flag a scene whose levels contradict its trigger action's name (an "all off" that sets
something above 0).

For every flagged group, not only conflicts, check whether it is a sensor enable or light limit by
reading the sensor's enabler fields or the dimmer's `logic`; the group name may not say. A limit or
enable above 0 turns no light on by itself, so report its actual effect.

- Units sharing a trigger action are expected to respond together. The stored data does not prove
  it, so say it was not tested.
- The server infers the action number from the scene's slot. Action 0 may have no stored scene. If
  an inferred action has no name in `list_triggers`, report the number as unconfirmed.
- The server does not decode which action a key sends, so do not claim a particular switch triggers
  a conflict.
- A scene on a unit with no `control_app_group` is local to that switch: list it, do not compare
  it.
- Touchscreen scenes are not decoded. Say so.

## Report

Lead with findings that affect behaviour (stale, dead, broken, enables, limits, scene conflicts), then naming and
tidy-ups, then likely deliberate items. Give group numbers and item names. State counts (groups,
mapped groups, links) and anything that could not be checked.
