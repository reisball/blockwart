"""Build a local release from explicit, non-runtime inputs and verify its contents."""

from pathlib import Path
import hashlib, zipfile, os

assert __debug__
os.chdir(Path(__file__).resolve().parent)
version = Path("VERSION").read_text().strip()
assert (
    f'version = "{version}"'
    in Path("Cargo.toml").read_text().split("[dependencies]")[0]
)
files = """blockwart updates.py VERSION Update.ps1 install.py access.py blockwart.service LICENSE README.md README.de.md SECURITY.md CONTRIBUTING.md docs/inventory.png Pilot.md MCP-Pruefung.md Agenten.md Agent-Start.md Agent-Start.de.md Pruefung.md Start.cmd Stop.cmd Start.ps1 Install.ps1 run-local.sh stop-local.sh mcp.py openclaw_setup.py blockwart_memory.py skills/blockwart/SKILL.md dist/SKILL.md agentcheck.py tools.json Cargo.toml Cargo.lock package.json package-lock.json build.mjs .gitattributes .gitignore bin/blockwart-mcp dist/plattenblick.svg dist/app.css dist/app.js dist/example.json dist/index.html package-local.py""".split()
for mask in [
    "src/**/*.rs",
    "web/*.js",
    "web/*.svelte",
    "web/*.css",
    "web/*.html",
    "web/*.svg",
    "docs/*.md",
    "tests/*.py",
    "tests/*.mjs",
    "examples/*.json",
]:
    files.extend(sorted(f.as_posix() for f in Path(".").glob(mask)))
for name in files:
    p = Path(name)
    assert p.resolve().is_relative_to(Path.cwd()) and p.is_file() and not p.is_symlink()
    assert not any(
        part in ("runtime", "test-runtime", ".npm", "node_modules", ".cache")
        for part in p.parts
    )
    assert p.suffix not in (".log", ".key", ".pem", ".db")
dest = Path("Blockwart-lokal.zip")
assert (
    Path("dist/SKILL.md").read_bytes() == Path("skills/blockwart/SKILL.md").read_bytes()
)
with zipfile.ZipFile(
    "blockwart-skill.zip", "w", compression=zipfile.ZIP_DEFLATED
) as skill:
    skill.write("skills/blockwart/SKILL.md", "SKILL.md")
with zipfile.ZipFile(
    dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
) as archive:
    for name in files:
        archive.write(name, "Blockwart/" + name)
        if name.startswith("bin/") or name.endswith(".sh") or name == "blockwart":
            member = archive.getinfo("Blockwart/" + name)
            member.create_system = 3
            member.external_attr = 0o100755 << 16
with zipfile.ZipFile(dest) as archive:
    assert archive.testzip() is None
    assert {x.removeprefix("Blockwart/") for x in archive.namelist()} == set(files)
    for name in files:
        assert archive.read("Blockwart/" + name) == Path(name).read_bytes()
Path("Blockwart-lokal.sha256").write_text(
    hashlib.sha256(dest.read_bytes()).hexdigest() + "  " + dest.name + "\n",
    encoding="ascii",
)
print(
    "ZIP verified",
    len(files),
    "files",
    dest.stat().st_size,
    "bytes",
    hashlib.sha256(dest.read_bytes()).hexdigest(),
)
