"""Deterministic OpenBao smoke boundary tests; no Docker or live endpoint."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import HTTPException


class Clock:
    elapsed = 0.0

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds
        assert self.elapsed < 25, "unbounded poll"


@pytest.fixture
def smoke(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts/ci"))
    import credential_safe_smoke as backend
    import credential_safe_supervisor_smoke as supervisor

    clock = Clock()
    monkeypatch.setattr(backend, "time", clock)
    monkeypatch.setattr(supervisor, "time", clock)
    return backend, supervisor, clock


@pytest.mark.parametrize("delayed", [True, False], ids=["delayed", "never"])
def test_audit_reload_requires_observed_fault_and_recovery(smoke, monkeypatch, delayed):
    backend, _, clock = smoke
    signals = []

    def docker(*args):
        if "SIGHUP" in args[-1]:
            signals.append(clock.elapsed)

    def request(method, path):
        assert (method, path) == ("GET", "fixture")
        if len(signals) == 1 and delayed and clock.elapsed > 0.3:
            raise HTTPException(503)
        return {"data": {"data": {"deleted": False}}}

    monkeypatch.setattr(backend, "docker", docker)
    ready = Mock()
    client = Mock(request=request)
    if delayed:
        backend.check_audit_reload("owned", client, "fixture", ready)
        assert len(signals) == 2 and signals[1] > 0.3
        ready.assert_called_once_with()
    else:
        with pytest.raises(AssertionError, match="timeout.*503"):
            backend.check_audit_reload("owned", client, "fixture", ready)
        assert len(signals) == 1 and 0.3 < clock.elapsed < 25
        ready.assert_not_called()


@pytest.mark.parametrize("delayed", [True, False], ids=["delayed", "never"])
def test_rotation_requires_fresh_write_on_replacement(smoke, delayed):
    _, supervisor, clock = smoke
    size = 123  # a nonempty replacement is not evidence that this operation wrote it
    operations = []

    def docker(*args):
        nonlocal size
        if args[-1] == supervisor.READY:
            operations.append(clock.elapsed)
            if delayed and clock.elapsed > 0.3:
                size += 17
        elif "st_size" in args[-1]:
            return f"2 {size}"
        else:
            return "2"

    if delayed:
        supervisor.wait_for_rotation(docker, "owned", "1")
        assert size > 123 and len(operations) >= 2
    else:
        with pytest.raises(AssertionError, match="timeout.*growth"):
            supervisor.wait_for_rotation(docker, "owned", "1")
        assert operations and 0.3 < clock.elapsed < 25


@pytest.mark.parametrize("created,cleanup_failure", [(False, False), (True, False), (True, True)])
def test_partial_launch_preserves_error_and_cleans_owned_resources(
    smoke, monkeypatch, created, cleanup_failure
):
    backend, supervisor, _ = smoke
    monkeypatch.setattr(sys, "argv", ["smoke"])
    monkeypatch.setattr(supervisor, "prove", lambda *args: None)
    owned = "a" * 64
    calls = []
    launch_error = subprocess.CalledProcessError(125, ["launch"])

    def docker(*args):
        calls.append(args)
        match args[0]:
            case "create" if created:
                return owned
            case "start" | "run" | "create":
                raise launch_error
            case "image" | "rm" if cleanup_failure:
                raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(backend, "docker", docker)
    with pytest.raises(subprocess.CalledProcessError) as failure:
        backend.main()
    assert failure.value is launch_error
    removals = [call for call in calls if call[0] in {"rm", "image"}]
    expected = [("rm", "-f", owned)] if created else []
    assert removals == [*expected, ("image", "rm", calls[0][-2])]
    if cleanup_failure:
        assert len(launch_error.__notes__) == 2
