"""Start a disposable UI test server for fifteen minutes or until the done marker."""

from pathlib import Path
import subprocess, os, time

p = Path("test-runtime/suite")
assert __debug__
os.umask(0o077)
p.mkdir(parents=True)
env = dict(
    os.environ,
    BW_PORT="39764",
    BW_TEST_PORT="39764",
    BW_DIR=str(p),
    BW_TEST_ROOT=str(p),
    NO_PROXY="127.0.0.1",
)
for key in ["BAO_ADDR", "BAO_TOKEN", "BW_ALLOWED_HOSTS"]:
    env.pop(key, None)
proc = subprocess.Popen(["./bin/blockwart-mcp"], env=env)
try:
    for _ in range(60):
        assert proc.poll() is None
        if (p / "setup.key").exists():
            break
        time.sleep(0.2)
    time.sleep(0.4)
    assert proc.poll() is None and (p / "setup.key").exists()
    for test in ["flow", "context", "operations"]:
        subprocess.run(["python3", "tests/" + test + ".py"], check=True, env=env)
    (p / "running").write_text("OK")
    for i in range(1800):
        if (p / "done").exists():
            break
        time.sleep(0.5)
finally:
    proc.terminate()
    proc.wait(15)
