from __future__ import annotations

import asyncio
import socket

import pytest

from cbus_mcp.cgate.client import CGateClient
from cbus_mcp.cgate.protocol import (
    BadObjectError,
    CGateUnavailable,
    CommandRejected,
    NotSupportedError,
    ProtocolError,
    ReadOnlyError,
)
from tests.fake_cgate import FakeCGate

GROUP = "//HOME/254/56/12"
UNIT = "//HOME/254/p/1"


# -- typed read helpers ----------------------------------------------------------------


async def test_connect_reads_banner(client: CGateClient, fake: FakeCGate) -> None:
    await client.connect()
    assert client.connected
    assert "C-Gate" in client.banner and "3.8.0" in client.banner


async def test_noop_is_tagged(client: CGateClient, fake: FakeCGate) -> None:
    await client.noop()
    assert fake.received[0].endswith("] NOOP") and fake.received[0].startswith("[c")


async def test_tree_xml(client: CGateClient) -> None:
    tree = await client.tree_xml(254)
    assert len(tree.units) == 30


async def test_tag_database_and_raw_xml(client: CGateClient) -> None:
    db = await client.tag_database(254)
    assert db.application(56) is not None
    raw = await client.db_get_xml("//HOME/254")
    assert raw.startswith("<?xml") and "<Network>" in raw


async def test_get_level_and_unit(client: CGateClient, fake: FakeCGate) -> None:
    fake.levels[12] = 128
    assert await client.get(GROUP, "level") == {"level": "128"}
    params = await client.get(UNIT, "*")
    assert params["Address"] == "1" and params["Type"] == "DIMDN8" and params["Name"] == ""
    assert "Parameters" in await client.get(UNIT, "?")


async def test_db_get(client: CGateClient, fake: FakeCGate) -> None:
    fake.tags[12] = "Kitchen"
    assert await client.db_get(f"{GROUP}/TagName") == "Kitchen"


async def test_network_state(client: CGateClient, fake: FakeCGate) -> None:
    state = await client.network_state(254)
    assert state is not None and state.is_open
    fake.network_open = False
    state = await client.network_state(254)
    assert state is not None and not state.is_open
    assert await client.network_state(7) is None


# -- typed write helpers -----------------------------------------------------------------


async def test_on_off_ramp_terminate(client: CGateClient, fake: FakeCGate) -> None:
    await client.on(GROUP)
    assert fake.levels[12] == 255
    await client.off(GROUP)
    assert fake.levels[12] == 0
    await client.ramp(GROUP, 128, 4)
    assert fake.levels[12] == 128
    assert any(r.endswith("RAMP //HOME/254/56/12 128 4s") for r in fake.received)
    await client.terminate_ramp(GROUP)
    assert any(r.endswith("TERMINATERAMP //HOME/254/56/12") for r in fake.received)


async def test_trigger(client: CGateClient, fake: FakeCGate) -> None:
    await client.trigger("//HOME/254/202/32", 3)
    assert fake.triggers == [("//HOME/254/202/32", 3)]


async def test_db_set_then_save(client: CGateClient, fake: FakeCGate) -> None:
    await client.db_set(f"{GROUP}/TagName", "Hall Light")
    await client.project_save()
    assert fake.tags[12] == "Hall Light" and fake.saved == 1


async def test_open_network(client: CGateClient, fake: FakeCGate) -> None:
    fake.network_open = False
    await client.open_network(254)
    assert any(r.endswith("NET OPEN //HOME/254") for r in fake.received)
    state = await client.network_state(254)
    assert state is not None and state.is_open


# -- error mapping -----------------------------------------------------------------------


async def test_bad_object_error(client: CGateClient) -> None:
    with pytest.raises(BadObjectError) as exc:
        await client.get("//HOME/254/56/999", "level")
    assert exc.value.code == 401 and "Invalid group address" in exc.value.message


async def test_not_supported_error(client: CGateClient) -> None:
    with pytest.raises(NotSupportedError) as exc:
        await client.command("GET cgate networks")
    assert exc.value.code == 402


async def test_unknown_command_is_400(client: CGateClient) -> None:
    from cbus_mcp.cgate.protocol import CGateError

    with pytest.raises(CGateError) as exc:
        await client.command("FROBNICATE")
    assert exc.value.code == 400
    assert await client.noop() is None  # connection still usable after an error


# -- injection guard ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "//HOME/254/56/12\nON //HOME/254/56/1",
        '//HOME/254/56/"1',
        "//HOME/254/56/1 ; ON",
        "//HOME/254/56/",
        "//../254/56/1",
        "HOME/254/56/1",
        "//HOME/254/56/1234",
        "",
    ],
)
async def test_bad_addresses_rejected_before_sending(
    client: CGateClient, fake: FakeCGate, address: str
) -> None:
    with pytest.raises(CommandRejected):
        await client.on(address)
    with pytest.raises(CommandRejected):
        await client.get(address, "level")
    assert fake.received == []


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.ramp(GROUP, 256, 0),
        lambda c: c.ramp(GROUP, -1, 0),
        lambda c: c.ramp(GROUP, 10, 1021),
        lambda c: c.ramp(GROUP, True, 0),
        lambda c: c.trigger("//HOME/254/202/1", 256),
        lambda c: c.get(GROUP, "level; ON"),
        lambda c: c.db_set(f"{GROUP}/TagName", 'He said "hi"'),
        lambda c: c.db_set(f"{GROUP}/TagName", "line1\nline2"),
        lambda c: c.db_set(f"{GROUP}/TagName", ""),
        lambda c: c.db_set(f"{GROUP}/TagName", "x" * 65),
        lambda c: c.tree_xml(300),
        lambda c: c.command("NOOP\r\nON //HOME/254/56/1"),
    ],
)
async def test_bad_values_rejected(client: CGateClient, fake: FakeCGate, call) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(CommandRejected):
        await call(client)
    assert fake.received == []


def test_bad_project_name_rejected() -> None:
    with pytest.raises(CommandRejected):
        CGateClient("127.0.0.1", project="HOME\nON")


# -- READ_ONLY ---------------------------------------------------------------------------

WRITE_COMMANDS = [
    "ON //HOME/254/56/1",
    "on //HOME/254/56/1",
    "oFf //HOME/254/56/1",
    "   ON //HOME/254/56/1",
    "RAMP //HOME/254/56/1 255 0s",
    "TERMINATERAMP //HOME/254/56/1",
    "TRIGGER EVENT //HOME/254/202/1 1",
    "SET //HOME/254/p/1 Name x",
    "DBSET //HOME/254/56/1/TagName x",
    "PROJECT SAVE",
    "project save",
    "NET OPEN //HOME/254",
    "NET CLOSE //HOME/254",
    "NET SYNC //HOME/254",
    "FROBNICATE",
    "*ON //HOME/254/56/1",
    "[x] DBSET //HOME/254/56/1/TagName x",
]


@pytest.mark.parametrize("cmd", WRITE_COMMANDS)
async def test_read_only_blocks_writes_with_zero_bytes(
    ro_client: CGateClient, fake: FakeCGate, cmd: str
) -> None:
    await ro_client.connect()
    before = fake.bytes_received
    with pytest.raises(ReadOnlyError):
        await ro_client.command(cmd)
    assert fake.bytes_received == before


async def test_read_only_blocks_typed_writes(ro_client: CGateClient, fake: FakeCGate) -> None:
    await ro_client.connect()
    for call in (
        ro_client.on(GROUP),
        ro_client.off(GROUP),
        ro_client.ramp(GROUP, 1, 0),
        ro_client.terminate_ramp(GROUP),
        ro_client.trigger("//HOME/254/202/1", 1),
        ro_client.db_set(f"{GROUP}/TagName", "x"),
        ro_client.project_save(),
    ):
        with pytest.raises(ReadOnlyError):
            await call
    assert fake.bytes_received == 0 and fake.levels == {} and fake.saved == 0


async def test_read_only_allows_reads(ro_client: CGateClient) -> None:
    assert ro_client.read_only
    await ro_client.noop()
    await ro_client.tree_xml(254)
    await ro_client.get(GROUP, "level")
    await ro_client.command("login")
    await ro_client.command("PROJECT LIST")
    await ro_client.command("NET LIST")


async def test_writes_pass_when_not_read_only(client: CGateClient, fake: FakeCGate) -> None:
    assert not client.read_only
    await client.command("ON //HOME/254/56/3")
    assert fake.levels[3] == 255


async def test_open_network_allowed_in_read_only(ro_client: CGateClient, fake: FakeCGate) -> None:
    fake.network_open = False
    await ro_client.open_network(254)
    assert fake.network_open


# -- failure handling ----------------------------------------------------------------------


async def test_timeout_marks_connection_dead_then_recovers(
    fake: FakeCGate,
) -> None:
    c = CGateClient(
        "127.0.0.1", fake.port, project="HOME", timeout_s=0.2, keepalive_s=0, backoff_initial_s=0
    )
    try:
        await c.noop()
        fake.delay_s = 1.0
        with pytest.raises(CGateUnavailable):
            await c.noop()
        assert not c.connected
        fake.delay_s = 0
        await c.noop()
        assert c.connected
    finally:
        await c.close()


async def test_reconnect_after_drop(client: CGateClient, fake: FakeCGate) -> None:
    await client.noop()
    fake.drop_next = True
    with pytest.raises(CGateUnavailable):
        await client.noop()
    assert not client.connected
    await client.noop()
    assert fake.connections == 2


async def test_server_restart_reconnects(client: CGateClient, fake: FakeCGate) -> None:
    await client.noop()
    await fake.disconnect_all()
    with pytest.raises(CGateUnavailable):
        await client.noop()
    await client.noop()
    assert client.connected


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_connection_refused_backoff() -> None:
    now = [100.0]
    c = CGateClient(
        "127.0.0.1",
        free_port(),
        project="HOME",
        timeout_s=0.5,
        keepalive_s=0,
        backoff_initial_s=5,
        backoff_max_s=8,
        clock=lambda: now[0],
    )
    with pytest.raises(CGateUnavailable, match="cannot connect"):
        await c.noop()
    with pytest.raises(CGateUnavailable, match="backoff"):
        await c.noop()  # inside the 5s window: no new attempt
    now[0] += 5.1
    with pytest.raises(CGateUnavailable, match="cannot connect"):
        await c.noop()
    now[0] += 5.1  # second failure doubles to 10s, capped at 8s
    with pytest.raises(CGateUnavailable, match="backoff"):
        await c.noop()
    assert not c.connected


async def test_bad_banner_is_unavailable() -> None:
    bad = FakeCGate()
    bad.banner = "500 go away"
    await bad.start()
    c = CGateClient("127.0.0.1", bad.port, project="HOME", keepalive_s=0)
    try:
        with pytest.raises(CGateUnavailable):
            await c.noop()
    finally:
        await c.close()
        await bad.stop()


async def test_unparseable_banner_is_unavailable() -> None:
    bad = FakeCGate()
    bad.banner = "hello"
    await bad.start()
    c = CGateClient("127.0.0.1", bad.port, project="HOME", keepalive_s=0)
    try:
        with pytest.raises(CGateUnavailable):
            await c.connect()
    finally:
        await c.close()
        await bad.stop()


async def test_commands_are_serialised(client: CGateClient, fake: FakeCGate) -> None:
    fake.delay_s = 0.01
    results = await asyncio.gather(*(client.get(GROUP, "level") for _ in range(10)))
    assert all(r == {"level": "0"} for r in results)
    assert fake.max_in_flight == 1
    assert len(fake.received) == 10


async def test_concurrent_mixed_commands_get_own_responses(
    client: CGateClient, fake: FakeCGate
) -> None:
    fake.levels.update({1: 10, 2: 20, 3: 30})
    got = await asyncio.gather(*(client.get(f"//HOME/254/56/{g}", "level") for g in (1, 2, 3)))
    assert [r["level"] for r in got] == ["10", "20", "30"]


async def test_keepalive_sends_noop(fake: FakeCGate) -> None:
    c = CGateClient("127.0.0.1", fake.port, project="HOME", keepalive_s=0.05)
    try:
        await c.connect()
        await asyncio.sleep(0.3)
        assert sum(r.endswith("NOOP") for r in fake.received) >= 2
    finally:
        await c.close()


async def test_keepalive_survives_outage(fake: FakeCGate) -> None:
    c = CGateClient("127.0.0.1", fake.port, project="HOME", keepalive_s=0.05, backoff_initial_s=0)
    try:
        await c.connect()
        fake.drop_next = True
        await asyncio.sleep(0.3)  # keepalive hits the drop, logs, and reconnects
        assert c.connected
        assert fake.connections >= 2
    finally:
        await c.close()


async def test_db_get_without_value_is_protocol_error(client: CGateClient, fake: FakeCGate) -> None:
    fake.respond = lambda command: ["200 OK."]  # type: ignore[method-assign]
    with pytest.raises(ProtocolError):
        await client.db_get(f"{GROUP}/TagName")
