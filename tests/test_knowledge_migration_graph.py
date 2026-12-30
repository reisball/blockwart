"""Supersession planning must preserve per-record and projected diagnostics."""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import select

from blockwart.domain import supersession
from blockwart.domain.references import TypedReference
from blockwart.models import AuditEvent, CatalogObject
from blockwart.services.runbook_migration import (
    apply_runbook_migration_plan,
    build_runbook_migration_plan,
    runbook_data_sha256,
)

RUNBOOK_FIELDS = {"runbook_status": "draft", "approval_required": False}


@pytest.fixture
def session(alembic_session_factory):
    with alembic_session_factory() as db_session:
        yield db_session


def _row(name, data):
    return CatalogObject(
        id=name, label=name, kind="runbook", status="active", data_json=json.dumps(data),
    )


@pytest.mark.parametrize("size", [8, 32])
def test_canonical_chain_parsed_once_per_pass(session, size, monkeypatch):
    rows = []
    for index in range(size):
        data = {"schema_version": 1, **RUNBOOK_FIELDS, "notes": f"Entry {index}"}
        if index:
            data["supersedes"] = [f"runbook:entry-{index - 1}"]
        rows.append(_row(f"entry-{index}", data))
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
        plan = build_runbook_migration_plan(session)
    assert cycles.call_count == 1
    assert not plan.diagnostics and not plan.changes
    assert plan.canonical_runbooks == size
    # Includes schema, reference resolution and supersession edge construction.
    assert decoded == size and references <= 4 * size, (decoded, references)


@pytest.mark.parametrize("case", ["missing", "self", "individual-cycle", "cycle", "chain"])
def test_mapping_graph_diagnostics_and_apply(session, case):
    original = {"schema_version": 1, "notes": "Legacy"}
    session.add_all([_row(name, original) for name in ("b", "a", "c")])
    session.flush()
    patches = {
        "a": {**RUNBOOK_FIELDS, "superseded_by": "runbook:b"},
        "b": {**RUNBOOK_FIELDS, "supersedes": ["runbook:a"]},
        "c": {**RUNBOOK_FIELDS, "supersedes": ["runbook:b"]},
    }
    expected = []
    if case == "cycle":
        patches["b"] = {**RUNBOOK_FIELDS, "superseded_by": "runbook:a"}
        expected = [("a", "invalid_supersession_graph"), ("b", "invalid_supersession_graph")]
    if case == "individual-cycle":
        patches["b"]["superseded_by"] = "runbook:a"
        expected = [("b", "invalid_mapping")]
    if case in {"missing", "self"}:
        target = "missing" if case == "missing" else "b"
        patches["b"]["superseded_by"] = f"runbook:{target}"
        expected = [("b", "invalid_mapping")]
    mapping = {
        key: {"data_patch": patch, "expected_data_sha256": runbook_data_sha256(original)}
        for key, patch in patches.items()
    }

    def state():
        return session.execute(
            select(CatalogObject.id, CatalogObject.data_json, CatalogObject.revision)
            .order_by(CatalogObject.id)
        ).all(), session.scalars(select(AuditEvent.id)).all()

    initial = state()
    with patch.object(supersession, "_cyclic_nodes", wraps=supersession._cyclic_nodes) as cycles:
        plan = build_runbook_migration_plan(session, mapping)
    assert cycles.call_count == 2  # Stored graph, then the combined patch.
    assert [(item.object_id, item.code) for item in plan.diagnostics] == expected
    assert plan == build_runbook_migration_plan(session, dict(reversed(mapping.items())))
    assert state() == initial
    if expected:
        with pytest.raises(RuntimeError, match="plan has blockers"):
            apply_runbook_migration_plan(session, plan)
        assert state() == initial
    else:
        assert apply_runbook_migration_plan(session, plan) == 3
        rows, audits = state()
        assert len(audits) == 3
        for key, data, revision in rows:
            assert revision == 2
            assert json.loads(data) == original | patches[key]
        checked = build_runbook_migration_plan(session)
        assert not checked.diagnostics and not checked.changes


@pytest.mark.parametrize("peer_owns_edge", [False, True])
def test_mapping_replaces_only_the_candidates_own_edges(session, peer_owns_edge):
    original = {"schema_version": 1, "superseded_by": "runbook:b"}
    peer = {"schema_version": 1, **RUNBOOK_FIELDS}
    if peer_owns_edge:
        peer["supersedes"] = ["runbook:a"]
    session.add_all([
        _row("a", original),
        _row("b", peer),
        _row("c", {"schema_version": 1, **RUNBOOK_FIELDS}),
    ])
    mapping = {
        "a": {
            "data_patch": {
                **RUNBOOK_FIELDS, "superseded_by": "runbook:c", "supersedes": ["runbook:b"],
            },
            "expected_data_sha256": runbook_data_sha256(original),
        }
    }
    session.flush()
    plan = build_runbook_migration_plan(session, mapping)
    if peer_owns_edge:
        assert [(d.object_id, d.code) for d in plan.diagnostics] == [("a", "invalid_mapping")]
    else:
        assert not plan.diagnostics and len(plan.changes) == 1
