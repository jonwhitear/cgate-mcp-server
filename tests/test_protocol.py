from __future__ import annotations

import pytest

from cbus_mcp.cgate.protocol import (
    AccessDeniedError,
    BadObjectError,
    CGateError,
    CommandKind,
    CommandRejected,
    NetworkUnavailableError,
    NotSupportedError,
    OperationFailedError,
    ProtocolError,
    check_wire_safe,
    classify,
    error_for,
    parse_line,
    strip_tag,
)
from tests.fake_cgate import fixture_lines


def test_parse_final_and_continuation() -> None:
    final = parse_line("200 OK.\r\n")
    assert (final.code, final.text, final.final, final.tag) == (200, "OK.", True, None)
    cont = parse_line("300-//HOME/254/p/1: Address=1")
    assert cont.final is False and cont.code == 300


def test_parse_tagged() -> None:
    line = parse_line("[c7] 200 OK.")
    assert line.tag == "c7" and line.final


def test_parse_xml_line_keeps_leading_space() -> None:
    line = parse_line("347- <Unit>")
    assert line.code == 347 and line.text == " <Unit>"


@pytest.mark.parametrize("raw", ["", "OK", "20 OK", "#e# 20261218 something", "2000 OK"])
def test_parse_rejects_garbage(raw: str) -> None:
    with pytest.raises(ProtocolError):
        parse_line(raw)


def test_every_fixture_line_parses() -> None:
    for name in ("banner", "noop", "treexml", "dbgetxml_network", "get_unit_all", "bad_address"):
        for raw in fixture_lines(name):
            parse_line(raw)


@pytest.mark.parametrize(
    ("code", "cls"),
    [
        (401, BadObjectError),
        (402, NotSupportedError),
        (408, OperationFailedError),
        (420, AccessDeniedError),
        (520, NetworkUnavailableError),
        (524, NetworkUnavailableError),
        (400, CGateError),
        (600, CGateError),
    ],
)
def test_error_mapping(code: int, cls: type[CGateError]) -> None:
    err = error_for(code, "boom", "GET x")
    assert type(err) is cls
    assert err.code == code and err.command == "GET x" and "boom" in str(err)


@pytest.mark.parametrize(
    "cmd",
    [
        "NOOP",
        "noop",
        "  GET //HOME/254/56/1 level",
        "[x1] get //HOME/254/56/1 level",
        "TREEXML 254",
        "DBGETXML //HOME/254",
        "DBGET //HOME/254/56/1/TagName",
        "HELP RAMP",
        "LOGIN",
        "login",
        "PROJECT LIST",
        "project   list",
        "NET LIST",
    ],
)
def test_classify_reads(cmd: str) -> None:
    assert classify(cmd) is CommandKind.READ


@pytest.mark.parametrize(
    "cmd",
    [
        "ON //HOME/254/56/1",
        "on //HOME/254/56/1",
        "  oFf //HOME/254/56/1",
        "RAMP //HOME/254/56/1 255 4s",
        "TERMINATERAMP //HOME/254/56/1",
        "TRIGGER EVENT //HOME/254/202/1 3",
        "SET //HOME/254/p/1 Name x",
        "DBSET //HOME/254/56/1/TagName x",
        "PROJECT SAVE",
        "PROJECT LIST extra",
        "PROJECT USE HOME",
        "LOGIN user pass",
        "NET OPEN //HOME/254",
        "NET CLOSE //HOME/254",
        "NET SYNC //HOME/254",
        "FILE DELETE x",
        "ID 1 type",
        "FROBNICATE",
        "*ON //HOME/254/56/1",
        "&[1] ON //HOME/254/56/1",
        "[a] [b] ON //HOME/254/56/1",
        "",
        "[tag]",
    ],
)
def test_classify_writes_fail_closed(cmd: str) -> None:
    assert classify(cmd) is CommandKind.WRITE


def test_strip_tag() -> None:
    assert strip_tag("[abc] NOOP") == "NOOP"
    assert strip_tag("NOOP") == "NOOP"


@pytest.mark.parametrize("cmd", ["", "A" * 600, "GET x\nON y", "GET x\r", "GET\x00", "GET é"])
def test_wire_safe_rejects(cmd: str) -> None:
    with pytest.raises(CommandRejected):
        check_wire_safe(cmd)


def test_wire_safe_strips() -> None:
    assert check_wire_safe("  NOOP ") == "NOOP"
