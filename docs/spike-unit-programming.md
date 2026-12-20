# Spike: how C-Gate programs C-Bus units (Phase 6)

Status: **unit *programming* (writes) closed. Decision: keep unit parameters read-only;
`set_unit_param` is not implemented.** Unit *configuration reading* continued afterwards (section
6): `get_unit` now decodes button/scene wiring from the tag database, a read-only enhancement. A
differential test with the owner (6.1) confirmed the key-number-to-array-index mapping on one real
unit; owner-confirmed ground truth plus a decode independently cross-validated against earlier
live network behaviour (6.2, 6.3) confirmed the local-scene (`SceneTable`) format and its
action-number mapping. None of this needed `PP`/TLS/certificate access.

Sections 1 to 3 are documentation and read-only queries; section 1.3 is Toolkit's own session
captured through the proxy; section 4 is the capture procedure and its outcome. The owner
confirmed the recommendation in section 5 on 2026-12-19: going further with *writes* would mean
extracting C-Bus Toolkit's client certificate and private key from its installation to
authenticate as it to C-Gate's secure port, which was ruled out. No unit-*programming* work is
planned unless a separately issued client certificate becomes available (see section 5). Section 6
is a read-only follow-on the same day, using data this server already reads.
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

### 1.3 Toolkit's own session (captured through the logging proxy, 2026-12-19)

C-Bus Toolkit v1.18.0 (build 2754), running in a VM, was pointed at the proxy. Toolkit accepted the
proxy's self-signed certificate without any trust change, so it does not validate the server
certificate. It connected over TLS and sent this, in order (each command is prefixed `&4[n]`, a
priority-4 background command with an id):

| # | Toolkit sent | C-Gate answered |
|---|---|---|
| 2 | `get cgate version` | `300 cgate: version=v3.8.0 (build 2348)` |
| 3 | `apiver` | `138-` lines (below) |
| 4 | `login` | `210 Access level: Program` |
| 5 | `event e5s1c1` | `200 OK.` (event stream on the same connection) |
| 6 | `SESSION_ID TAG CBusToolkit v1.18.0 (Build 2754)` | `200 OK.` |
| 7 | `project dir all` | `123 project=HOME repository=SQL ...` |
| 8 | `net list_all` | `135 project=HOME address=//HOME/254 ... state=ok interfaceState=running` |
| 9 | **`pp get_unit_catalog`** | **`420 Access denied.`** |

Toolkit then reported "Could not load Unit Catalog" (`TCGateUnitCatalog.LoadFromCGate`) and stopped.

`apiver` lists the interface versions C-Gate 3.8.0 supports. The relevant ones: `cmd-pp=3.0` (the
parameter-programming command family), `schema-unitspec=1.2`, `schema-patch=1.0`,
`schema-cbusunits=2.0`, `obj-unit=1.8`, `obj-network=1.3`, `cmd-db=2.1`, `cmd-file=1.3`,
`cmd-net=2.1`, `cmd-project=1.4`, `cmd-transform=1.2`, `config=1.6`, `access=1.0`, `event=2.1`,
`cmd-syntax=1.0`. Also present: `ccp=1.2`, `scp=1.0`, `topology=1.0`, `calculator=1.2`.

**The `PP` family exists, and is gated.** Reproduced with this project's own client on the plain port:
`login` answers `210 Access level: Program`, then `pp get_unit_catalog` answers `420 Access denied.`
So `Program` access over the plain command port is **not** enough for `PP`. C-Gate's TLS port
(20123) rejects a client that does not present a certificate (`SSLV3_ALERT_BAD_CERTIFICATE`), so
client-certificate authentication is on, as the manual says it can be. Toolkit presumably gets `PP`
access through that authenticated TLS channel. The proxy could not reproduce that (it speaks plain
to C-Gate and has no client certificate), which is why Toolkit failed behind it.

No public documentation of the `PP` commands was found (searched the manuals, the Clipsal/Schneider
release notes and the web).

## 2. Inferences (not verified)

- Toolkit programs a unit by writing its memory blocks over C-Bus, driven by the `<PP>` values and a
  unit specification from `unitspec/`. C-Gate would be the transport for those writes.
- The unit-programming commands are the undocumented `PP` family (`apiver` reports `cmd-pp=3.0`),
  not `SET`. Only `pp get_unit_catalog` has been seen; the commands that open a programming
  session, read a unit and write it have not.
- `PP` is only available on a client-certificate-authenticated TLS connection (inferred from the
  `420` on the plain port and the certificate requirement on 20123; not proven that the certificate
  is the deciding factor, since the plain port cannot be tested with one).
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

## 4. Toolkit traffic capture (procedure, and what happened)

**Outcome (2026-12-19):** the proxy and VM setup worked, and Toolkit's opening sequence was captured
(section 1.3), but the capture stops at `pp get_unit_catalog`: C-Gate denies `PP` on the plain
upstream connection the proxy uses, so Toolkit never got far enough to read or write a unit. Getting
further needs the TLS client leg described in section 5. The VM was on NAT, so Toolkit reached the
proxy at `10.0.2.2` and the proxy listened on loopback only.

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

## 5. Recommendation

**Keep unit parameters read-only in the MCP server, and do not build `set_unit_param`.**

- This server talks to C-Gate's plain port, and C-Gate answers every `PP` command there with
  `420 Access denied`, even at `Program` access. Unit programming would need the TLS port with a
  client certificate this project does not have, plus a protocol that is undocumented and has to
  be reverse-engineered from Toolkit traffic.
- A wrong memory write can leave a unit misconfigured or unresponsive on the bus; the failure mode
  is physical, not just logical.
- `get_unit` already returns every parameter, including `UnitBlock`, so an agent can inspect and
  record a unit's configuration. Group and unit **names** are changeable today with `set_tag`
  (tag database), which needs none of this.

**Considered and declined (2026-12-19):** continuing the capture by extracting C-Bus Toolkit's own
client certificate and private key from its installation, to present that credential through the
proxy's upstream TLS leg and authenticate as Toolkit to C-Gate's secure port. The proxy's upstream
TLS client leg (certificate pinning, optional client cert) was built and tested so this was
technically possible, but taking a credential provisioned for one application and reusing it to
impersonate that application to a production system was ruled out. The owner confirmed stopping
here.

The only remaining path, if ever revisited: a **separately issued** client certificate (not
Toolkit's), obtained through Schneider/Clipsal's normal provisioning channel, used the same way.
Absent that, no `set_unit_param` tool is implemented, but see section 6 for a read-side follow-on.

## 6. Postscript: configuration is legible via `DBGETXML`, without `PP` access (2026-12-19)

The `PP` *command* (live write access) is gated, as section 5 concludes. But the **tag database**
(`DBGETXML`, which this server already uses on the plain port for `list_groups`/`list_triggers`)
carries the *same* per-unit configuration as a set of plainly named `<PP Name="..." Value="...">`
elements — the same `schema-unitspec` that `apiver` reported (section 1.3). These are not
documented either, but unlike the `UnitBlock` memory dump, most of their names are self-describing
and several directly answer the original question ("how are scenes configured, which groups are
connected to which input/button").

Two fields confirmed by cross-referencing real units in this installation against independently
known facts (the network's named trigger groups, and each switch's room/function):

- **`ControlAppGroupAddress`** — the group address on the unit's secondary application (commonly
  Trigger Control/202) that a control/scene button fires into. `0xff` means none assigned.
- **`GroupAddress`** — one C-Bus lighting (app 56) group address per button/output slot, in slot
  order; this is the same array as `SlotGroups`/the `UnitBlock` `:m:50:` block (confirmed earlier
  in section 1.2), just under its real name.
- **`Application`** (two bytes: primary, secondary) — the same data as the live `GET`
  `Application`/`Application2` parameters, but self-contained within the one `DBGETXML` read, so
  the secondary application can be resolved without a second command.

Verification (read-only, no Toolkit change needed): three real keypads' `ControlAppGroupAddress`
all resolved, via the network's own named trigger groups, to a scene whose name matches the
switch's room or function —

| Unit | `ControlAppGroupAddress` | Resolves to | Consistent with the unit's name? |
|---|---|---|---|
| `FRONT_SW` (front door switch) | 7 | "Front Door Trigger Group" | yes |
| `KITCH_SW` (kitchen switch) | 1 | "Kitchen Trigger Group" | yes |
| `BED2SW` (bed 2 switch) | 2 | "Bed 2 Fan Speed" | yes |
| `SENSFRON` (a PIR sensor, not a keypad) | 255 (none) | — | yes (sensors have no scene button) |

This is a read-only enhancement to `get_unit` (`control_app_group`, `control_app_group_name`,
`button_groups`, and the raw `programming_parameters` dict), not a reopening of section 5's
decision: it uses the same `DBGETXML` command this server already sends on the plain port, adds no
new write path, and needs no certificate.

### 6.1 Key-number-to-array-index mapping, confirmed by a differential test (2026-12-19)

The remaining open question was which array **index** in `GroupAddress`/`button_groups`
corresponds to which physical or virtual button/key number (needed to say "key 3 fires group X",
not just "this unit's keys fire groups X, Y, Z in some order"). Resolved with the owner present, on
a real unit, using only the already-built read tooling — no `PP`/TLS/certificate access, and no
Toolkit traffic capture:

1. `get_unit(29)` ("Bed 2 Switch" / `BED2SW`, a `KEYB2` — 2 physical keys + 6 unused virtual keys)
   read as the baseline: `button_groups = [32, 255, 255, 255, 255, 255, 255, 255, 249]`.
2. In Toolkit, the owner assigned **virtual key 3** to group **43** ("BBQ Downlights"), with
   Function left as "Unused" so nothing would actually fire.
3. `get_unit(29)` read again: `button_groups = [32, 255, 43, 255, 255, 255, 255, 255, 249]` — only
   **index 2** changed, from `255` to `43`. Nothing else in `programming_parameters` or the live
   `parameters` changed except the cached PP `UnitAddress` field correcting a stale `0x8` to the
   unit's real address `0x1d` (29) — the live `Address` parameter was 29 throughout, so this was a
   stale-cache refresh triggered by Toolkit's write, not a re-address. Worth remembering generally:
   tag-database PP values can lag the unit's real state until something (a write, a sync) refreshes
   them.
4. The owner reverted the assignment in Toolkit; `get_unit(29)` confirmed `button_groups` back to
   the original baseline exactly.

**Key N → array index N−1**, confirmed for this `KEYB2` unit (key 3 → index 2, as predicted). Full
picture for `BED2SW`:

| Key # | Index | Role |
|---|---|---|
| 1 (physical) | 0 | group 32, "Bed 2 Fan Light" |
| 2 (physical) | 1 | unused — this key is the scene/fan-speed key, routed via `ControlAppGroupAddress` instead of a `GroupAddress` slot (consistent with the `SceneKeySelector` flag on index 1, section 6) |
| 3–8 (virtual) | 2–7 | unused (index 2 briefly held the test assignment) |
| — (not a key) | 8 | 249, "Indicator Brightness" (shared system slot, not a button) |

Not yet tested: whether this `N → N−1` rule holds for other unit types/key counts (e.g. a `KEYE4`
or `KEYB4` with a different total key count, or a unit where `Index` 8 isn't the Indicator slot).
Treat it as confirmed for `KEYB2`-class units and a reasonable working assumption elsewhere, not a
universal guarantee.

### 6.2 Local scenes: `SceneTable`/`SceneTablePointer` decoded (2026-12-19)

`get_unit("Bed 2 Switch" neighbours like "MBR_LHS")` showed two PP fields flagged in section 1.2 as
genuinely opaque: `SceneTable` (80 bytes) and `SceneTablePointer` (8 bytes). They turn out to be
structured, and the decode is a complete, named match against the owner's real description of a
real scene ("an all-off scene, 19 groups").

**Owner-confirmed mechanism** (from Toolkit's own UI, not derived from bytes): on `MBR_LHS`, Key 1
is set to the secondary (Trigger Control) application, group "Master Bed Trigger Group" (the same
group this server already decodes as `control_app_group` = 5), Function "Trigger 1" (action 1,
named "All lights off" in that group's own action table). **The unit's local scene recall is tied
to that same group** — there is no separately configured "which group does the scene listen to"
value in Toolkit's UI, it reuses `control_app_group`.

Caution on the exact label: per Toolkit's own documentation (section 6.4), "Trigger 1" is Toolkit's
own numbering of this key's first trigger-function slot, not necessarily the action number itself —
the real action is chosen separately, by name, from an "Action Selector" dropdown in a sub-dialog.
Here that chosen action ("All lights off") happens to also be numbered 1 in the group's own action
table, so the two numbers agree, but that is not something the UI label guarantees in general. The
action number this server reports (`Scene.action`, section 6.3) is decoded independently from bytes
and cross-checked against live network behaviour — it does not rely on this UI label at all.

**Byte-level decode of `SceneTable`**, confirmed empirically: a flat array of `(group, level)` byte
pairs. A `0xff, 0xff` pair is padding/unused, not data (a real entry can still have level `0xff` if
only its group byte is non-`0xff`; no case of a real group set to level 255 has been seen yet to
confirm that specifically, but the padding rule itself is unambiguous in every sample below). On
`MBR_LHS`: exactly **19 pairs, every level byte 0** — decoded via this server's own group names:

```
groups 0,1,3,5,6,7,8,10,11,12,13,19,21,26,27,28,43,45,251 -> level 0
```

Every one of those 19 group numbers resolves to a real, named lighting group across the house
(Study Light, Front Entrance Light, Kitchen Downlights, Lounge Light, Porch Light, Stairwell Step
Lights, BBQ Downlights, Deck Downlights, Deck Cupboard GPO, "Awake Mode", and others) — 19 named
groups, all set to 0, matching the owner's description exactly.

### 6.3 Multiple scenes per unit, and the action-number mapping (2026-12-19)

`SceneTablePointer` holds up to 4 byte-offsets into `SceneTable`, for units that store more than
one scene. First correction to an initial, wrong assumption: **the number of non-`0xff` pointer
entries is not a reliable count of configured scenes.** Two units of the identical catalogue number
(`5082NL`: "Bed 2 Switch" and "Bed 3 Switch") both show all 4 pointer slots as non-`0xff`
(`162, 182, 202, 222`), yet both have **zero** real scene data (every byte in every slot is
`0xff`). Two other units of that same catalogue number ("MBR_LHS", "MBR_RHS") show only the first
pointer slot as non-`0xff`, and both *do* have real scene data. The pointer pattern reflects
something about the unit model's fixed storage layout, not which slots are actually in use; only
the bytes themselves say whether a slot holds a scene.

Stronger confirmation, and the action-number mapping, came from a unit that already has **multiple
real scenes**: "Kitchen Switch" (`KITCH_SW`), decoded from its `SceneTable` into 3 slots at offsets
0, 20 and 40 (pointer values 162, 182, 202 — the same 20-byte spacing seen elsewhere). Its three
decoded scenes, by group number and level:

| Slot (array index) | Decoded entries (group: level) |
|---|---|
| 0 | `{18: 153, 40: 153, 22: 255}` |
| 1 | `{18: 255, 40: 255, 22: 255}` |
| 2 | `{18: 153, 40: 76, 22: 204}` |

These exact numbers were **independently observed live, earlier in this engagement** (Phase 4's
write-tool test, before any of this decoding work), by firing `trigger_action` on this network's
"Kitchen Trigger Group" (a *different* group, app 202) with actions 1, 2 and 3 and reading back
the resulting levels of groups 18, 22 and 40 ("Kitchen Bench/Pendants/Downlights Light Limit"):
after action 1 the levels matched slot 0 exactly, after action 2 they matched slot 1, after action
3 they matched slot 2. **Slot index + 1 = the action number that recalls it** — confirmed against
real, previously-and-independently-captured network behaviour, not just a plausible byte pattern.

This also settles section 6.2's mechanism for the general case: `get_unit`'s `scenes` field reports
each scene's `action` number directly, decoded this way, rather than requiring the owner to state
it from Toolkit each time. Action 0 was not exercised in the live test that confirmed this and may
not use a stored slot at all (it is commonly a built-in "all off" on many trigger applications,
not necessarily unit-specific stored data) — `get_unit` will report whatever `action` number a
slot's position implies, including 1 for the first slot, but action 0 specifically remains
untested.

### 6.4 Corroborated against vendor documentation (2026-12-19)

The owner extracted C-Bus Toolkit's own compiled help file (`docs/Toolkit Help.chm`, converted to
`docs/extracted_html/` and `docs/markdown_output/`) for use as a local reference. **Not committed**
(copyrighted vendor material, same treatment as `Clipsal_PDFs/`; gitignored). References below are
by topic title/ID so anyone with the same extraction can look them up; no extended passages are
reproduced here.

This corroborates, and in one place corrects the framing of, sections 6.2/6.3:

- **Format confirmed.** "Scenes tab" (topic 10012, for a wired key input unit): "a scene command is
  composed of a Lighting Type group selection and a defined power level in percent... up to 10
  commands". Matches our decode exactly: `(group, level)` byte pairs, no separate per-entry ramp
  byte, and 10 pairs = 20 bytes per slot, the exact spacing we derived from `SceneTablePointer`.
- **Scene capacity varies by unit/model, not a fixed 4.** The same topic: "you can create up to
  eight scenes" for this unit family, while the real units sampled in 6.3 only ever showed 4
  pointer slots. Independently corroborates the 6.3 finding that pointer-slot count reflects a
  model's storage layout, not a universal constant, and that real scene count must come from the
  bytes, not from counting non-`0xff` pointers.
- **The (group, action) pair for remote recall belongs to the *scene*, not the key.** "Scene Manager
  for wired C-Bus networks" (1036) and the eDLT equivalent (18871): each stored scene has its own
  "Scene Trigger Control" (group) and "Action Selector" (action) for remote triggering, set in the
  Scene Manager dialog itself. "Remote triggering using a scene action selector" (714) confirms this
  explicitly: *multiple scenes, on different units*, can be assigned to the *same* action selector,
  so one key press can recall several independent units' scenes at once. This matches and explains
  6.3's finding cleanly: each unit independently decides which action number recalls its own stored
  scene; it is not a property of the key that fires the trigger.
- **Revises how "Function: Trigger 1" should be read** (see the caution added to section 6.2 above):
  per "Scene macro function (wired)" (11944) and "Remote triggering using a scene action selector"
  (714), a key's "Trigger N" function label is Toolkit's own slot numbering, and the actual action
  sent is chosen separately by name from an Action Selector dropdown. The two numbers agreeing on
  `MBR_LHS` does not mean they always will.
- **Partial explanation of the raw press-type fields.** "Key function tab" (4903) lists exactly four
  press/release types — Short press, Short release, Long press, Long release — matching `JPCommand`
  /`SRCommand`/`LPCommand`/`LRCommand` 3-for-4 by initials (`SR`, `LP`, `LR`; `JP` is very likely
  "Short Press" by elimination, though that specific initial is not confirmed anywhere in the
  docs). "Modify scene macro function (wired)" (11946) lists the named macro functions a key can
  run on each press type (On, Off, Dimmer, Timer, Bell Press, and others) — still **not** found:
  which raw byte value corresponds to which named macro function, so the specific numbers already
  seen in `JPCommand` (12 on `MBR_LHS`, 14 on `BED2SW`) remain undecoded at the byte level.
- **Real-world match, not just plausible.** "C-Bus Scenes" (3575) gives, as its own first example of
  a scene's use: "turn off all the lights in a home from the master bedroom key input unit" — close
  to a verbatim description of the exact scene decoded in section 6.2.

### 6.5 Correction to 6.1: keys map to blocks through `BlockAllocation` (2026-12-19)

The "key N is array index N-1" rule in 6.1 is wrong in general. `GroupAddress` is indexed by
**block**. `BlockAllocation` holds one bitmask per key (entry 0 is key 1) naming the blocks that
key drives, and `SecondApplicationBlocks` flags the blocks on the secondary application. `BED2SW`
allocates key N to block N, so the 6.1 differential test could not tell the two apart.

| Unit | `BlockAllocation` (first entries) | Result |
|---|---|---|
| `MBR_SW` (4 keys) | `1 2 14 8` (hex) | key 3 drives blocks 2 and 4: both bedside GPOs |
| `FRONT_SW` | `2 4 1 8` | key 1 is group 1; key 2 is group 5 on application 202 |
| `LOUN_SW` | `1 2 4 8 10 1` | key 5 is block 4; key 6 is block 0 |

The Toolkit help "Blocks tab" topic agrees that blocks are assigned to keys. `get_unit` now
reports this as `keys`. **Not yet confirmed with the owner** by pressing keys or in Toolkit.


### 6.6 Output channel logic (2026-12-20)

`LogicGA13Associations`..`LogicGA16Associations` hold one flag per channel for the group at
`GroupAddress` positions 13..16. On the two dimmers that use them, all five limit groups land on
the channel they are named after (e.g. "Kitchen Pendants Light Limit" on the Kitchen Pendants
channel). `get_unit` reports this as `logic`. `LogicFunction` is 0 everywhere here. `RELAY4` uses `LogicGA0..5Associations`, which is not decoded.

**Confirmed with the owner (2026-12-20):** with the kitchen lights and their limit groups at 100%,
recalling the kitchen scene that sets the limits to 30%, 60% and 80% visibly dimmed the lights,
while the Kitchen Downlights group still read 100%. So 0 is AND, and a group's level is not
necessarily the channel's output. The `DIMMER3` associations were not tested.

### 6.7 Some press commands named from the sensor functions (2026-12-20)

`JPCommand`, `SRCommand`, `LPCommand` and `LRCommand` hold each key's command for short press,
short release, long press and long release. On the sensors here, keys match the four sensor
function tables in Toolkit's help exactly (Day Move, Night Move, Sunset, Any Move), which gives
`0x0` idle, `0x7` retrigger timer, `0xd` on and `0xf` off. `PIRLightMovement`, `PIRDarkMovement`
and `PIRDark` are bitmasks of the keys that movement in light, movement in dark and darkness
operate. Other codes (`0x1`, `0x2`, `0xb`, `0xc`, `0xe` seen) are not identified. This is a
match against documentation, **not confirmed on hardware**.

Open question (2026-12-20): the kitchen lights come on when the owner walks in during the day.
Either the sensor counts the kitchen as dark (Night Move), or retrigger timer also switches on a
group that is off. Not yet distinguished.

### 6.8 Sweep fan controller settings (2026-12-20)

`RestrikeDelay` is the fan's kickstart time in 16 ms steps. **Confirmed with the owner:**
`SFR_B2` stored 188 with a 3 second kickstart, and 125 after they changed it to 2 seconds in
Toolkit. `ChangeOverDelay` uses the same step by inference (63 and 62 both show as 1 second).
`get_unit` reports these as `fan`, with the speed thresholds, labels and trigger wiring.
`PowerUpDelay` and `StandAloneConfig` are not decoded.

The speed count is in the two thresholds (`LowToMedThresholdLevel`, `MedToHighThresholdLevel`).
**Confirmed with the owner** by changing `SFR_B2` in Toolkit: 3 speeds stored 85 and 170, 2
speeds 127 and 127, 1 speed 0 and 0. The labels did not change.

### 6.9 `LogicFunction` values (2026-12-20)

**Confirmed with the owner:** setting `DIMMER2` channel 5 to "maximum" in Toolkit changed only
its `LogicFunction` entry, from 0 to 1. So 0 is minimum (AND) and 1 is maximum (OR), per channel.
