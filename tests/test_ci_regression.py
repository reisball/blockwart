"""Run the regression CLI against a disposable suite, with the real evidence checker."""

import os
import re
import runpy
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[1] / "scripts/ci"
REQUIRED = runpy.run_path(str(CI / "check_evidence.py"))["REQUIRED"]
EXPORTER = "tests/test_gitea_migration_export.py"
SELECTED = [f"tests/test_selected_{i}.py" for i in range(4)]


@pytest.fixture
def suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("RUN_EXPORT", "true")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k no_such_case")
    for key in ("BLOCKWART_TEST_PG_URL", "BLOCKWART_TEST_BAO_BINARY", "GITHUB_OUTPUT"):
        monkeypatch.delenv(key, raising=False)
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = --setup-plan\n")
    scripts = tmp_path / "scripts/ci"
    scripts.mkdir(parents=True)
    (scripts / "parallel-tests.txt").write_text("\n".join(SELECTED))
    (tmp_path / "tests/new").mkdir(parents=True)
    for path in [*SELECTED, EXPORTER]:
        (tmp_path / path).write_text("def test_case(): pass\n")
    (tmp_path / "tests/new/feature_test.py").write_text(
        "import pytest\nclass TestFeature:\n"
        "    @pytest.mark.parametrize('value', ['a::b'])\n"
        "    def test_feature(self, value): pass\n"
    )
    # Supply the mandatory identities, including parameters, without any services.
    functions = defaultdict(list)
    for module, name in sorted(REQUIRED):
        function, _, parameter = name.partition("[")
        functions[module, function].append(parameter.removesuffix("]"))
    for (module, function), params in functions.items():
        with (tmp_path / (module.replace(".", "/") + ".py")).open("a") as stream:
            if params == [""]:
                print(f"def {function}(): pass", file=stream)
            else:
                print(f"import pytest\n@pytest.mark.parametrize('arg', {params!r})", file=stream)
                print(f"def {function}(arg): pass", file=stream)

    (tmp_path / "tests/conftest.py").write_text("""
import os
from pathlib import Path
import pytest

def pytest_runtest_call(item):
    lane = Path(item.config.option.basetemp).name
    assert Path(item.config.getini("cache_dir")).name == "cache-" + lane
    with open("observed", "a") as log:
        print(lane, item.nodeid, file=log)
    assert os.getenv("FAULT") != lane

def pytest_collection_modifyitems(config, items):
    if config.option.collectonly or not any("test_safe_native_audit.py" in i.nodeid for i in items):
        return
    match os.getenv("FAULT"):
        case "missing":
            items.pop()
        case "skipped":
            items[0].add_marker(pytest.mark.skip)
        case "duplicate":
            items.append(items[0])
        case "extra":
            items.append(pytest.Function.from_parent(
                items[0].parent, name="test_extra", callobj=lambda: None))
""")
    return tmp_path


def invoke(root: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CI / "regression.py"), *args],
        cwd=root,
        env={**os.environ, **env},
        text=True,
        capture_output=True,
        timeout=60,
    )


def plan(root: Path) -> str:
    output = root / "output"
    output.write_text("prior=value\n")
    result = invoke(root, "plan", GITHUB_OUTPUT=str(output))
    assert result.returncode == 0, result.stdout + result.stderr
    match = re.fullmatch(r"prior=value\ninventory=([a-f0-9]{64})\n", output.read_text())
    assert match and match[1] in result.stdout
    return match[1]


def run(root: Path, digest: str, group: int = 0, **env: str) -> subprocess.CompletedProcess[str]:
    return invoke(
        root,
        "run",
        str(group),
        EXPECTED_INVENTORY=digest,
        BLOCKWART_TEST_PG_URL="postgresql:///unused",
        **env,
    )


@pytest.mark.parametrize("export", ["true", "false"])
def test_disjoint_complete_proof(suite: Path, monkeypatch: pytest.MonkeyPatch, export: str) -> None:
    monkeypatch.setenv("RUN_EXPORT", export)
    digest = plan(suite)
    observed = suite / "observed"
    seen = []
    for group in range(4):
        result = run(suite, digest, group)
        assert result.returncode == 0, result.stdout + result.stderr
        rows = [line.split(" ", 1) for line in observed.read_text().splitlines()]
        observed.unlink()
        assert {lane for lane, _ in rows} == {"selected", "rest"}
        for lane, nodeid in rows:
            path = nodeid.split("::")[0]
            assert (lane == "selected") == (path in SELECTED)
            if path in {"tests/test_safe_native_audit.py", "tests/test_safe_maintenance.py"}:
                assert group == 0
            seen.append(nodeid)
    expected = [f"{module.replace('.', '/')}.py::{name}" for module, name in REQUIRED]
    expected.extend(f"{path}::test_case" for path in SELECTED)
    expected.append("tests/new/feature_test.py::TestFeature::test_feature[a::b]")
    if export == "true":
        expected.append(f"{EXPORTER}::test_case")
    assert sorted(seen) == sorted(expected)


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        ("missing", "Missing execution"),
        ("skipped", "Full proof skipped"),
        ("duplicate", "Duplicate execution"),
        ("extra", "Unexpected execution"),
        ("selected", "selected=1 rest=0"),
        ("rest", "selected=0 rest=1"),
    ],
)
def test_bad_partition_fails(suite: Path, fault: str, error: str) -> None:
    result = run(suite, plan(suite), FAULT=fault)
    assert result.returncode and error in result.stdout + result.stderr


@pytest.mark.parametrize("command", ["plan", "run", "evidence"])
def test_collection_skip_cannot_shrink_proof(suite: Path, command: str) -> None:
    digest = plan(suite)
    module = "tests/new/test_optional.py"
    (suite / module).write_text("import pytest\npytest.importorskip('absent_ci_test_dependency')\n")
    output = suite / "output"
    if command == "plan":
        result = invoke(suite, "plan", GITHUB_OUTPUT=str(output))
        assert output.read_text().count("inventory=") == 1
        assert "inventory=" not in result.stdout
    elif command == "run":
        result = run(suite, digest)
        assert not (suite / "observed").exists()
        assert "Partition proof" not in result.stdout
    else:
        result = subprocess.run(
            [sys.executable, str(CI / "check_evidence.py")],
            cwd=suite, text=True, capture_output=True, timeout=60,
        )
    assert result.returncode and f"Skipped collection: {module}" in result.stderr


def test_inventory_binds_other_groups_and_export_policy(suite: Path) -> None:
    digest = plan(suite)
    assert "EXPECTED_INVENTORY" in run(suite, digest, RUN_EXPORT="false").stderr
    (suite / SELECTED[-1]).write_text("def test_renamed(): pass\n")
    result = run(suite, digest)
    assert result.returncode and "EXPECTED_INVENTORY" in result.stderr
    assert not (suite / "observed").exists()


@pytest.mark.parametrize(
    ("module", "error"),
    [
        (EXPORTER, "Gitea exporter"),
        ("tests/test_safe_native_audit.py", "Missing collection"),
    ],
)
def test_missing_mandatory_module_fails(suite: Path, module: str, error: str) -> None:
    (suite / module).unlink()
    result = invoke(suite, "plan")
    assert result.returncode and error in result.stderr


def test_invalid_inputs_fail_closed(suite: Path) -> None:
    assert "RUN_EXPORT" in invoke(suite, "plan", RUN_EXPORT="False").stderr
    assert run(suite, plan(suite), 4).returncode
    assert "EXPECTED_INVENTORY" in run(suite, "").stderr
    assert not (suite / "observed").exists()
