"""C-Gate command-port protocol: response lines, typed errors, command classification.

Wire format (verified against C-Gate 3.8.0, see docs/protocol-notes.md):
``[tag] NNN<sep>text`` where ``sep`` is a space on the final line of a response and ``-``
on continuation lines. The ``[tag]`` prefix is present only when the command carried one.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Response lines
# ---------------------------------------------------------------------------

_LINE_RE = re.compile(r"^(?:\[(?P<tag>[^\]\s]+)\]\s+)?(?P<code>\d{3})(?P<sep>[ -])(?P<text>.*)$")


@dataclass(frozen=True, slots=True)
class ResponseLine:
    code: int
    text: str
    final: bool
    tag: str | None = None


def parse_line(raw: str) -> ResponseLine:
    """Parse one response line (without its CRLF). Raises ProtocolError if malformed."""
    m = _LINE_RE.match(raw.rstrip("\r\n"))
    if m is None:
        raise ProtocolError(f"unparseable response line: {raw!r}")
    return ResponseLine(
        code=int(m.group("code")),
        text=m.group("text"),
        final=m.group("sep") == " ",
        tag=m.group("tag"),
    )


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ProtocolError(Exception):
    """The server sent something that is not valid C-Gate protocol."""


class CGateUnavailable(Exception):
    """No usable connection to C-Gate (refused, dropped, timed out, or in backoff)."""


class ReadOnlyError(Exception):
    """A write command was attempted while the client is in read-only mode."""


class CommandRejected(ValueError):
    """A command or one of its values failed validation before anything was sent."""


class CGateError(Exception):
    """C-Gate answered with a 4xx/5xx/6xx status."""

    def __init__(self, code: int, message: str, command: str) -> None:
        super().__init__(f"{code} {message} (command: {command})")
        self.code = code
        self.message = message
        self.command = command


class BadObjectError(CGateError):
    """401: bad object or device id."""


class NotSupportedError(CGateError):
    """402: object does not support the operation."""


class OperationFailedError(CGateError):
    """408: operation failed."""


class AccessDeniedError(CGateError):
    """420: access denied."""


class NetworkUnavailableError(CGateError):
    """52x: network, unit or interface unavailable."""


def error_for(code: int, message: str, command: str) -> CGateError:
    """Build the most specific CGateError subclass for a status code."""
    cls: type[CGateError]
    if code == 401:
        cls = BadObjectError
    elif code == 402:
        cls = NotSupportedError
    elif code == 408:
        cls = OperationFailedError
    elif code == 420:
        cls = AccessDeniedError
    elif 520 <= code <= 524:
        cls = NetworkUnavailableError
    else:
        cls = CGateError
    return cls(code, message, command)


# ---------------------------------------------------------------------------
# Command classification (read-only enforcement, fail closed)
# ---------------------------------------------------------------------------


class CommandKind(enum.Enum):
    READ = "read"
    WRITE = "write"


# Verbs that only read state. ``ID`` is deliberately absent: it queries the physical unit
# on the C-Bus network. Anything not listed is a write.
READ_VERBS = frozenset(
    {"NOOP", "GET", "SHOW", "TREEXML", "TREE", "DBGET", "DBGETXML", "HELP", "OID"}
)

# Exact read-only forms of verbs that are otherwise write/session commands. Any extra
# argument makes them non-matching and therefore a write.
READ_EXACT_FORMS = frozenset({"LOGIN", "PROJECT LIST", "NET LIST"})

_TAG_PREFIX_RE = re.compile(r"^\[[^\]\s]+\]\s*")
MAX_COMMAND_LENGTH = 512


def strip_tag(command: str) -> str:
    return _TAG_PREFIX_RE.sub("", command.strip(), count=1)


def classify(command: str) -> CommandKind:
    """Classify a command as READ or WRITE. Unknown verbs are WRITE (fail closed)."""
    body = strip_tag(command)
    if not body:
        return CommandKind.WRITE
    if " ".join(body.upper().split()) in READ_EXACT_FORMS:
        return CommandKind.READ
    verb = body.split(None, 1)[0].upper()
    return CommandKind.READ if verb in READ_VERBS else CommandKind.WRITE


def check_wire_safe(command: str) -> str:
    """Reject anything that could smuggle a second command or garble the line."""
    if not command or len(command) > MAX_COMMAND_LENGTH:
        raise CommandRejected("command is empty or too long")
    if any(ord(c) < 0x20 or ord(c) > 0x7E for c in command):
        raise CommandRejected("command contains control or non-ASCII characters")
    return command.strip()
