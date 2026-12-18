#!/usr/bin/env python3
"""Turn a raw ``captures/<stamp>/`` directory into committable test fixtures.

Standard library only. Usage:
    uv run python -I scripts/sanitise_captures.py captures/<stamp> tests/fixtures

Structure and wire format are preserved byte-for-byte; only identifying values
change: group/unit tag names, tag labels, serial numbers and OIDs. Always grep
the output for real names before committing (see scripts/README.md).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

KEEP_TAGNAMES = {"&lt;Unused&gt;"}

_oids: dict[str, str] = {}
_serials: dict[str, str] = {}


def fake_oid(real: str) -> str:
    if real not in _oids:
        _oids[real] = f"00000000-0000-4000-8000-{len(_oids) + 1:012d}"
    return _oids[real]


def fake_serial(real: str) -> str:
    if real not in _serials:
        _serials[real] = f"{100000 + len(_serials)}.{1000 + len(_serials)}"
    return _serials[real]


def sanitise_text(text: str) -> str:
    # Group/Unit/Level elements: <X><OID>..</OID><TagName>NAME</TagName><Address>N</Address>
    def tag(m: re.Match[str]) -> str:
        kind, oid, name, addr = m.group(1), m.group(2), m.group(3), m.group(4)
        if name in KEEP_TAGNAMES:
            return m.group(0)
        return f"<{kind}><OID>{oid}</OID><TagName>{kind} {addr}</TagName><Address>{addr}</Address>"

    text = re.sub(
        r"<(Group|Unit)><OID>([^<]*)</OID><TagName>([^<]*)</TagName><Address>(\d+)</Address>",
        tag,
        text,
    )
    # Free-text labels in per-language tag blocks.
    text = re.sub(r"(<TagType>TEXT</TagType><TagValue>)[^<]*(</TagValue>)", r"\1Label\2", text)
    # Single-value DBGET responses: 342 <path>/TagName=<value>
    text = re.sub(
        r"^(342 \d+/56/(\d+)/TagName=).*$",
        lambda m: f"{m.group(1)}Group {m.group(2)}",
        text,
        flags=re.M,
    )
    text = re.sub(
        r"<OID>([0-9a-f-]{36})</OID>", lambda m: f"<OID>{fake_oid(m.group(1))}</OID>", text
    )
    text = re.sub(
        r"(<(?:SerialNumber|SerialNo)>)([\d.]+)(</)",
        lambda m: m.group(1) + fake_serial(m.group(2)) + m.group(3),
        text,
    )
    text = re.sub(
        r"((?:^|[\s\]-])(?:Serial|SerialNumber)=)([\d.]+)",
        lambda m: m.group(1) + fake_serial(m.group(2)),
        text,
        flags=re.M,
    )
    return text


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    dst.mkdir(parents=True, exist_ok=True)
    for f in sorted(src.glob("*.txt")):
        name = re.sub(r"^\d+_", "", f.name)
        data = f.read_bytes().decode("latin-1")
        (dst / name).write_bytes(sanitise_text(data).encode("latin-1"))
        print(f"{f.name} -> {dst / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
