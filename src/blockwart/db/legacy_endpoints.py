"""SQLite 0034 compatibility for access listeners synthesized by old readers."""

import json

from sqlalchemy import Connection

from blockwart.db.base import Base
from blockwart.domain.interfaces import normalize_interface_data


def _missing_endpoints(kind: str, data: dict) -> list[dict]:
    methods = data.get("access_methods")
    if not methods:
        return []

    # Declarations without IDs also reserve their deterministic IDs. Do not
    # replace or duplicate them, even if a method has a stale compatibility URL.
    original = data.get("endpoints", [])
    declared = normalize_interface_data({"endpoints": original}, kind=kind).data["endpoints"]
    existing = {ep["id"] for ep in declared}
    trial = []
    missing = {}
    for index, method in enumerate(methods):
        candidate = dict(method)
        binding = candidate.get("endpoint_id")
        if binding is not None and binding not in existing:
            # An unrelated promoted method must not supply a dangling binding.
            if not candidate.get("endpoint"):
                return []
            missing[index] = candidate.pop("endpoint_id")
        trial.append(candidate)
    if not missing:
        return []

    # Replay promotion in source order. The original bindings must agree
    # individually, including methods sharing a listener. Never persist the
    # normalized access methods, interface state, ports or existing endpoints.
    derived = normalize_interface_data(
        {**data, "access_methods": trial}, kind=kind, allow_stale_access_aliases=True
    ).data
    for index, binding in missing.items():
        if derived["access_methods"][index].get("endpoint_id") != binding:
            return []
    wanted = set(missing.values())
    return [ep for ep in derived["endpoints"] if ep["id"] in wanted]


def project_legacy_endpoints(source: Connection) -> int:
    """Expose the same projected rows to preflight, transfer and comparison.

    Only called after the original SQLite snapshot and backup compare equal.
    The connection is private to the import. The main database is read-only;
    temporary overrides disappear on close, including on dry runs and failures.
    """
    overrides = []
    count = 0
    for identity, kind, payload in source.exec_driver_sql(
        "SELECT id, kind, data_json FROM main.catalog_objects"
    ):
        try:
            additions = _missing_endpoints(kind, json.loads(payload))
        except (ValueError, KeyError, TypeError, AttributeError):
            # Leave malformed inputs to normal, sanitized preflight diagnostics.
            continue
        if not additions:
            continue
        # SQLite preserves numeric literals in unrelated extensions, unlike
        # decoding and re-encoding the entire document through Python floats.
        for endpoint in additions:
            payload = source.exec_driver_sql(
                "SELECT json_insert(?, '$.endpoints', json('[]'), '$.endpoints[#]', json(?))",
                (payload, json.dumps(endpoint, ensure_ascii=False)),
            ).scalar_one()
        overrides.append((identity, payload))
        count += len(additions)

    if overrides:
        source.exec_driver_sql(
            "CREATE TEMP TABLE endpoint_overrides (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        source.exec_driver_sql("INSERT INTO endpoint_overrides VALUES (?, ?)", overrides)
        # Column names come only from application metadata, never from SQLite.
        columns = ", ".join(
            "coalesce(o.payload, c.data_json) AS data_json" if col.name == "data_json"
            else f"c.{col.name}"
            for col in Base.metadata.tables["catalog_objects"].columns
        )
        source.exec_driver_sql(
            f"CREATE TEMP VIEW catalog_objects AS SELECT {columns} "
            "FROM main.catalog_objects c LEFT JOIN endpoint_overrides o ON o.id = c.id"
        )
    return count
