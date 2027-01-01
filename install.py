"""Install the native Linux runtime from an extracted, checksum-verified Blockwart package."""

import argparse
from pathlib import Path
import os, platform, shutil, subprocess
from access import ROOT, available, choose, options, save

FILES = """LICENSE README.md README.de.md SECURITY.md CONTRIBUTING.md Pilot.md MCP-Pruefung.md
Agenten.md Agent-Start.md Agent-Start.de.md Pruefung.md run-local.sh stop-local.sh mcp.py
openclaw_setup.py blockwart_memory.py skills/blockwart/SKILL.md agentcheck.py tools.json
access.py blockwart.service bin/blockwart-mcp dist/plattenblick.svg dist/app.css dist/app.js
dist/example.json dist/index.html dist/SKILL.md web/plattenblick.svg docs/inventory.png""".split()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--port", type=int, default=39741)
    parser.add_argument("--check", action="store_true")
    options(parser)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if platform.system() != "Linux" or platform.machine() != "x86_64":
            raise ValueError("This binary requires Linux x86-64")
        config = choose(args)
        dest = args.destination.expanduser().absolute()
        if dest.exists() or dest.is_symlink() or not dest.parent.is_dir():
            raise ValueError("Use a new directory under an existing parent")
        available("127.0.0.1", args.port)
        files = FILES + [
            str(p.relative_to(ROOT))
            for glob in ("docs/*.md", "examples/*.json")
            for p in ROOT.glob(glob)
        ]
        for name in files:
            p = ROOT / name
            if (
                not p.is_file()
                or p.is_symlink()
                or not p.resolve().is_relative_to(ROOT)
            ):
                raise ValueError(f"Missing or invalid package file {name}")
        print(f"{dest} · http://127.0.0.1:{args.port}/")
        if args.check:
            return
        dest.mkdir(mode=0o700)
        for name in files:
            to = dest / name
            to.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / name, to)
            to.chmod(
                0o700 if name.startswith("bin/") or name.endswith(".sh") else 0o600
            )
        (dest / "Port.txt").write_text(str(args.port) + "\n", encoding="ascii")
        (dest / "runtime").mkdir(mode=0o700)
        save(dest / "Access.json", config)
        print(
            "Installed. Run ./run-local.sh in the installation directory or configure blockwart.service."
        )
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
