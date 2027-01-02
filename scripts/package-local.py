"""Build a local release from explicit, non-runtime inputs and verify its contents."""

from pathlib import Path
import hashlib, zipfile, os, posixpath, re

assert __debug__
os.chdir(Path(__file__).resolve().parents[1])
version = Path("VERSION").read_text().strip()
assert (
    f'version = "{version}"'
    in Path("Cargo.toml").read_text().split("[dependencies]")[0]
)
# The installed CLI and existing updaters expect these exact entry points.
# Keep the development tree buildable without keeping two copies in Git.
entrypoints = {
    "deploy": "install.py access.py updates.py",
    "deploy/windows": "Start.cmd Stop.cmd Install.ps1 Start.ps1 Update.ps1",
    "deploy/linux": "blockwart blockwart.service run-local.sh stop-local.sh",
    "agents": "tools.json agentcheck.py mcp.py openclaw_setup.py blockwart_memory.py",
}
layout = {
    name: f"{folder}/{name}"
    for folder, names in entrypoints.items()
    for name in names.split()
}
runtime_paths = {path: name for name, path in layout.items()}
layout.update(
    {
        "Agent-Start.md": "docs/agent-setup.md",
        "Agent-Start.de.md": "docs/agent-setup-de.md",
        "Agenten.md": "docs/agents-de.md",
        "Pilot.md": "docs/pilot-de.md",
        "MCP-Pruefung.md": "docs/mcp-checks-de.md",
        "Pruefung.md": "docs/verification-de.md",
    }
)
files = """VERSION LICENSE README.md README.de.md SECURITY.md CONTRIBUTING.md
docs/inventory.png skills/blockwart/SKILL.md dist/SKILL.md Cargo.toml Cargo.lock
package.json package-lock.json scripts/build.mjs scripts/package-local.py
.gitattributes .gitignore bin/blockwart-mcp dist/plattenblick.svg dist/app.css
dist/app.js dist/example.json dist/index.html""".split()
files.extend(runtime_paths)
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
assert len(files) == len(set(files)) and not layout.keys() & set(files)
layout.update({name: name for name in files})


def content(name):
    """Keep local links usable after the installer selects runtime files."""
    source = layout[name]
    data = Path(source).read_bytes()
    if not name.endswith(".md"):
        return data

    def link(match):
        path, sep, fragment = match[1].partition("#")
        if not path or ":" in path or path.startswith("/"):
            return match[0]
        dest = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
        dest = runtime_paths.get(dest, dest)
        assert dest in layout, (source, dest)
        relative = posixpath.relpath(dest, posixpath.dirname(name) or ".")
        return f"]({relative}{sep}{fragment})"

    return re.sub(r"\]\(([^)]+)\)", link, data.decode()).encode()


for name in layout.values():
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
    for name in layout:
        archive.writestr("Blockwart/" + name, content(name))
        if name.startswith("bin/") or name.endswith(".sh") or name == "blockwart":
            member = archive.getinfo("Blockwart/" + name)
            member.create_system = 3
            member.external_attr = 0o100755 << 16
with zipfile.ZipFile(dest) as archive:
    assert archive.testzip() is None
    assert {x.removeprefix("Blockwart/") for x in archive.namelist()} == set(layout)
    for name in layout:
        assert archive.read("Blockwart/" + name) == content(name)
Path("Blockwart-lokal.sha256").write_text(
    hashlib.sha256(dest.read_bytes()).hexdigest() + "  " + dest.name + "\n",
    encoding="ascii",
)
print(
    "ZIP verified",
    len(layout),
    "files",
    dest.stat().st_size,
    "bytes",
    hashlib.sha256(dest.read_bytes()).hexdigest(),
)
