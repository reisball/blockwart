"""Run the browser journeys in order against one fresh, disposable Linux fixture."""

import os
import subprocess
import sys
import time
from pathlib import Path

assert __debug__
suite = Path("test-runtime/suite")
if suite.exists():
    sys.exit("Use a clean checkout: test-runtime/suite already exists.")

env = dict(os.environ, BW_TEST_PORT="39764")
with subprocess.Popen([sys.executable, "tests/ui_fixture.py"], env=env) as fixture:
    try:
        deadline = time.monotonic() + 120
        while not (suite / "running").exists():
            if fixture.poll() is not None:
                sys.exit("UI fixture exited before startup")
            if time.monotonic() >= deadline:
                sys.exit("UI fixture did not become ready")
            time.sleep(0.2)
        for test in (
            "preferences",
            "remember",
            "access",
            "browser",
            "graph",
            "wallet",
            "source-ui",
            "workflows",
            "live-ui",
            "compute-ui",
            "interfaces-ui",
            "projects-ui",
            "inventory-ui",
            "skills-ui",
        ):
            if fixture.poll() is not None:
                sys.exit("UI fixture exited during testing")
            cmd = (
                [sys.executable, "tests/workflows.py"]
                if test == "workflows"
                else ["node", f"tests/{test}.mjs"]
            )
            subprocess.run(cmd, check=True, env=env, timeout=100)
    finally:
        if suite.is_dir():
            (suite / "done").touch()
        fixture.wait(timeout=45)
    if fixture.returncode:
        sys.exit(fixture.returncode)
