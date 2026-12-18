from __future__ import annotations

import pytest

from cbus_mcp import privileges
from cbus_mcp.privileges import PrivilegeError, apply


class FakeOS:
    """Records the order of privilege-changing calls; setuid really changes the 'user'."""

    def __init__(self, uid: int, gid: int | None = None, fail: bool = False) -> None:
        self.uid, self.gid = uid, uid if gid is None else gid
        self.calls: list[tuple[str, object]] = []
        self.fail = fail

    def geteuid(self) -> int:
        return self.uid

    def getuid(self) -> int:
        return self.uid

    def getgid(self) -> int:
        return self.gid

    def setgroups(self, groups: list[int]) -> None:
        self.calls.append(("setgroups", groups))

    def setgid(self, gid: int) -> None:
        if self.fail:
            raise PermissionError(1, "Operation not permitted")
        self.calls.append(("setgid", gid))
        self.gid = gid

    def setuid(self, uid: int) -> None:
        self.calls.append(("setuid", uid))
        self.uid = uid


def test_root_drops_to_default_user() -> None:
    fake = FakeOS(0)
    apply({}, fake)
    assert fake.calls == [("setgroups", []), ("setgid", 10001), ("setuid", 10001)]


def test_root_drops_to_requested_ids_groups_first_then_gid_then_uid() -> None:
    fake = FakeOS(0)
    apply({"CBUS_MCP_UID": "2000", "CBUS_MCP_GID": "3000"}, fake)
    assert fake.calls == [("setgroups", []), ("setgid", 3000), ("setuid", 2000)]


def test_gid_defaults_to_the_uid() -> None:
    fake = FakeOS(0)
    apply({"CBUS_MCP_UID": "2000"}, fake)
    assert ("setgid", 2000) in fake.calls


def test_cannot_continue_as_root_if_the_drop_leaves_root(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeOS(0)
    fake.setuid = lambda uid: fake.calls.append(("setuid", uid))  # type: ignore[method-assign]
    with pytest.raises(PrivilegeError, match="still running as root"):
        apply({}, fake)


def test_drop_failure_is_an_error() -> None:
    with pytest.raises(PrivilegeError, match="cannot drop privileges"):
        apply({}, FakeOS(0, fail=True))


@pytest.mark.parametrize("value", ["0", "abc", "-1", "65535", "70000", "1.5", " 5", "٣"])
@pytest.mark.parametrize("name", ["CBUS_MCP_UID", "CBUS_MCP_GID"])
def test_invalid_ids_are_rejected_even_when_not_root(name: str, value: str) -> None:
    fake = FakeOS(12345)
    with pytest.raises(PrivilegeError, match=name):
        apply({name: value}, fake)
    assert fake.calls == []


@pytest.mark.parametrize("value", ["1", "10001", "65534"])
def test_valid_id_bounds(value: str) -> None:
    apply({"CBUS_MCP_UID": value}, FakeOS(0))


def test_non_root_never_changes_user_and_warns_on_mismatch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeOS(12345)
    apply({"CBUS_MCP_UID": "2000", "CBUS_MCP_GID": "3000"}, fake)
    out, err = capsys.readouterr()
    assert fake.calls == [] and out == ""
    assert "ignoring CBUS_MCP_UID=2000" in err and "ignoring CBUS_MCP_GID=3000" in err


def test_non_root_matching_ids_are_silent(capsys: pytest.CaptureFixture[str]) -> None:
    apply({"CBUS_MCP_UID": "12345", "CBUS_MCP_GID": "12345"}, FakeOS(12345))
    assert capsys.readouterr() == ("", "")


def test_non_posix_is_a_no_op() -> None:
    class NoPosix:
        pass

    apply({"CBUS_MCP_UID": "2000"}, NoPosix())


def test_defaults_to_real_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CBUS_MCP_UID", "abc")
    with pytest.raises(PrivilegeError):
        privileges.apply()
