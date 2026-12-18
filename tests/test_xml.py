from __future__ import annotations

import pytest

from cbus_mcp.cgate.protocol import ProtocolError, parse_line
from cbus_mcp.cgate.xml import parse_tag_database, parse_tree_xml, xml_text
from tests.fake_cgate import fixture_lines


def lines(name: str):  # type: ignore[no-untyped-def]
    return [parse_line(ln) for ln in fixture_lines(name)]


def test_tree_xml_units() -> None:
    tree = parse_tree_xml(lines("treexml"))
    assert len(tree.units) == 30
    pci = tree.units[0]
    assert pci.address == 0 and pci.unit_type == "PCLOCALU" and pci.applications == ()
    dimmer = next(u for u in tree.units if u.address == 1)
    assert dimmer.unit_type == "DIMDN8"
    assert dimmer.part_name == "DIMMER1"
    assert dimmer.applications == (56,)
    assert dimmer.groups == (5, 10, 1, 11, 12)


def test_tag_database_applications_and_groups() -> None:
    db = parse_tag_database(lines("dbgetxml_network"))
    lighting = db.application(56)
    assert lighting is not None and lighting.name == "Lighting"
    group1 = next(g for g in lighting.groups if g.address == 1)
    assert group1.name == "Group 1"
    assert db.application(999) is None


def test_tag_database_trigger_actions() -> None:
    db = parse_tag_database(lines("dbgetxml_network"))
    trigger = db.application(202)
    assert trigger is not None and trigger.name == "Trigger Control"
    with_actions = [g for g in trigger.groups if g.actions]
    assert with_actions
    assert any(a.name == "All on" and a.action == 255 for g in with_actions for a in g.actions)


def test_tag_database_units_and_parameters() -> None:
    db = parse_tag_database(lines("dbgetxml_network"))
    assert len(db.units) == 30
    unit1 = next(u for u in db.units if u.address == 1)
    assert unit1.unit_type == "DIMDN8" and unit1.unit_name == "DIMMER1"
    assert unit1.parameters["UnitAddress"] == "0x1"


def test_xml_text_ignores_non_xml_lines() -> None:
    assert xml_text(lines("treexml")).startswith("<Network>")


def test_empty_and_invalid_xml() -> None:
    with pytest.raises(ProtocolError):
        parse_tree_xml([])
    with pytest.raises(ProtocolError):
        parse_tree_xml([parse_line("347-<Network>")])


def test_namespace_is_stripped() -> None:
    xml = '<Network xmlns="http://example/x"><Unit><Address>3</Address></Unit></Network>'
    tree = parse_tree_xml([parse_line("347-" + xml)])
    assert tree.units[0].address == 3
