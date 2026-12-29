"""Exercise package and container smoke gates without running a service or Docker."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

CI = Path(__file__).resolve().parents[1] / "scripts/ci"


def executable(path, script):
    path.write_text("#!/bin/bash\nset -eu\n" + script)
    path.chmod(0o700)


@pytest.mark.parametrize(
    "ambient",
    [
        {},
        {
            "BLOCKWART_API_TOKEN_FILE": "/unused",
            "BLOCKWART_API_TOKEN": "unrelated",
            "BLOCKWART_API_BASE_URL": "https://unrelated.invalid",
            "PYTHONPATH": "/unused",
            "BLOCKWART_TEST_PG_URL": "postgresql:///unused",
            "HTTPS_PROXY": "https://proxy.invalid",
        },
    ],
)
def test_installed_mcp_uses_fixture_environment(tmp_path, monkeypatch, ambient):
    monkeypatch.syspath_prepend(str(CI))
    import installed_package_smoke as smoke

    monkeypatch.setattr(smoke.sysconfig, "get_path", lambda name: str(tmp_path))
    endpoints = []

    def diagnostic(argv, *, text, env=None):
        if "--doctor" in argv:
            endpoints.append((argv[0], env))
        return json.dumps(
            {
                "status": "incompatible",
                "classification": "stale_runtime_catalog",
                "api_status": "compatible",
            }
        )

    monkeypatch.setattr(smoke.subprocess, "check_output", diagnostic)
    entrypoint = tmp_path / "blockwart-mcp"
    with patch.dict(os.environ, ambient, clear=True):
        client = smoke.mcp_parameters("fixture")
        endpoints.append((client.command, client.env))
        smoke.prove_contract_drift_fail_fast(entrypoint, "fixture")
        assert dict(os.environ) == ambient
    expected = {"BLOCKWART_API_BASE_URL": smoke.BASE_URL, "BLOCKWART_API_TOKEN": "fixture"}
    assert endpoints == [(str(entrypoint), expected)] * 2
    assert smoke.mcp_parameters("graph", "http://127.0.0.1:8123").env == {
        "BLOCKWART_API_BASE_URL": "http://127.0.0.1:8123",
        "BLOCKWART_API_TOKEN": "graph",
    }


REFUSAL = "startup_error=owner_coverage_incomplete"


@pytest.mark.parametrize(
    "command,code,message",
    [
        ("seed", 2, "seed_error=missing_file"),
        ("seed", 1, "seed_error=owner_principal_required"),
        ("owners", 1, "unexpected failure"),
        (
            "owners",
            2,
            'ownerless_object {"object_id":"package-smoke-legacy-offline"}\n'
            "database_owners_attention revision=1",
        ),
        ("owners", 1, 'ownerless_object {"object_id":"package-smoke-legacy-offline"}'),
        (
            "owners",
            1,
            'ownerless_object {"object_id":"other"}\ndatabase_owners_attention revision=1',
        ),
        ("start", 124, REFUSAL),
        ("start", 1, "startup_error=owner_catalog_empty"),
        ("start", 1, REFUSAL),
    ],
)
def test_installed_refusal_gates(tmp_path, command, code, message):
    scripts = tmp_path / "venv/bin"
    scripts.mkdir(parents=True)
    executable(scripts / "blockwart-auth", "cat >/dev/null")
    executable(scripts / "python", "cat >/dev/null; touch legacy")
    executable(
        scripts / "blockwart-seed",
        r"""
if [[ "$*" != *--owner-login* ]]; then
  if [[ "$COMMAND" == seed ]]; then echo "$MESSAGE" >&2; exit "$CODE"; fi
  echo 'seed_error=owner_principal_required' >&2; exit 2
fi
""",
    )
    executable(
        scripts / "blockwart-db",
        r"""
if [[ $1 == owners && -e legacy ]]; then
  if [[ "$COMMAND" == owners ]]; then echo "$MESSAGE"; exit "$CODE"; fi
  echo 'ownerless_object {"object_id":"package-smoke-legacy-offline"}'
  echo 'database_owners_attention revision=1 mode=dry-run ownerless=1 adoptable=1'
  exit 1
elif [[ $1 == adopt-owners ]]; then
  touch reached-adoption; exit 47
fi
""",
    )
    executable(
        scripts / "blockwart-start",
        f"""
if [[ "$COMMAND" == start ]]; then echo "$MESSAGE" >&2; exit "$CODE"; fi
echo '{REFUSAL}' >&2; exit 1
""",
    )
    result = subprocess.run(
        ["bash", CI / "check-installed.sh", tmp_path],
        cwd=tmp_path,
        env={
            **os.environ,
            "COMMAND": command,
            "CODE": str(code),
            "MESSAGE": message,
            "BLOCKWART_SMOKE_DATABASE_URL": "postgresql:///unused",
        },
        text=True,
        capture_output=True,
        timeout=10,
    )
    accepted = command == "start" and code == 1 and message == REFUSAL
    assert (tmp_path / "reached-adoption").exists() == accepted, result
    assert result.returncode == (47 if accepted else 1), result


# Files model named Docker resources: already removed, still present, or never created.
DOCKER = r"""
echo "$*" >> calls
case "$1 $2" in
  'network create') touch "$4";;
  'network rm')
    [[ "$FAIL" != network ]] || exit 31
    rm "$3";;
  'network ls') find . -maxdepth 1 -name 'blockwart-ci-*' -printf '%f\n';;
  'container ls')
    [[ "$FAIL" != unknown ]] || exit 32
    find . -maxdepth 1 -name 'blockwart-ci-*' -printf '%f\n';;
  'rm -fv')
    for resource in "${@:3}"; do
      if [[ "$FAIL" == container && $resource == *-migrated ]]; then exit 31; fi
      rm "$resource" || exit 1
    done;;
  'inspect '*)
    case "$*" in
      *ExitCode*) echo 'exited 1';;
      *RestartCount*) echo 'running healthy 0';;
      *Health*) echo 'healthy';;
      *) echo 'exited';;
    esac;;
  'logs '*)
    if [[ -e upgraded ]]; then echo startup_error=owner_catalog_empty
    else echo startup_error=schema_revision_mismatch; fi;;
  'exec '*)
    case "$*" in
      *urlopen*) echo '{"ok":true,"build_revision":"test","revision":"20261223_0034",
                        "checks":{"graph":"ok"}}';;
      *runbooks*) echo 'database_runbooks_error missing_runbook_status'; exit 1;;
      *pg_amcheck*) exit "$VERIFY";;
      *'python -') cat >/dev/null;;
    esac;;
  'run '*)
    args=("$@")
    for i in "${!args[@]}"; do
      if [[ "${args[i]}" == --name ]]; then
        name="${args[i+1]}"; touch "$name"
        if [[ $name == *-legacy ]]; then echo "$MESSAGE" >&2; exit "$CODE"; fi
      fi
    done
    case "$*" in
      *migrate-graph*--apply*) echo '{"status":"migrated","catalog_objects":2}';;
      *migrate-graph*) echo '{"status":"ready","catalog_objects":2}';;
      *--apply*adopt-owners*)
        if [[ -e adopted ]]; then echo ' adopted=0 remaining=0 '
        else touch adopted; echo ' adopted=2 remaining=0 '; fi;;
      *adopt-owners*)
        echo ' {"object_id":"ci-legacy"} {"object_id":"ci-legacy-runbook"}'
        echo ' ownerless=2 adopted=0 remaining=2 '
        printf ' plan_digest=sha256:%064d \n' 0;;
      *upgrade*) touch upgraded;;
      *' -i '*) cat >/dev/null;;
    esac;;
esac
"""


def container(tmp_path, fail="", verify=0, code=1, message=REFUSAL):
    executable(tmp_path / "docker", DOCKER)
    return subprocess.run(
        ["bash", CI / "container-smoke.sh", "image", "test"],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "FAIL": fail,
            "VERIFY": str(verify),
            "CODE": str(code),
            "MESSAGE": message,
        },
        text=True,
        capture_output=True,
        timeout=15,
    )


@pytest.mark.parametrize("code,message", [(124, REFUSAL), (1, "startup_error=other")])
def test_container_start_requires_expected_refusal(tmp_path, code, message):
    result = container(tmp_path, code=code, message=message)
    assert result.returncode == 1, result
    assert "adopt-owners" not in (tmp_path / "calls").read_text()
    assert "container_smoke=passed" not in result.stdout


def test_container_cleanup_requires_confirmed_absence(tmp_path):
    result = container(tmp_path, fail="unknown")
    assert result.returncode == 1
    assert "cleanup" in result.stderr and "-empty" in result.stderr
    assert "container_smoke=passed" not in result.stdout
    assert not list(tmp_path.glob("blockwart-ci-*"))


@pytest.mark.parametrize(
    "fail,verify", [("", 0), ("container", 0), ("network", 0), ("container", 43)]
)
def test_container_cleanup_before_success(tmp_path, fail, verify):
    result = container(tmp_path, fail, verify)
    assert "container_migration=preserved" in result.stdout or verify, result
    assert result.returncode == (verify or int(bool(fail))), result
    assert ("container_smoke=passed" in result.stdout) == (not fail), result
    assert ("cleanup" in result.stderr) == bool(fail), result
    log = (tmp_path / "calls").read_text().split("pg_amcheck")[-1]
    assert "-db" in log and "network rm" in log
    resources = list(tmp_path.glob("blockwart-ci-*"))
    assert len(resources) == int(bool(fail))
    if fail == "container":
        assert resources[0].name.endswith("-migrated")
