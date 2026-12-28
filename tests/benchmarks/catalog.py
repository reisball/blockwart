"""Opt-in catalog baseline. See docs/catalog-scale.md; not collected in normal CI."""

import json
import math
import os
import platform
import tracemalloc
from datetime import datetime, timedelta
from importlib.metadata import version
from time import perf_counter_ns

import pytest
from fastapi import Request
from fastapi.responses import JSONResponse
from read_cost import measure_reads
from sqlalchemy import event, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from blockwart.api.routes.v1 import get_v1_audit_events
from blockwart.db.graph_history import GRAPH_AUDIT
from blockwart.domain.auth import CatalogRole, GrantScope, Permission, Role
from blockwart.domain.placement import PlacementParentConflict
from blockwart.domain.relationships import RelationshipIntegrityError
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.models import CatalogObject, ObjectGrant, Relationship
from blockwart.schemas.v1 import V1RelationshipCommandOut
from blockwart.services.catalog import create_relationship, list_audit_events_for_object
from blockwart.services.commands import (
    CommandConflict,
    WriteContext,
    create_object_relationship,
    revision_etag,
)
from blockwart.services.identity import create_service_account
from blockwart.services.queries import get_catalog_object, query_catalog_browse
from blockwart.services.read_access import read_access_for_principal
from blockwart.ui.routes import _empty_form, _index_template_context, templates

_WARMUP = 1
_SOURCE, _TARGET, _HIDDEN = "s0000-0", "s0000-1", "s0000-5"
_NEW = dict(from_ref=f"service:{_SOURCE}", relation_type="supports", to_ref=f"service:{_TARGET}")
_EPOCH = datetime(2025, 1, 1)


def _seed(engine, size):
    """Ten nodes, thirteen edges per component; one hot object with tied timestamps."""
    objects, edges = [], []
    for i in range(size // 10):
        host, system = f"h{i:04}", f"y{i:04}"
        devices = [f"d{i:04}-{j}" for j in range(2)]
        services = [f"s{i:04}-{j}" for j in range(6)]
        for kind, keys in (
            ("host", [host]),
            ("system", [system]),
            ("device", devices),
            ("service", services),
        ):
            for key in keys:
                objects.append(
                    dict(
                        id=key,
                        instance_id=f"{len(objects) + 1:032x}",
                        kind=kind,
                        label=key,
                        status="active",
                        lifecycle="active",
                        health="healthy",
                        revision=size + 1 if key == _SOURCE else 1,
                        data_json=json.dumps(minimal_object_data(kind)),
                        created_at=_EPOCH,
                        updated_at=_EPOCH,
                    )
                )
        edges.append((f"host:{host}", "hosts", f"system:{system}"))
        edges.append((f"device:{devices[0]}", "attached_to", f"device:{devices[1]}"))
        for key in services:
            edges.append((f"system:{system}", "hosts", f"service:{key}"))
            if key != services[0]:
                edges.append((f"service:{key}", "depends_on", f"service:{services[0]}"))

    instances = {row["id"]: row["instance_id"] for row in objects}
    history = []
    for i in range(1, size + 1):
        peers = []
        action = "update"
        details = dict(version=1, old_revision=i, new_revision=i + 1)
        if i % 5 == 0:
            action = "relationship_create" if i % 10 else "relationship_delete"
            peers.append(instances[_HIDDEN])
            details.update(
                from_ref=f"service:{_SOURCE}", relation_type="uses", to_ref=f"service:{_HIDDEN}"
            )
        history.append(
            dict(
                object_id=_SOURCE,
                object_instance_id=instances[_SOURCE],
                peer_instance_ids=peers,
                created_at=_EPOCH + timedelta(seconds=i // 4),
                action=action,
                actor="fixture",
                summary=action,
                details_json=json.dumps(dict(details, event=action)),
            )
        )

    with engine.begin() as conn:
        conn.execute(insert(CatalogObject), objects)
        conn.execute(
            insert(Relationship), [dict(from_ref=a, relation_type=r, to_ref=b) for a, r, b in edges]
        )
        conn.execute(insert(GRAPH_AUDIT), history)
        conn.execute(
            text("""
            INSERT INTO audit_events
                (object_id, object_instance_id, peer_instance_ids, action, actor,
                 summary, details_json, created_at)
            SELECT id, instance_id, '{}', 'create', 'fixture', 'create',
                   :payload, '2025-01-01'
            FROM catalog_objects WHERE id <> :source ORDER BY id
        """),
            {"source": _SOURCE, "payload": json.dumps({"event": "create", "version": 1})},
        )
        assert conn.scalar(text("SELECT count(*) FROM catalog_objects")) == size
        assert conn.scalar(text("SELECT count(*) FROM relationships")) == 13 * size // 10
        assert conn.scalar(text("SELECT count(*) FROM audit_events")) == 2 * size - 1
        for table in ("catalog_objects", "relationships", "audit_events"):
            conn.execute(text(f"ANALYZE {table}"))

    with Session(engine) as session, session.begin():
        broad = create_service_account(
            session,
            login="bench.broad",
            display_name="Broad",
            catalog_role=CatalogRole.CATALOG_OWNER,
        )
        restricted = create_service_account(
            session, login="bench.restricted", display_name="Scoped"
        )
        for key in (_SOURCE, _TARGET):
            session.add(
                ObjectGrant(
                    principal_id=restricted.id,
                    object_id=key,
                    role=Role.EDITOR,
                    scope=GrantScope.SELF,
                )
            )
    return {"broad": broad, "restricted": restricted}


def _add(session, access, size):
    return create_object_relationship(
        session,
        WriteContext(principal=access.principal, policy=access.policy, channel="api"),
        object_id=_SOURCE,
        expected_revision=size + 1,
        **_NEW,
    )


def _query(session, access, size, operation):
    match operation:
        case "browse":
            return query_catalog_browse(session, access)
        case "detail":
            return get_catalog_object(session, _SOURCE, access)
        case "history":
            access.policy.require(Permission.READ, _SOURCE)
            return list_audit_events_for_object(session, _SOURCE, policy=access.policy)
        case "page":
            return get_v1_audit_events(_SOURCE, session, access, limit=50)
        case "add":
            return _add(session, access, size)
    raise ValueError(operation)


def _render(operation, access, result):
    if operation == "browse":
        request = Request(
            dict(type="http", method="GET", headers=[], path="/", query_string=b"lang=en")
        )
        request.state.read_access = access
        context = _index_template_context(
            request,
            result,
            q="",
            kind="",
            view="catalog",
            form=_empty_form(),
            error=None,
            show_create_form=False,
            can_write_enabled=False,
        )
        return templates.TemplateResponse(request, "index.html", context=context).body
    if operation == "history":
        return JSONResponse(result).body
    if operation == "add":
        result = V1RelationshipCommandOut.model_validate(result, from_attributes=True)
    return result.model_dump_json().encode()


def _check(operation, result, body, size, restricted):
    if restricted:
        assert _HIDDEN.encode() not in body and b"y0000" not in body
    if operation == "browse":
        expected = (
            [_SOURCE, _TARGET]
            if restricted
            else [
                f"{prefix}{i:04}{suffix}"
                for prefix, width in (("h", 1), ("y", 1), ("d", 2), ("s", 6))
                for i in range(size // 10)
                for suffix in ([""] if width == 1 else [f"-{j}" for j in range(width)])
            ]
        )
        assert [obj.id for obj in result.objects] == expected
        assert result.total_objects == len(expected)
        assert _SOURCE.encode() in body and (_HIDDEN.encode() in body) != restricted
    elif operation == "detail":
        assert (
            result.id == _SOURCE and result.visibility == "detail" and result.revision == size + 1
        )
        assert [obj.id for obj in result.parent_path] == ([] if restricted else ["h0000", "y0000"])
    elif operation in ("history", "page"):
        expected = [i + 1 for i in range(size, 0, -1) if not restricted or i % 5]
        if operation == "page":
            assert result.next_cursor
            assert [item.details["new_revision"] for item in result.items] == expected[:50]
        else:
            assert [item["details"]["new_revision"] for item in result] == expected
    else:
        assert result.changed and result.revision == size + 2
        assert result.etag == revision_etag(size + 2)
        assert all(getattr(result, key) == value for key, value in _NEW.items())


def _run(session, actor, operation, size, restricted):
    start = perf_counter_ns()
    access = read_access_for_principal(session, actor)
    authorized = perf_counter_ns()
    result = _query(session, access, size, operation)
    queried = perf_counter_ns()
    body = _render(operation, access, result)
    end = perf_counter_ns()
    _check(operation, result, body, size, restricted)
    return (end - start, authorized - start, queried - authorized, end - queried), len(body)


def _observe(session, actor, operation, size):
    """Count SELECT rows, including projections not seen by the ORM load counter."""
    started = elapsed = rows = 0

    def before(*args):
        nonlocal started
        started = perf_counter_ns()

    def after(conn, cursor, statement, params, context, many):
        nonlocal elapsed, rows
        elapsed += perf_counter_ns() - started
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            assert cursor.rowcount >= 0
            rows += cursor.rowcount

    conn = session.connection()
    event.listen(conn, "before_cursor_execute", before)
    event.listen(conn, "after_cursor_execute", after)
    try:
        with measure_reads(session) as cost:
            access = read_access_for_principal(session, actor)
            auth_rows, auth_sql = rows, elapsed
            _query(session, access, size, operation)
    finally:
        event.remove(conn, "before_cursor_execute", before)
        event.remove(conn, "after_cursor_execute", after)
    return dict(
        auth_sql_ms=round(auth_sql / 1e6, 3),
        operation_sql_ms=round((elapsed - auth_sql) / 1e6, 3),
        selects=cost.selects,
        auth_rows=auth_rows,
        operation_rows=rows - auth_rows,
        orm=dict(cost.loads),
    )


@pytest.mark.parametrize("size", [100, 1_000, 10_000])
def test_catalog_cost(alembic_database, size):
    # Bound the largest exploratory workload; nearest-rank p95 is its sample maximum.
    trials = 5 if size == 10_000 else 20
    engine = alembic_database.engine
    actors = _seed(engine, size)
    with engine.connect() as conn:
        print()
        print(
            json.dumps(
                dict(
                    size=size,
                    python=platform.python_version(),
                    system=platform.system(),
                    machine=platform.machine(),
                    cpus=os.cpu_count(),
                    load=os.getloadavg(),
                    postgres=conn.scalar(text("SHOW server_version")),
                    fsync=conn.scalar(text("SHOW fsync")),
                    sqlalchemy=version("sqlalchemy"),
                    driver=version("psycopg2-binary"),
                    warmup=_WARMUP,
                    trials=trials,
                )
            ),
            flush=True,
        )
    for scope, actor in actors.items():
        for operation in ("browse", "detail", "history", "page", "add"):
            print(f"\nStarting {size} {scope} {operation}", flush=True)
            samples = []
            for trial in range(_WARMUP + trials):
                with Session(engine) as session:
                    times, length = _run(session, actor, operation, size, scope == "restricted")
                if trial >= _WARMUP:
                    samples.append(times)
            p95 = {
                name: round(sorted(values)[math.ceil(trials * 0.95) - 1] / 1e6, 3)
                for name, values in zip(
                    ("total", "auth", "operation", "render"),
                    zip(*samples, strict=True),
                    strict=True,
                )
            }
            with Session(engine) as session:
                counters = _observe(session, actor, operation, size)
            with Session(engine) as session:
                tracemalloc.start()
                try:
                    access = read_access_for_principal(session, actor)
                    result = _query(session, access, size, operation)
                    body = _render(operation, access, result)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                _check(operation, result, body, size, scope == "restricted")
                assert len(body) == length
                del access, result, body
            print(
                json.dumps(
                    dict(
                        size=size,
                        scope=scope,
                        operation=operation,
                        p95_ms=p95,
                        **counters,
                        peak_bytes=peak,
                        response_bytes=length,
                        load=os.getloadavg()[0],
                    )
                ),
                flush=True,
            )


def test_graph_controls(alembic_database):
    """No disabled constraints: distinguish SQL-admissible from command-admissible."""
    engine = alembic_database.engine
    actor = _seed(engine, 100)["restricted"]
    back = dict(from_ref="device:d0001-1", relation_type="attached_to", to_ref="device:d0001-0")
    placement = dict(from_ref="host:h0001", relation_type="hosts", to_ref="system:y0000")
    with Session(engine) as session, pytest.raises(RelationshipIntegrityError) as error:
        create_relationship(session, **back)
    assert error.value.code == "relationship_cycle"
    with Session(engine) as session, pytest.raises(PlacementParentConflict):
        create_relationship(session, **placement)
    duplicate = dict(
        from_ref=f"service:{_TARGET}", relation_type="depends_on", to_ref=f"service:{_SOURCE}"
    )
    for edge, constraint in (
        (duplicate, "uq_relationships_triplet"),
        (placement, "uq_relationships_placement_parent"),
    ):
        with pytest.raises(IntegrityError) as exc, engine.begin() as conn:
            conn.execute(insert(Relationship), edge)
        assert exc.value.orig.diag.constraint_name == constraint
    with Session(engine) as session:
        access = read_access_for_principal(session, actor)
        assert _add(session, access, 100).changed
        assert not create_object_relationship(
            session,
            WriteContext(principal=actor, policy=access.policy, channel="api"),
            object_id=_SOURCE,
            expected_revision=102,
            **_NEW,
        ).changed
        assert session.scalars(select(Relationship).filter_by(**_NEW)).one()
    with Session(engine) as session, pytest.raises(CommandConflict) as error:
        session.execute(insert(Relationship), back)
        access = read_access_for_principal(session, actor)
        assert not access.policy.can(Permission.DISCOVER, "d0001-1")
        _add(session, access, 100)
    assert error.value.__cause__.code == "relationship_cycle"
    with Session(engine) as session:
        assert session.get(CatalogObject, _SOURCE).revision == 101
        assert session.scalar(select(Relationship).filter_by(**_NEW)) is None
