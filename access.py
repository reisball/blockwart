"""Choose an explicit listener policy before installing or starting Blockwart."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
NETWORKS = [
    ipaddress.ip_network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
]


def private(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in NETWORKS):
        raise ValueError(f"{ip} is not a private LAN address")
    return str(ip)


def available(address, port):
    if not 1024 <= port <= 65535:
        raise ValueError("Port must be 1024–65535")
    with socket.socket() as test:
        test.bind((address, port))


def options(parser):
    parser.add_argument("--lang", choices=["en", "de"], default="en")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--local-only", action="store_true")
    mode.add_argument("--lan", metavar="SERVER_IP")
    parser.add_argument(
        "--web", default="", help="Comma-separated private IPv4 clients"
    )
    parser.add_argument(
        "--mcp", default="", help="Comma-separated private IPv4 clients"
    )
    parser.add_argument("--certificate")
    parser.add_argument("--key", help="Path to the server's private key")
    parser.add_argument("--https-port", type=int, default=8443)
    parser.add_argument("--confirm-lan", action="store_true")


def choose(args):
    def t(en, de):
        return de if args.lang == "de" else en

    asked = not args.lan and not args.local_only and sys.stdin.isatty()
    if asked:
        choice = (
            input(
                t(
                    "Where will you use Blockwart? [Enter] Only here / [lan] Private LAN / [q] Cancel ",
                    "Wo nutzt du Blockwart? [Enter] Nur hier / [lan] Privates LAN / [q] Abbrechen ",
                )
            )
            .strip()
            .lower()
        )
        if choice not in ("", "lan"):
            raise SystemExit("Cancelled / Abgebrochen")
        if choice == "lan":
            args.lan = input(
                t("Private server IPv4 address: ", "Private IPv4 des Servers: ")
            ).strip()
            if not args.lan:
                raise ValueError("Missing server IP / Serveradresse fehlt")
            args.https_port = int(input("HTTPS-Port [8443] ") or "8443")
            args.web = input(
                t(
                    "Browser client IPs, comma-separated (blank disables): ",
                    "Browser-IPs, Komma getrennt (leer deaktiviert): ",
                )
            )
            args.mcp = input(
                t(
                    "MCP client IPs, comma-separated (blank disables): ",
                    "MCP-IPs, Komma getrennt (leer deaktiviert): ",
                )
            )
            args.certificate = input(
                t(
                    "Trusted TLS certificate chain (PEM path): ",
                    "Vertrauenswürdige TLS-Zertifikatskette (PEM-Pfad): ",
                )
            )
            args.key = input(
                t("Private key path: ", "Pfad der privaten Schlüsseldatei: ")
            )
    if not args.lan:
        if any((args.web, args.mcp, args.certificate, args.key, args.confirm_lan)):
            raise ValueError("Missing --lan SERVER_IP")
        print(t("Local only", "Nur auf diesem Computer"))
        return None
    address = private(args.lan)
    web, mcp = [
        sorted({private(x.strip()) for x in group.split(",") if x.strip()})
        for group in (args.web, args.mcp)
    ]
    if not (web or mcp) or not args.certificate or not args.key:
        raise ValueError(
            t(
                "LAN requires explicit clients, a trusted TLS certificate and private key.",
                "LAN benötigt freigegebene Clients, TLS-Zertifikat und Schlüssel.",
            )
        )
    cert, key = [
        Path(p).expanduser().resolve(strict=True) for p in (args.certificate, args.key)
    ]
    if key.stat().st_mode & 0o007:
        raise ValueError(
            "Private key must not be world accessible / Schlüsselrechte prüfen"
        )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key, password=lambda: b"")
    subprocess.run(
        ["openssl", "x509", "-in", str(cert), "-checkend", "0", "-noout"],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    result = subprocess.check_output(
        ["openssl", "x509", "-in", str(cert), "-checkip", address, "-noout"], text=True
    )
    if "does match certificate" not in result:
        raise ValueError("Certificate needs an IP SAN for " + address)
    available(address, args.https_port)
    url = f"https://{address}:{args.https_port}"
    print(t("Confirm private HTTPS access", "Privaten HTTPS-Zugriff bestätigen"))
    for path, clients in [("/", web), ("/mcp", mcp)]:
        print(url + path, "→", ", ".join(clients) or t("disabled", "deaktiviert"))
    if not args.confirm_lan and (
        not sys.stdin.isatty()
        or input(t("Type LAN to confirm: ", "Zum Bestätigen LAN eingeben: ")) != "LAN"
    ):
        raise SystemExit(
            "No change. Explicitly confirm access / Keine Änderung ohne Bestätigung"
        )
    return dict(
        address=address,
        port=args.https_port,
        web=web,
        mcp=mcp,
        certificate=str(cert),
        key=str(key),
        confirmed=True,
    )


def save(path, config):
    if config is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(config, f)
    os.replace(f.name, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options(parser)
    args = parser.parse_args()
    if not (args.lan or args.local_only or sys.stdin.isatty()):
        parser.error("Choose --local-only or --lan")
    try:
        save(ROOT / "Access.json", choose(args))
        print("Restart to activate / Zum Aktivieren neu starten")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
