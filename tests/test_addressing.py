from __future__ import annotations

import pytest

from cbus_mcp.addressing import AddressError, Addressing

A = Addressing("HOME", frozenset({254}))


def test_builders() -> None:
    assert A.group(254, 12) == "//HOME/254/56/12"
    assert A.group(254, 3, 202) == "//HOME/254/202/3"
    assert A.unit(254, 1) == "//HOME/254/p/1"
    assert A.network_path(254) == "//HOME/254"


@pytest.mark.parametrize(
    "call",
    [
        lambda: A.group(1, 1),
        lambda: A.group(254, 300),
        lambda: A.group(254, -1),
        lambda: A.group(254, 1, 203),
        lambda: A.unit(254, 256),
        lambda: A.unit(7, 1),
        lambda: A.network(255),
    ],
)
def test_rejections(call) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(AddressError):
        call()
