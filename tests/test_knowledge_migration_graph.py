"""Supersession planning must preserve per-record and projected diagnostics."""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import select

from blockwart.domain import supersession
from blockwart.domain.references import TypedReference
from blockwart.models import AuditEvent, CatalogObject
from blockwart.services import decision_migration, runbook_migration


@pytest.fixture(params=["decision", "runbook"])
def migration(request, alembic_session_factory):
    kind = request.param
    if kind == "decision":
        service = decision_migration
        fields = {"decision_status": "proposed"}
    else:
        service = runbook_migration
        fields = {"runbook_status": "draft", "approval_required": False}
    with alembic_session_factory() as session:
        yield (
            session, kind, fields,
            getattr(service, f"build_{kind}_migration_plan"),
            getattr(service, f"apply_{kind}_migration_plan"),
            getattr(service, f"{kind}_data_sha256"),
        )


def _row(kind, name, data):
    return CatalogObject(
        id=name, label=name, kind=kind, status="active", data_json=json.dumps(data),
    )


@pytest.mark.parametrize("size", [8, 32])
def test_canonical_chain_parsed_once_per_pass(migration, size, monkeypatch):
    session, kind, fields, build, _, _ = migration
    rows = []
    for index in range(size):
        data = {"schema_version": 1, **fields, "notes": f"Entry {index}"}
        if index:
            data["supersedes"] = [f"{kind}:entry-{index - 1}"]
        rows.append(_row(kind, f"entry-{index}", data))
    session.add_all(rows)
    session.flush()
    documents = {row.data_json for row in rows}
    loads = json.loads
    parse = TypedReference.parse
    decoded = references = 0

    def count_loads(value, *args, **kwargs):
        nonlocal decoded
        if value in documents:
            decoded += 1
        return loads(value, *args, **kwargs)

    def count_parse(value):
        nonlocal references
        references += 1
        return parse(value)

    monkeypatch.setattr(json, "loads", count_loads)
    monkeypatch.setattr(TypedReference, "parse", staticmethod(count_parse))
    with patch.object(supersession, "_cyclic_nodes", wraps=supersession._cyclic_nodes) as cycles:
        plan = build(session)
    assert cycles.call_count == 1
    assert not plan.diagnostics and not plan.changes
    assert getattr(plan, f"canonical_{kind}s") == size
    # Includes schema, reference resolution and supersession edge construction.
    assert decoded == size and references <= 4 * size, (decoded, references)


@pytest.mark.parametrize("case", ["missing", "self", "individual-cycle", "cycle", "chain"])
def test_mapping_graph_diagnostics_and_apply(migration, case):
    session, kind, fields, build, apply, fingerprint = migration
    original = {"schema_version": 1, "notes": "Legacy"}
    session.add_all([_row(kind, name, original) for name in ("b", "a", "c")])
    session.flush()
    patches = {
        "a": {**fields, "superseded_by": f"{kind}:b"},
        "b": {**fields, "supersedes": [f"{kind}:a"]},
        "c": {**fields, "supersedes": [f"{kind}:b"]},
    }
    expected = []
    if case == "cycle":
        patches["b"] = {**fields, "superseded_by": f"{kind}:a"}
        expected = [("a", "invalid_supersession_graph"), ("b", "invalid_supersession_graph")]
    if case == "individual-cycle":
        patches["b"]["superseded_by"] = f"{kind}:a"
        expected = [("b", "invalid_mapping")]
    if case in {"missing", "self"}:
        target = "missing" if case == "missing" else "b"
        patches["b"]["superseded_by"] = f"{kind}:{target}"
        expected = [("b", "invalid_mapping")]
    mapping = {
        key: {"data_patch": patch, "expected_data_sha256": fingerprint(original)}
        for key, patch in patches.items()
    }

    def state():
        return session.execute(
            select(CatalogObject.id, CatalogObject.data_json, CatalogObject.revision)
            .order_by(CatalogObject.id)
        ).all(), session.scalars(select(AuditEvent.id)).all()

    initial = state()
    with patch.object(supersession, "_cyclic_nodes", wraps=supersession._cyclic_nodes) as cycles:
        plan = build(session, mapping)
    assert cycles.call_count == 2  # Stored graph, then the combined patch.
    assert [(item.object_id, item.code) for item in plan.diagnostics] == expected
    assert plan == build(session, dict(reversed(mapping.items())))
    assert state() == initial
    if expected:
        with pytest.raises(RuntimeError, match="plan has blockers"):
            apply(session, plan)
        assert state() == initial
    else:
        assert apply(session, plan) == 3
        rows, audits = state()
        assert len(audits) == 3
        for key, data, revision in rows:
            assert revision == 2
            assert json.loads(data) == original | patches[key]
        checked = build(session)
        assert not checked.diagnostics and not checked.changes


@pytest.mark.parametrize("peer_owns_edge", [False, True])
def test_mapping_replaces_only_the_candidates_own_edges(migration, peer_owns_edge):
    session, kind, fields, build, _, fingerprint = migration
    original = {"schema_version": 1, "superseded_by": f"{kind}:b"}
    peer = {"schema_version": 1, **fields}
    if peer_owns_edge:
        peer["supersedes"] = [f"{kind}:a"]
    session.add_all([
        _row(kind, "a", original),
        _row(kind, "b", peer),
        _row(kind, "c", {"schema_version": 1, **fields}),
    ])
    mapping = {
        "a": {
            "data_patch": {**fields, "superseded_by": f"{kind}:c", "supersedes": [f"{kind}:b"]},
            "expected_data_sha256": fingerprint(original),
        }
    }
    session.flush()
    plan = build(session, mapping)
    if peer_owns_edge:
        assert [(d.object_id, d.code) for d in plan.diagnostics] == [("a", "invalid_mapping")]
    else:
        assert not plan.diagnostics and len(plan.changes) == 1
