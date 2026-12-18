# scripts

Standard-library Python, run with `python -I`. None of these depend on the `cbus_mcp` package.

## cgate_probe.py

Read-only probe for a live C-Gate. Every command goes through a hard-coded allowlist
(`NOOP GET SHOW TREEXML TREE DBGET DBGETXML HELP ID OID`, plus the exact forms `LOGIN` and
`PROJECT LIST`); anything else is refused before it reaches the socket. There is no
free-form command argument.

```
# Save HELP for the commands the plan uses into docs/cgate-help/
uv run python -I scripts/cgate_probe.py --host <cgate-host> --project HOME --network 254 --help-all

# HELP for one topic
uv run python -I scripts/cgate_probe.py --host <cgate-host> --project HOME --network 254 --help-for "NET"

# Main capture; optional --group (app 56) and --unit to read
uv run python -I scripts/cgate_probe.py --host <cgate-host> --project HOME --network 254 --group 1 --unit 1
```

Raw output goes to `captures/<UTC stamp>/NN_<step>.txt`. `captures/` is gitignored because
it contains real names and layout.

## sanitise_captures.py

Turns a raw capture directory into committable fixtures, replacing group and unit names,
labels, serial numbers and OIDs while keeping the wire format:

```
uv run python -I scripts/sanitise_captures.py captures/<stamp> tests/fixtures
```

Before committing fixtures, grep them for real names and check the distinct `TagName`
values, for example:

```
grep -o -h -E "<TagName>[^<]*</TagName>" tests/fixtures/*.txt | sed -E 's/[0-9]+/N/g' | sort | uniq -c
```

## cgate_proxy.py

A logging TCP proxy for the Phase 6 spike: point C-Bus Toolkit at it instead of C-Gate and it
records every line each side sends. It forwards bytes unchanged, so **it is not read-only**:
whatever the client sends reaches C-Gate. Use it only with the owner present and a non-critical
unit. See `docs/spike-unit-programming.md` section 4.

```
# loopback only (same machine as the client)
uv run python -I scripts/cgate_proxy.py --upstream-host <cgate-host>

# reachable from another machine: you must name the allowed client(s)
uv run python -I scripts/cgate_proxy.py --upstream-host <cgate-host> \
  --listen-host 0.0.0.0 --listen-port 20023 --allow-client <toolkit-ip>
```

The log goes to `captures/proxy-<UTC stamp>.log` (gitignored): `HH:MM:SS.mmm #conn >> line` for
client to C-Gate and `<<` for the reverse. `LOGIN <user> <password>` is logged as
`LOGIN <credentials redacted>`, and very long lines are truncated in the log only.
