# Spike: how C-Gate programs C-Bus units (Phase 6)

Status: **in progress.** Sections 1 to 3 are done (documentation and read-only queries of the live
server). Section 4 (Toolkit traffic capture) needs the owner present and is not done yet.
Observations, inferences and the recommendation are kept apart on purpose.

## 1. Observations

### 1.1 Documented interface (2002 command reference, 2006 Server Guide, newer manual)

- `GET <unit> <param>` / `SET <unit> <param> <value>`; `<param>` may be `*` (all values), `?`
  (names) or `??` (names with descriptions).
- Access levels, lowest first: none, connect, monitor, operate, admin, program.
- Per-unit parameters and who may `SET` them (reference section 7.5 and 7.6):

  | Parameter | `GET` | `SET` | Meaning |
  |---|---|---|---|
  | `Name` | monitor | operate | C-Gate's name for the object (not the address) |
  | `Address` | monitor | **program** | "Setting this value will change the C-Bus Unit's address on the network. Use this with care." |
  | `PSyncTime` | monitor | operate | seconds between parameter syncs |
  | `Application`, `Application2`, `Type`, `Version` | monitor | none | read-only |
  | `Groups`, `Area`, `Terminals` | monitor | none | read-only |
  | terminal `Load`, `Name` | monitor | operate | in-memory labels |

- Methods: unit `Sync` and `PSync` (admin); network `Sync`, `Open`, `Close` (admin) and
  `Unravel` (program: "scan, detect and re-address any C-Bus units that have duplicate unit
  addresses").
- `LOCK <object>` / `UNLOCK <object>`: **advisory** lock for cooperating applications; "you
  must assume that the object is likely to be modified by the holder of the lock". Locks end with
  the session.
- The guide has response codes for a "parameter programming session" (121 names a session, 122
  "no open sessions", 315 "parameter information returned from a PP command") and a config
  parameter `pp.spec-base-directory` (default `unitspec/`, "base directory for Unit
  Specifications"). **No `PP` command is documented anywhere.**

### 1.2 Live server (C-Gate 3.8.0, read-only queries)

- `HELP PP` returns `400 Syntax Error` (no such help topic). `HELP LOCK`, `UNLOCK`, `LOGOUT`,
  `NETWORK` (only `LOCATE`), `ENABLE`, `TRANSFORM` (project-file conversion only) exist and add
  nothing for unit programming. `HELP` has no text for `DBVERIFY`, `DBVALIDATE`, `DBUPDATE`,
  `DBTAGLIST`, `SCENE`.
- Each unit object exposes (via `GET <unit> ??`) among others: `UnitBlock` ("Unit blocks for this
  unit"), `SlotGroups` and `Groups` ("List of groups used by this unit"), `PartName`
  ("user-defined part name"), `ProjectName`, `LearnEnable`, `Address`, `Name`, `ShortName`,
  `PSyncTime`, `State`, `ErrorFlags`, `SummaryFlags`. Fixture: `tests/fixtures/get_unit_all.txt`.
- `UnitBlock` holds what looks like the unit's memory image as text, e.g.
  `:m:2a:8e,8b,2c,93,14,1e :m:23:9e,eb,24,79,e7,9e :m:50:ff,5,a,ff,1,b,c,ff,ff,ff,... :i:d:0,0,...`.
  The `:m:50:` block matches that unit's `SlotGroups`, so the blocks are real unit memory.
- The tag database (`DBGETXML //HOME/254`) holds each unit's configuration as
  `<PP Name="..." Value="..."/>` elements (`UnitAddress`, `Application`, `LightLevel`, ...). These
  are the offline, per-parameter form of the same configuration.
- This workstation connects at `Program` level (`LOGIN` -> `210 Access level: Program`).

## 2. Inferences (not verified)

- Toolkit programs a unit by writing its memory blocks over C-Bus, driven by the `<PP>` values and a
  unit specification from `unitspec/`. C-Gate would be the transport for those writes.
- The command Toolkit sends is not among the documented ones. Candidates: a `PP ...` family, a
  `DO <unit> <method>` call, `SET <unit> UnitBlock ...`, or something else gated behind `Program`
  access. None of these can be confirmed from documentation or `HELP`.
- Changing group assignments, key functions or load types is more than `SET Name`: it needs those
  memory writes. `SET Name` and `SET PartName` may only change C-Gate's own labels, not the unit.

## 3. Risks (before any write test)

- A wrong memory write can leave a unit misconfigured or unresponsive on the bus. Recovery may need
  Toolkit and sometimes physical access to the unit.
- `SET <unit> Address` re-addresses a physical unit and can create a duplicate address on the
  network; it must never be sent casually.
- Programming can lock or disturb the network. Another client (Toolkit, our MCP server, openHAB)
  writing at the same time is a conflict risk. The advisory `LOCK` is not enforced.
- The MCP server must keep unit parameters **read-only** until this spike says otherwise.

## 4. Toolkit traffic capture (pending)

Tools: `scripts/cgate_proxy.py`, a logging TCP proxy, and `scripts/make_proxy_cert.py`, which
makes a 7-day self-signed certificate for it. The proxy forwards every byte unchanged and logs
each line with a timestamp and direction; `LOGIN` credentials are redacted. It was smoke-tested
against the live C-Gate with read-only traffic over both plain and TLS.

**Why TLS termination.** Toolkit talks to a remote C-Gate over TLS (ports 20123 to 20126, the
plain ports plus 100). The real C-Gate presents Schneider's stock self-signed certificate
(`CN=Kipper Client`, issued by `System Software`), which does not match its hostname, so Toolkit
is either accepting any certificate or trusting that CA. The proxy therefore listens with TLS on
those ports using its own temporary certificate, and talks plain to C-Gate on 20023 to 20026
(this client's address already has `Program` access on the plain port).
Unknown until tried: whether Toolkit accepts a different certificate, and whether C-Gate also
expects a client certificate or a `LOGIN`. The proxy log records the handshake outcome.

Procedure (owner present, a **non-critical** unit, nothing else writing to C-Gate):

1. Restore point: capture the target unit with `get_unit` / the probe (`GET <unit> *` including
   `UnitBlock`) and `DBGETXML //HOME/254`. Keep both.
2. Generate the certificate, naming every address Toolkit will use to reach the proxy:
   `uv run python -I scripts/make_proxy_cert.py --san <proxy-ip>`.
3. Start the proxy on the machine Toolkit can reach, allowing only Toolkit's address, mapping all
   four TLS ports, for example
   `uv run python -I scripts/cgate_proxy.py --upstream-host <cgate-host> --listen-host <proxy-ip>
   --allow-client <toolkit-ip> --tls-cert captures/tls/proxy-cert.pem --tls-key
   captures/tls/proxy-key.pem --map 20123:20023 --map 20124:20024 --map 20125:20025
   --map 20126:20026`.
4. In Toolkit, change the C-Gate server address to the proxy (note the original value). If Toolkit
   rejects the certificate, import `proxy-cert.pem` into the client's trusted roots for the
   duration of the capture and remove it afterwards.
5. In Toolkit, in this order, noting the time of each step: connect and open the project; read the
   unit's configuration; make one trivial reversible change (for example a part name, or one unused
   group slot) and write it to the unit; read it back; revert it and write again.
6. Stop the proxy, restore Toolkit's server address, delete `captures/tls/` and any imported
   certificate, and keep `captures/proxy-*.log` (it holds real names; it is gitignored).

What the capture should answer:

- (a) the exact commands for reading and writing unit configuration, which parameters they cover,
  and how they differ from the tag-database commands (`DBSET`);
- (b) whether a `Sync`, `PSync` or other commit step is required afterwards;
- (c) the access level needed;
- (d) whether Toolkit takes a lock or stops the network while programming.

## 5. Recommendation (provisional)

Keep unit parameters **read-only** in the MCP server (`get_unit` already returns every parameter,
including `UnitBlock`, as a restore point). Do not implement `set_unit_param` from documentation
alone. Revisit after the capture in section 4, and only then decide which parameters, if any, are
safe to expose, with which safeguards (single unit per request, mandatory read-back, audit of
`UnitBlock` before and after, refuse `Address`).
