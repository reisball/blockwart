"""Exercise the actual two-worker launcher with a tiny disposable suite."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ci/run-tests.sh"


def test_selected_files_are_unique_and_present():
    files = (SCRIPT.parent / "parallel-tests.txt").read_text().splitlines()
    assert files and len(files) == len(set(files))
    assert "tests/test_gitea_migration_export.py" not in files
    assert all((ROOT / path).is_file() for path in files)


@pytest.mark.parametrize(
    ("export", "failure", "codes"),
    [
        ("", "", "0 rest=0"),
        ("false", "", "0 rest=0"),
        ("true", "one", "1 rest=0"),
        ("true", "two", "0 rest=1"),
    ],
)
def test_launcher_requires_both_workers(tmp_path, export, failure, codes):
    scripts = tmp_path / "scripts/ci"
    scripts.mkdir(parents=True)
    (scripts / "parallel-tests.txt").write_text("tests/test_one.py\n")
    (scripts / "check_evidence.py").write_text(
        "import sys, xml.etree.ElementTree as ET\n"
        "from pathlib import Path\n"
        "names = [case.get('name') for path in sys.argv[1:] "
        "for case in ET.parse(path).iter('testcase')]\n"
        "Path('observed').write_text(','.join(sorted(names)))\n"
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    for name in ("one", "two", "gitea_migration_export"):
        (tests / f"test_{name}.py").write_text(
            f"def test_{name}(tmp_path):\n    assert {name != failure}\n"
        )
    binary = Path(sys.executable).parent
    env = dict(
        os.environ,
        PATH=f"{binary}:{os.environ['PATH']}",
        RUN_EXPORT=export,
        PYTEST_ADDOPTS="",
        BLOCKWART_TEST_PG_URL="postgresql://test@localhost/unused",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    run = subprocess.run(
        ["bash", str(SCRIPT)], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60
    )
    assert run.returncode == int(bool(failure)), run.stdout + run.stderr
    assert f"selected={codes}" in run.stdout
    if failure:
        assert not (tmp_path / "observed").exists()
    else:
        prefix = "" if export == "false" else "test_gitea_migration_export,"
        assert (tmp_path / "observed").read_text() == prefix + "test_one,test_two"


@pytest.mark.parametrize("source", ["environment", "config"])
def test_workers_execute_bodies_despite_setup_plan(tmp_path, source):
    scripts = tmp_path / "scripts/ci"
    scripts.mkdir(parents=True)
    (scripts / "parallel-tests.txt").write_text("tests/test_one.py\n")
    (scripts / "check_evidence.py").write_text("raise SystemExit(0)\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    for name in ("one", "two"):
        (tests / f"test_{name}.py").write_text(f"def test_{name}():\n    assert False\n")
    env = dict(
        os.environ,
        PATH=f"{Path(sys.executable).parent}:{os.environ['PATH']}",
        BLOCKWART_TEST_PG_URL="postgresql://test@localhost/unused",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        PYTEST_ADDOPTS="--setup-plan" if source == "environment" else "",
    )
    if source == "config":
        (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = --setup-plan\n")
    run = subprocess.run(
        ["bash", str(SCRIPT)], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60
    )
    assert "selected=1 rest=1" in run.stdout, run.stdout + run.stderr
    assert run.returncode == 1
