"""One logging setup, keyed on transport.

In stdio mode stdout is the JSON-RPC channel, so *everything* (including audit lines) goes
to stderr. In http mode logs go to stdout.
"""

from __future__ import annotations

import logging
import sys
from typing import Literal


def configure_logging(transport: Literal["http", "stdio"], level: str) -> None:
    stream = sys.stderr if transport == "stdio" else sys.stdout
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
