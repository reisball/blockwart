"""Durable bootstrap state and fail-closed recovery with synthetic fixtures."""
import json
import os
from types import SimpleNamespace

import pytest

from blockwart.cli import safe_backend as backend


def test_control_files_are_private_durable_and_atomically_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "ROOT", tmp_path)
    backend.save("broker.json", {"role_id": "synthetic-role"})
    assert json.loads((tmp_path / "broker.json").read_text()) == {"role_id": "synthetic-role"}
    assert os.stat(tmp_path / "broker.json").st_mode & 0o777 == 0o600
    backend.save("broker.json", {"role_id": "replaced"})
    assert backend.load("broker.json") == {"role_id": "replaced"}
    assert not (tmp_path / "broker.json.tmp").exists()


@pytest.mark.parametrize("stage", ["mounting", None])
def test_existing_initialized_state_is_never_reinitialized(tmp_path, monkeypatch, stage):
    monkeypatch.setattr(backend, "ROOT", tmp_path)
    monkeypatch.setattr(backend, "wait_ready",
                        lambda _: {"initialized": True, "sealed": False})
    calls = []
    monkeypatch.setattr(backend, "call", lambda *args, **kwargs: calls.append(args))
    if stage is not None:
        backend.save("root.json", "synthetic-bootstrap-root")
        backend.save("stage.json", stage)
    with pytest.raises(RuntimeError):
        backend.bootstrap(SimpleNamespace())
    assert not calls  # no init, retry of failed first write, fallback, or new mount


def test_runtime_policy_excludes_destructive_backend_operations():
    assert "destroy" not in backend.POLICY
    assert '"delete"' not in backend.POLICY
    assert "sys/" not in backend.POLICY
    assert "auth/approle/" not in backend.POLICY
    assert "blockwart/data/*" in backend.POLICY


def test_pending_auth_is_published_without_exposing_bootstrap_root(tmp_path, monkeypatch):
    from urllib.error import HTTPError

    monkeypatch.setattr(backend, "ROOT", tmp_path)
    (tmp_path / "runtime").mkdir(mode=0o700)
    backend.save("root.json", "synthetic-root")
    backend.save("pending.json", {"role_id": "synthetic-role", "secret_id": "synthetic-id"})
    monkeypatch.setattr(backend, "wait_ready",
                        lambda _: {"initialized": True, "sealed": False})
    called = []

    def request(method, path, body=None, token=None, **kwargs):
        called.append((path, token))
        assert not (tmp_path / "runtime/broker.json").exists()
        if path == "auth/approle/login":
            return {"auth": {"client_token": "synthetic-runtime-token"}}
        if path == "blockwart/data/bootstrap":
            return {"data": {"data": backend.SENTINEL}}
        if token == "synthetic-root":
            raise HTTPError("http://localhost.invalid", 403, "already revoked", {}, None)
        return {}

    monkeypatch.setattr(backend, "call", request)
    assert backend.bootstrap(SimpleNamespace()) is False
    assert not (tmp_path / "root.json").exists()
    assert list((tmp_path / "runtime").iterdir()) == [tmp_path / "runtime/broker.json"]
    assert backend.load("runtime/broker.json")["role_id"] == "synthetic-role"
    assert ("auth/token/revoke-self", "synthetic-root") in called


@pytest.mark.parametrize("boundary", ["published", "root-removed"])
def test_restart_completes_interrupted_publication(tmp_path, monkeypatch, boundary):
    def prepare(root):
        monkeypatch.setattr(backend, "ROOT", root)
        (root / "runtime").mkdir(parents=True)
        backend.save("stage.json", "sentinel")
        backend.save("audit.json", {"version": 1})
        backend.save("root.json", "synthetic-root")
        backend.save("recovery.json", {"recovery_keys": ["synthetic-share"]})
        backend.save("pending.json", {"role_id": "original", "secret_id": "synthetic"})

    def snapshot():
        return {p.relative_to(backend.ROOT): p.read_bytes()
                for p in backend.ROOT.rglob("*") if p.is_file()}

    revoked = []

    def request(method, path, body=None, token=None):
        if path == "auth/approle/login":
            return {"auth": {"client_token": "runtime"}}
        if path == "blockwart/data/bootstrap":
            return {"data": {"data": backend.SENTINEL}}
        assert path == "auth/token/revoke-self"
        revoked.append(token)
        return {}

    monkeypatch.setattr(backend, "wait_ready", lambda _: {"initialized": True, "sealed": False})
    monkeypatch.setattr(backend, "call", request)
    prepare(tmp_path / "baseline")
    assert backend.bootstrap(None) is False
    expected = snapshot()
    prepare(tmp_path / "interrupted")
    sync = backend.sync_directory
    save = backend.save

    def interrupt_sync(path):
        if path == backend.ROOT / "runtime":
            raise RuntimeError("interrupted")
        sync(path)

    def interrupt_save(name, value):
        if name == "stage.json" and value == "ready":
            raise RuntimeError("interrupted")
        save(name, value)

    with monkeypatch.context() as patch:
        if boundary == "published":
            patch.setattr(backend, "sync_directory", interrupt_sync)
        else:
            patch.setattr(backend, "save", interrupt_save)
        with pytest.raises(RuntimeError, match="interrupted"):
            backend.bootstrap(None)
    assert (backend.ROOT / "runtime/broker.json").exists()
    assert (backend.ROOT / "root.json").exists() == (boundary == "published")
    assert backend.load("stage.json") == "sentinel"
    revoked.clear()
    assert backend.bootstrap(None) is False
    assert snapshot() == expected
    assert backend.load("stage.json") == "ready"
    monkeypatch.setattr(backend, "save", lambda *_: pytest.fail("rewrote initialized state"))
    assert backend.bootstrap(None) is False
    assert snapshot() == expected
    assert revoked == ["runtime", "runtime"]


def test_initialization_preserves_operator_recovery_before_root_revocation(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "ROOT", tmp_path)
    (tmp_path / "runtime").mkdir(mode=0o700)
    ready = iter([{"initialized": False, "sealed": False}])
    monkeypatch.setattr(backend, "wait_ready", lambda _: next(ready))
    monkeypatch.setattr(backend, "call", lambda *a, **kw: {
        "root_token": "synthetic-root", "recovery_keys_base64": ["synthetic-recovery"],
        "recovery_keys": ["synthetic-recovery-hex"],
    })
    with pytest.raises(StopIteration):
        backend.bootstrap(SimpleNamespace())
    recovery = tmp_path / "recovery.json"
    assert recovery.exists()
    assert backend.load("recovery.json")["recovery_keys_base64"] == ["synthetic-recovery"]
    assert recovery.stat().st_mode & 0o777 == 0o600
    assert list((tmp_path / "runtime").iterdir()) == []


@pytest.mark.parametrize("interrupted_after", ["recovery.json", "root.json", "stage.json"])
def test_initialization_envelope_resumes_split_file_crashes(
    tmp_path, monkeypatch, interrupted_after,
):
    monkeypatch.setattr(backend, "ROOT", tmp_path)
    backend.save("init.json", {"root_token": "synthetic-root",
                              "recovery_keys_base64": ["synthetic-share"]})
    original_save = backend.save

    def interrupt(name, value):
        original_save(name, value)
        if name == interrupted_after:
            raise RuntimeError("synthetic-interruption")

    monkeypatch.setattr(backend, "save", interrupt)
    with pytest.raises(RuntimeError, match="synthetic-interruption"):
        backend.preserve_initialization()
    assert (tmp_path / "init.json").exists()
    monkeypatch.setattr(backend, "save", original_save)
    backend.preserve_initialization()
    assert backend.load("stage.json") == "initialized"
    assert backend.load("root.json") == "synthetic-root"
    assert backend.load("recovery.json")["recovery_keys_base64"] == ["synthetic-share"]
    assert not (tmp_path / "init.json").exists()


@pytest.mark.parametrize("failure,expected", [
    ("sealed", "safe_backend_sealed"),
    ("unreachable", "safe_backend_start_timeout"),
    ("unknown", None),
])
def test_startup_diagnostics_are_fixed_codes(tmp_path, monkeypatch, capsys, failure, expected):
    def status(*args):
        if failure == "unknown":
            raise RuntimeError("safe_backend_arbitrary_private_text")
        if failure == "unreachable":
            raise OSError("private_text")
        return {"initialized": True, "sealed": True}

    process = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda **kw: 0)
    monkeypatch.setattr(backend.sys, "argv", ["supervisor"])
    monkeypatch.setattr(backend, "ROOT", tmp_path)
    monkeypatch.setattr(backend, "AUDIT_FILE", tmp_path / "audit.json")
    monkeypatch.setattr(backend.os, "umask", lambda mask: None)
    monkeypatch.setattr(backend.signal, "signal", lambda *args: None)
    monkeypatch.setattr(backend.subprocess, "Popen", lambda *args, **kw: process)
    monkeypatch.setattr(backend.time, "sleep", lambda delay: None)
    monkeypatch.setattr(backend, "call", status)
    with pytest.raises(SystemExit) as exc:
        backend.main()
    assert exc.value.code == 1
    output = capsys.readouterr()
    assert output.err == ""
    codes = [expected] if expected else []
    assert output.out.splitlines() == codes + ["safe_backend_unavailable"]
