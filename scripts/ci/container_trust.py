"""Check emSign trust offline inside the built application image (issue #330)."""

import hashlib
import re
import ssl
import subprocess
import sys
from pathlib import Path

import pip
from pip._vendor import certifi

# SHA-256 over DER, not filenames, certificate labels or PEM formatting.
EMSIGN = {
    "G3": "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b",
    "C1": "125609aa301da0a249b97a8239cb6a34216f44dcac9f3954b14292f2e8c8608f",
    "C3": "bc4d809b15189d78db3e1d8cf4f9726a795da1643ca5f1358e1ddb0edc0d7eb3",
    "G1": "40f6af0346a99aa1cd1d555a4e9cce62c7f9634603ee406615833dc8c8d00367",
}


def check_roots(source: str, context: ssl.SSLContext) -> bool:
    roots = {hashlib.sha256(der).hexdigest() for der in context.get_ca_certs(binary_form=True)}
    trusted = {name for name, fingerprint in EMSIGN.items() if fingerprint in roots}
    print(f"source={source} ca_count={len(roots)} emSign={','.join(sorted(trusted)) or 'none'}")
    return trusted == {"G1"}


def main() -> None:
    version = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Version}", "ca-certificates"], text=True
    )
    print(
        f"python={sys.version.split()[0]} ca-certificates={version} "
        f"pip={pip.__version__} pip_certifi={certifi.__version__}"
    )
    # Same entry point as release_github and monitoring_probe, with no overrides.
    default = ssl.create_default_context()
    valid = check_roots("python_default", default)

    # OpenSSL normally loads hashed capath entries lazily during a handshake.
    capath = ssl.get_default_verify_paths().capath
    if not capath:
        raise SystemExit("missing system CA directory")
    directory = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for path in Path(capath).iterdir():
        if re.fullmatch(r"[0-9a-f]{8}\.[0-9]+", path.name):
            directory.load_verify_locations(cafile=str(path))
    valid &= check_roots("system_capath", directory)
    valid &= check_roots("pip_certifi", ssl.create_default_context(cafile=certifi.where()))
    if not valid:
        raise SystemExit("expected only emSign G1; G3, C1 and C3 must not be trusted")


if __name__ == "__main__":
    main()
