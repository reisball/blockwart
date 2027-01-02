"""Run from the project root on Linux. Creates a fresh, isolated test catalog."""

import os, subprocess, sys, time, uuid
from pathlib import Path

assert __debug__
os.umask(0o077)
# CI runs the Chrome fixture on 39764 alongside this isolated catalog.
port = "39742" if sys.argv[1:] == ["--parallel-ui"] else "39764"
folder = Path("test-runtime") / ("qa-" + uuid.uuid4().hex)
folder.mkdir(parents=True)
env = dict(
    os.environ,
    BW_PORT=port,
    BW_DIR=str(folder),
    BW_TEST_PORT=port,
    BW_TEST_ROOT=str(folder),
    NO_PROXY="127.0.0.1",
)
for k in ["BAO_ADDR", "BAO_TOKEN", "BW_ALLOWED_HOSTS"]:
    env.pop(k, None)
proc = subprocess.Popen(["./bin/blockwart-mcp"], env=env)
try:
    for _ in range(90):
        assert proc.poll() is None
        if (folder / "setup.key").is_file():
            break
        time.sleep(0.2)
    time.sleep(0.5)
    assert proc.poll() is None and (folder / "setup.key").exists()
    for (
        name
    ) in "flow permissions context operations agent restore compute interfaces projects roundtrip integrations proxmox skills queries probes adoption handoff grants".split():
        subprocess.run(
            [sys.executable, "tests/" + name + ".py"], check=True, env=env, timeout=140
        )
finally:
    proc.terminate()
    proc.wait(15)
