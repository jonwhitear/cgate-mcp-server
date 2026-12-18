# C-Gate protocol notes (Phase 0)

Observed against C-Gate **v3.8.0 (build 2348)** on 2026-12-18 via `scripts/cgate_probe.py`
(read-only). Sources, in order of authority: live responses (fixtures in
`tests/fixtures/`), live `HELP` (`docs/cgate-help/`), then the 2006 *C-Gate Server Guide*
(local only, `Clipsal_PDFs/`, not in git). Anything marked **[guide]** comes from the
Server Guide only and has not been seen on the wire.

## 1. Connection and framing (§1.2 items)

| Item | Finding |
|---|---|
| Banner | `201 Service ready: Schneider Electric C-Gate Version: v3.8.0 (build 2348) #cmd-syntax=1.0` sent immediately on connect |
| Line ending | CRLF |
| Final line | `NNN<space>text` (e.g. `200 OK.`, `300 ...`, `344 End XML Snippet`) |
| Continuation | `NNN-text` means another line follows |
| Command tagging | `[id] COMMAND` is supported; every response line is prefixed `[id] `. Verified: `[1] NOOP` -> `[1] 200 OK.` |
| Keepalive | `NOOP` -> `200 OK.` (access level Connect) |
| XML framing | `343-Begin XML Snippet`, then `347-<xml line>`..., then `344 End XML Snippet`. Note `TREEXML` says `Snippet`, `DBGETXML` says `snippet`: match case-insensitively. |
| Line length | `DBGETXML` returns the whole document as a few very long lines (170 KB on this install). Readers must not use a 64 KiB line limit. |
| Current access level | bare `LOGIN` -> `210 Access level: Program` |
| Current project | `PROJECT LIST` -> `123 project=HOME state=started` |
| Source IP | Not visible from the client side. Workstation is not listed in `access.txt` but gets `Program` (devops notes; rule that matched is unconfirmed). |

Response code classes **[guide]**: 1xx info, 2xx success, 3xx object data, 4xx client
error, 5xx server error, 6xx continuation (`600 ... Type CONFIRM`). Observed so far:

| Code | Seen on | Meaning |
|---|---|---|
| 101 | HELP | help text |
| 123 | PROJECT LIST | `project=HOME state=started` |
| 200 | NOOP | OK |
| 201 | connect | service ready |
| 210 | LOGIN | access level |
| 300 | GET | `<object>: param=value` (`300-` for all but the last line) |
| 342 | DBGET | `<path>=<value>` |
| 343/347/344 | TREEXML, DBGETXML | XML snippet framing |
| 400 | `HELP ACCESS`, `HELP TERMINATE_RAMP` | syntax error |
| 401 | GET group 999 | `Bad object or device ID: //HOME/254/56/999 (Invalid group address)` |
| 402 | `GET cgate networks` | `Operation not supported by: cgate (Parameter networks not found)` |

Other error codes (from the guide, not yet seen): 403 bad ramp level, 404 bad ramp time,
405 parameter out of range, 408 operation failed, 420 access denied, 440 no tag database,
446 unable to set (DBSET), 464/465/466 project load/not found/can't save, 520-524 network
errors.

## 2. Access levels

Levels, lowest first: `none`, `connect`, `monitor`, `operate`, `admin`, `program`.

Required level per command **[guide]**:

| Level | Commands |
|---|---|
| Connect | `NOOP` |
| Monitor | `GET`/`SHOW`, `TREEXML`, `DBGET`, `DBGETXML` |
| Operate | `ON`, `OFF`, `RAMP`, `TERMINATERAMP`, `SET`, `TRIGGER EVENT`, `DO` |
| Admin | `PROJECT LOAD/START/USE/SAVE/...`, `NET OPEN/CLOSE/SYNC`, `ACCESS ...` |
| not stated | `DBSET` (guide gives no level; assume Operate-or-higher until a live write shows otherwise) |

Consequence for the plan: `set_tag` (`DBSET` then `PROJECT SAVE`) needs **Admin**, not
Operate. This workstation currently has `Program`, which covers everything.

## 3. Exact syntax used by the tools

Taken from live HELP where it exists, otherwise **[guide]**.

| Purpose | Command | Notes |
|---|---|---|
| Group on / off | `ON <addr> [FORCE]`, `OFF <addr> [FORCE]` | `//HOME/254/56/<group>` |
| Ramp | `RAMP <addr> <level> [<time> [FORCE]]` | level 0-255 or `N%`; time `Ns`/`Nm`, max 17 min (1020 s) |
| Terminate ramp | `TERMINATERAMP <addr>` | **3.8.0 has no underscore.** The guide's `TERMINATE_RAMP` returns `400 Syntax Error.` |
| Read level | `GET <addr> level` -> `300 //HOME/254/56/1: level=0` | 0-255 |
| Unit params | `GET //HOME/254/p/<unit> *` (all), `... ?` (names), `... ??` (names + descriptions) | `Name`, `ShortName`, `PartName`, `Groups`, `Version`, `State`, `Type`, ... |
| Network structure | `TREEXML <net>` | units with Type, CatalogueNumber, Version, SerialNo, Address, PartName, Application, Groups. **No group names.** |
| Group names, units, trigger actions | `DBGETXML //HOME/<net>` | `DBGETXML` needs an address argument **[guide]**; the address form `//HOME/254` works. Contains Application > Group (TagName, Address, optional TagsDLT) and Unit (TagName, UnitType, UnitName, SerialNumber, FirmwareVersion, `<PP Name=.. Value=..>` unit programming parameters). |
| Single tag | `DBGET //HOME/254/56/<group>/TagName` -> `342 254/56/1/TagName=<name>` | also works for units: `DBGET //HOME/254/p/<unit>/TagName` (verified live in Phase 3) |
| Set tag | `DBSET <addr>/TagName <value>` | not yet exercised; `HELP DBSET` has no text; failure `446` |
| Save | `PROJECT SAVE` | Admin **[guide]**; not yet exercised |
| Trigger | `TRIGGER EVENT <trigger-group-addr> <action>` | action 0-255 or `N%`; Operate **[guide]**; `HELP TRIGGER` lists `EVENT`, `INDICATORKILL`, `LABEL`, `UNICODELABEL`. Not yet exercised. |
| Network list | `NET LIST` | the guide gives `131 network=... state=... InterfaceState=...`; `GET cgate networks` does **not** work |
| Identify unit | `ID <unit> <type>` | talks to the physical unit on the C-Bus network, so it generates bus traffic; keep it out of the read-only tool set |
| Login | `LOGIN [<user> <pass>]` | bare `LOGIN` is a read: it reports the current level |

Trigger Control (app 202) structure in `DBGETXML`: `<Application>` with `<Address>202</Address>`
holds `<Group>` elements, each with `<Level Value="N"><TagName>action label</TagName>...`.
`list_triggers` can be built from this.

Lighting group names: `<Application>` `<Address>56</Address>` > `<Group><TagName>..</TagName><Address>N</Address>`.
Unused slots have TagName `<Unused>` and Address 255. Optional `<TagsDLT>` blocks hold
per-language labels.

## 4. Read-only session (resolves the §6.2a `NET OPEN` question)

- **Observed, not guaranteed:** when probed, the project `HOME` was `started` and network
  254 was `sync/running` (devops), so nothing was needed to read. That is only the current
  state. After a C-Gate restart, a CNI/USB-serial fault or an operator `NET CLOSE`, the
  network may be closed, and reads against it would then fail (likely 520 network
  unavailable or 408). So `NET OPEN` **can be needed** and the server must handle it.
- `NET OPEN <net>` needs **Admin** (this workstation has Program). Per the guide it opens
  the port to the CNI and performs an initial sync of the network. It reads from the units
  and does not change unit or group configuration, but it does generate bus traffic and it
  fails if the CNI is unreachable. `PROJECT LOAD/START/USE` also need Admin.
- **Design (supersedes the first draft of this section):**
  1. On connect, and again before a command fails with 520/408, read state with
     `PROJECT LIST` (`state=started`) and `NET LIST` (`state=ok`, `InterfaceState=running`).
     Both are reads.
  2. If the network is not open, tools return a clear "network not open" error and
     `/readyz` reports it, with no side effects.
  3. Opening is **opt-in**: `CBUS_MCP_AUTO_OPEN_NETWORK` (default `false`). When true the
     server itself issues the exact form `NET OPEN //HOME/<net>` for a configured network,
     and only when step 1 shows it is closed. It is a separate "session" command class:
     allowed in read-only mode for exact configured forms only, never reachable from a
     tool or from agent input, always audit-logged.
  4. `NET CLOSE`, `NET SYNC`, `PROJECT LOAD/START/USE/SAVE` stay blocked in read-only mode.
     The same applies to a closed project (`PROJECT START`): report it, do not start it.
- Observed open state: `NET LIST` -> `131 network=254 State=ok InterfaceState=running`
  (fixture `tests/fixtures/net_list.txt`). The server should treat anything other than
  `State=ok` and `InterfaceState=running` as not open.
- Still to verify on the live server, with Jon present (a deliberate `NET CLOSE` then
  `NET OPEN` on a quiet network): the `NET LIST` output for the closed state,
  the error code a read gets against a closed network, and how long `NET OPEN` takes.
- The probe's allowlist, which the client allowlist should mirror:
  - verbs: `NOOP GET SHOW TREEXML TREE DBGET DBGETXML HELP ID OID`
  - exact forms only: `LOGIN` (no arguments), `PROJECT LIST`
  - `ID` is on the probe list but should be left **off** the server's read allowlist
    (bus traffic).
- Open: whether `PROJECT USE` is needed to use short addresses. Not needed with fully
  qualified `//HOME/254/...` addresses, which the plan already requires.

## 5. HELP coverage

`HELP` with no topic returns one line. Topics with text: `ON OFF RAMP TERMINATERAMP GET SET
PROJECT TRIGGER LOGIN FILE ID NET LIGHTING DO CONFIG`. **No help text** for `TREEXML DBGET
DBSET DBGETXML NOOP`; `HELP ACCESS` and `HELP TERMINATE_RAMP` return `400`. `FILE`
offers `DIR LS DOWNLOAD SHA256 UPLOAD MKDIR DELETE` and `PROJECT` offers `ARCHIVE`,
`DIRFULL`, `REPAIR`, which may help a later project-backup tool.

## 6. Things Phase 0 does not settle

- `DBSET` behaviour, access level and whether `PROJECT SAVE` is required (write test, Phase 4).
- `TRIGGER EVENT` on a live trigger group (Phase 4).
- Unit programming (`SET <unit> Name ...`, `PP` commands, `<PP>` values in the tag DB): Phase 6.
- Whether `NOOP` keepalive is needed at all (idle timeout of the command port not tested).
