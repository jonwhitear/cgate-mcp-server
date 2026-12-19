#!/usr/bin/env python3
"""Generate a short-lived self-signed certificate for ``cgate_proxy.py --tls-cert``.

Standard library plus the ``openssl`` command (macOS LibreSSL is fine). The private key stays on
this machine under ``captures/tls/`` (gitignored); never copy or commit it.

    uv run python -I scripts/make_proxy_cert.py --san 192.168.1.99 --san proxy.example

Pass every address or name the client will use to reach the proxy as ``--san``. If the client
refuses the certificate, import ``proxy-cert.pem`` into its trusted root store for the duration
of the capture and remove it afterwards.
"""

from __future__ import annotations

import argparse
import ipaddress
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG = """[req]
distinguished_name = dn
x509_extensions = v3
prompt = no
[dn]
CN = cgate-proxy (temporary, Phase 6 capture)
[v3]
subjectAltName = {alt}
basicConstraints = critical, CA:TRUE
keyUsage = critical, digitalSignature, keyEncipherment, keyCertSign
extendedKeyUsage = serverAuth
"""


def san_entry(value: str) -> str:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return f"DNS:{value}"
    return f"IP:{value}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--san", action="append", required=True, metavar="NAME_OR_IP")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default="captures/tls")
    args = ap.parse_args()

    openssl = shutil.which("openssl")
    if openssl is None:
        print("openssl not found", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cert, key = out / "proxy-cert.pem", out / "proxy-key.pem"
    with tempfile.NamedTemporaryFile("w", suffix=".cnf", delete=False) as cnf:
        cnf.write(CONFIG.format(alt=", ".join(san_entry(s) for s in args.san)))
    try:
        subprocess.run(  # noqa: S603
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-sha256",
                "-days",
                str(args.days),
                "-config",
                cnf.name,
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            capture_output=True,
        )
    finally:
        Path(cnf.name).unlink(missing_ok=True)
    key.chmod(0o600)
    fp = subprocess.run(  # noqa: S603
        [openssl, "x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256", "-dates"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    print(f"certificate: {cert}\nprivate key: {key} (keep local)\n{fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
