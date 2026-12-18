from __future__ import annotations

import pytest
from pydantic import ValidationError

from cbus_mcp.config import Settings

BASE = {
    "CBUS_MCP_CGATE_HOST": "cgate.example",
    "CBUS_MCP_CGATE_PROJECT": "HOME",
    "CBUS_MCP_CGATE_NETWORKS": "254",
}


def load(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for k in list(BASE) + [k for k in env]:
        monkeypatch.delenv(k, raising=False)
    for k, v in {**BASE, **env}.items():
        monkeypatch.setenv(k, v)
    return Settings()


def test_defaults_are_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    s = load(monkeypatch, CBUS_MCP_AUTH_TOKEN="t")
    assert s.read_only is True and s.auto_open_network is False
    assert s.transport == "http" and s.cgate_port == 20023 and s.http_port == 8080
    assert s.cgate_networks == [254]


@pytest.mark.parametrize(
    ("raw", "expected"), [("true", True), ("0", False), ("No", False), ("YES", True)]
)
def test_read_only_parsing(monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool) -> None:
    assert load(monkeypatch, CBUS_MCP_AUTH_TOKEN="t", CBUS_MCP_READ_ONLY=raw).read_only is expected


def test_read_only_garbage_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        load(monkeypatch, CBUS_MCP_AUTH_TOKEN="t", CBUS_MCP_READ_ONLY="maybe")


def test_http_requires_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CBUS_MCP_AUTH_TOKEN", raising=False)
    with pytest.raises(ValidationError, match="AUTH_TOKEN"):
        load(monkeypatch)
    with pytest.raises(ValidationError, match="AUTH_TOKEN"):
        load(monkeypatch, CBUS_MCP_AUTH_TOKEN="")


def test_stdio_needs_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CBUS_MCP_AUTH_TOKEN", raising=False)
    s = load(monkeypatch, CBUS_MCP_TRANSPORT="STDIO")
    assert s.transport == "stdio" and s.auth_token is None


def test_bad_transport_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        load(monkeypatch, CBUS_MCP_TRANSPORT="websocket", CBUS_MCP_AUTH_TOKEN="t")


def test_networks_list_and_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    s = load(monkeypatch, CBUS_MCP_AUTH_TOKEN="t", CBUS_MCP_CGATE_NETWORKS="254, 1")
    assert s.cgate_networks == [254, 1]
    with pytest.raises(ValidationError):
        load(monkeypatch, CBUS_MCP_AUTH_TOKEN="t", CBUS_MCP_CGATE_NETWORKS="300")


def test_required_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CBUS_MCP_CGATE_HOST", raising=False)
    monkeypatch.setenv("CBUS_MCP_CGATE_PROJECT", "HOME")
    monkeypatch.setenv("CBUS_MCP_CGATE_NETWORKS", "254")
    monkeypatch.setenv("CBUS_MCP_AUTH_TOKEN", "t")
    with pytest.raises(ValidationError):
        Settings()


def test_token_is_not_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    s = load(monkeypatch, CBUS_MCP_AUTH_TOKEN="very-secret")
    assert "very-secret" not in repr(s) and "very-secret" not in str(s)


def test_allowed_hosts_split(monkeypatch: pytest.MonkeyPatch) -> None:
    s = load(monkeypatch, CBUS_MCP_AUTH_TOKEN="t", CBUS_MCP_ALLOWED_HOSTS="a.lan:8080, b.lan")
    assert s.allowed_hosts == ["a.lan:8080", "b.lan"]
