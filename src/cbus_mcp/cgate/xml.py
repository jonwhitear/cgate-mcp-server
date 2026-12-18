"""Parsing of TREEXML and DBGETXML responses into dataclasses."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET  # noqa: S405 - C-Gate is a trusted LAN peer

from .protocol import ProtocolError, ResponseLine

_XML_LINE_CODE = 347


def xml_text(lines: list[ResponseLine]) -> str:
    """Join the ``347-`` payload lines of a 343/347/344 response into one XML string."""
    return "".join(line.text for line in lines if line.code == _XML_LINE_CODE)


def _parse(text: str) -> ET.Element:
    if not text.strip():
        raise ProtocolError("empty XML response")
    try:
        root = ET.fromstring(text)  # noqa: S314 - see import note
    except ET.ParseError as exc:
        raise ProtocolError(f"invalid XML from C-Gate: {exc}") from exc
    for el in root.iter():  # drop any xmlns so callers can use plain names
        el.tag = el.tag.rpartition("}")[2]
    return root


def _text(el: ET.Element, name: str) -> str:
    child = el.find(name)
    return (child.text or "") if child is not None else ""


def _ints(value: str) -> list[int]:
    return [int(p) for p in re.findall(r"\d+", value)]


# ---------------------------------------------------------------------------
# TREEXML
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UnitInfo:
    address: int
    unit_type: str
    catalogue_number: str
    version: str
    serial: str
    part_name: str
    applications: tuple[int, ...]
    groups: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class NetworkTree:
    units: tuple[UnitInfo, ...]


def parse_tree_xml(lines: list[ResponseLine]) -> NetworkTree:
    root = _parse(xml_text(lines))
    units = tuple(
        UnitInfo(
            address=int(_text(u, "Address")),
            unit_type=_text(u, "Type"),
            catalogue_number=_text(u, "CatalogueNumber"),
            version=_text(u, "Version"),
            serial=_text(u, "SerialNo"),
            part_name=_text(u, "PartName").strip(),
            applications=tuple(a for a in _ints(_text(u, "Application")) if a != 255),
            groups=tuple(_ints(_text(u, "Groups"))),
        )
        for u in root.iter("Unit")
    )
    return NetworkTree(units=units)


# ---------------------------------------------------------------------------
# DBGETXML (tag database)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ActionTag:
    action: int
    name: str


@dataclass(frozen=True, slots=True)
class GroupTag:
    address: int
    name: str
    actions: tuple[ActionTag, ...] = ()


@dataclass(frozen=True, slots=True)
class ApplicationTag:
    address: int
    name: str
    groups: tuple[GroupTag, ...] = ()


@dataclass(frozen=True, slots=True)
class UnitTag:
    address: int
    name: str
    unit_type: str
    unit_name: str
    serial: str
    firmware: str
    parameters: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TagDatabase:
    applications: tuple[ApplicationTag, ...]
    units: tuple[UnitTag, ...]

    def application(self, address: int) -> ApplicationTag | None:
        return next((a for a in self.applications if a.address == address), None)


def parse_tag_database(lines: list[ResponseLine]) -> TagDatabase:
    root = _parse(xml_text(lines))
    apps: list[ApplicationTag] = []
    for app in root.iter("Application"):
        groups = tuple(
            GroupTag(
                address=int(_text(g, "Address")),
                name=_text(g, "TagName"),
                actions=tuple(
                    ActionTag(action=int(_text(lv, "Address")), name=_text(lv, "TagName"))
                    for lv in g.findall("Level")
                ),
            )
            for g in app.findall("Group")
        )
        apps.append(
            ApplicationTag(
                address=int(_text(app, "Address")), name=_text(app, "TagName"), groups=groups
            )
        )
    units = tuple(
        UnitTag(
            address=int(_text(u, "Address")),
            name=_text(u, "TagName"),
            unit_type=_text(u, "UnitType"),
            unit_name=_text(u, "UnitName").strip(),
            serial=_text(u, "SerialNumber"),
            firmware=_text(u, "FirmwareVersion"),
            parameters={
                pp.get("Name", ""): pp.get("Value", "") for pp in u.findall("PP") if pp.get("Name")
            },
        )
        for u in root.iter("Unit")
    )
    return TagDatabase(applications=tuple(apps), units=units)
