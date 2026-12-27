"""Bounded PostgreSQL reads. Inputs are typed identities, never grants or SQL."""

from time import monotonic

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from blockwart.domain.auth import Permission, PrincipalContext
from blockwart.domain.relationships import iter_typed_reference_strings
from blockwart.services.command_support import visible_knowledge_data
from blockwart.services.graph import Edge, Node, _definitions, _embedded, _records
from blockwart.services.graph_walk import Walk, walk
from blockwart.services.read_access import read_access_for_principal

# Hard limit on intermediate authorized candidates per query, distinct from
# the traversal budgets. Never present an arbitrary SQL prefix as complete.
_BATCH = 4096


class _Exhausted(Exception):
    pass


class _Reader:
    def __init__(self, session, principal, deadline, relations):
        self.session = session
        self.deadline = deadline
        self.relations = relations
        self.policy = read_access_for_principal(
            session, principal, materialize_global_permissions=False
        ).policy
        self.global_read = any(
            Permission.READ in a.permissions for a in self.policy.global_authorities
        )
        self.visible = (
            [] if self.global_read else sorted(self.policy.authorized_ids(Permission.READ))
        )
        self.definitions = _definitions()

    def rows(self, sql, **params):
        if monotonic() >= self.deadline:
            raise _Exhausted("time")
        result = self.session.execute(
            text("/* graph-query */ " + sql + " LIMIT :cap"),
            dict(params, visible=self.visible, unrestricted=self.global_read, cap=_BATCH + 1),
        ).all()
        if len(result) > _BATCH:
            raise _Exhausted("work")
        return result

    def start(self, ref, record_id):
        rows = self.rows(
            """
            SELECT o.instance_id, o.graph_ref, o.revision, r.id, r.kind, r.version
            FROM catalog_objects o LEFT JOIN project_records r
              ON r.project_instance_id=o.instance_id AND r.id=:record_id
            WHERE o.graph_ref=:ref AND (:unrestricted OR o.id=ANY(:visible))
        """,
            ref=ref,
            record_id=record_id,
        )
        if not rows or (record_id and not rows[0].id):
            raise LookupError("graph start not found")
        row = rows[0]
        if record_id:
            return Node(row.instance_id, ref, row.version, row.id, row.kind)
        return Node(row.instance_id, ref, row.revision)

    def explicit(self, instances):
        if not instances:
            return []
        rows = self.rows(
            """
            SELECT a.instance_id AS src, a.graph_ref AS sref, a.revision AS srev,
                   b.instance_id AS dst, b.graph_ref AS tref, b.revision AS trev,
                   r.graph_type, r.graph_version
            FROM relationships r
            JOIN catalog_objects a ON a.instance_id=r.source_instance_id
            JOIN catalog_objects b ON b.instance_id=r.target_instance_id
            WHERE (r.source_instance_id=ANY(:instances) OR r.target_instance_id=ANY(:instances))
              AND (:unrestricted OR (a.id=ANY(:visible) AND b.id=ANY(:visible)))
              AND (:all_types OR r.graph_type=ANY(:types))
        """,
            instances=instances,
            all_types=not self.relations,
            types=list(self.relations),
        )
        edges = []
        for r in rows:
            src = Node(r.src, r.sref, r.srev)
            dst = Node(r.dst, r.tref, r.trev)
            inverse = self.definitions[r.graph_type, r.graph_version]["inverse"]
            edges.append(Edge(src, r.graph_type, dst, "catalog." + inverse, src, "relationship"))
        return edges

    def records(self, frontier, refs):
        if self.relations and not any(k.startswith("project.") for k in self.relations):
            return []
        ids = [n.record_id for n in frontier if n.record_id]
        owners = [n.instance for n in frontier if not n.record_id and n.ref.startswith("project:")]
        return self.rows(
            """
            SELECT o.graph_ref, o.revision, r.project_instance_id, r.id, r.version, r.kind,
                   r.graph_type, r.graph_version,
                   graph_record_links(r.graph_properties) AS graph_properties
            FROM project_records r JOIN catalog_objects o ON o.instance_id=r.project_instance_id
            WHERE (:unrestricted OR o.id=ANY(:visible)) AND
              (r.project_instance_id=ANY(:owners) OR r.id=ANY(:ids) OR
               graph_link_keys(graph_record_links(r.graph_properties)) && CAST(:keys AS text[]))
        """,
            owners=owners,
            ids=ids,
            keys=refs + ids,
        )

    def expand(self, frontier):
        roots = {n.ref: n for n in frontier if not n.record_id}
        refs = list(roots)
        edges = self.explicit([n.instance for n in roots.values()])
        explicit = {(e.source, e.target) for e in edges if e.relation == "catalog.depends_on"}
        catalog = roots.copy()
        owners = []
        if refs and (
            not self.relations
            or {"catalog.references", "catalog.depends_on"}.intersection(self.relations)
        ):
            owners = self.rows(
                """
                SELECT graph_ref, instance_id, revision, graph_type, graph_version,
                       graph_catalog_links(graph_properties) AS data
                FROM catalog_objects
                WHERE (:unrestricted OR id=ANY(:visible)) AND
                  (graph_ref=ANY(:refs) OR
                   graph_link_keys(graph_catalog_links(graph_properties)) && CAST(:refs AS text[]))
            """,
                refs=refs,
            )
        for row in owners:
            catalog[row.graph_ref] = Node(row.instance_id, row.graph_ref, row.revision)
        records = self.records(frontier, refs)
        projects = {
            r.project_instance_id: Node(r.project_instance_id, r.graph_ref, r.revision)
            for r in records
        }
        # Only frontier sources need additional outbound endpoints. Reverse
        # candidates are checked against the frontier itself.
        requested = set()
        targets = set()
        for row in owners:
            if row.graph_ref in roots:
                requested.update(iter_typed_reference_strings(row.data))
        for row in records:
            if row.id in {n.record_id for n in frontier}:
                requested.update(iter_typed_reference_strings(row.graph_properties))
            data = row.graph_properties
            if data.get("parent_id"):
                targets.add(data["parent_id"])
            if data.get("evidence"):
                targets.add(data["evidence"]["requirement_id"])
            targets.update(link["target_id"] for link in data.get("relations", []))
        missing = requested - catalog.keys()
        if missing:
            for row in self.rows(
                """
                SELECT graph_ref, instance_id, revision FROM catalog_objects
                WHERE graph_ref=ANY(:refs) AND (:unrestricted OR id=ANY(:visible))
            """,
                refs=sorted(missing),
            ):
                catalog[row.graph_ref] = Node(row.instance_id, row.graph_ref, row.revision)

        for row in owners:
            node = catalog[row.graph_ref]
            legacy = row.graph_type.startswith("legacy.v02.")
            key = row.graph_type.replace("legacy.v02.", "catalog.", 1)
            fields = self.definitions[key, row.graph_version]["fields"]
            data = row.data
            if not self.global_read:
                data = visible_knowledge_data(node.ref.partition(":")[0], data, self.policy)
            for edge in _embedded(node, fields, data, catalog, legacy=legacy):
                if edge.source not in frontier and edge.target not in frontier:
                    continue
                if edge.relation == "catalog.depends_on" and (edge.source, edge.target) in explicit:
                    continue
                edges.append(edge)
        targets.difference_update(r.id for r in records)
        peers = {}
        if targets:
            for row in self.rows(
                """
                SELECT project_instance_id, id, version, kind FROM project_records
                WHERE project_instance_id=ANY(:projects) AND id=ANY(:ids)
            """,
                projects=list(projects),
                ids=sorted(targets),
            ):
                instance = row.project_instance_id
                peers[instance, row.id] = Node(
                    instance, projects[instance].ref, row.version, row.id, row.kind
                )
        if records:
            _, links = _records(records, projects, catalog, self.definitions, peers=peers)
            edges.extend(e for e in links if e.source in frontier or e.target in frontier)
        return edges


def query_graph(
    engine: Engine,
    principal: PrincipalContext,
    start_ref: str,
    *,
    record_id: str = "",
    direction: str = "outgoing",
    relations: tuple[str, ...] = (),
    depth: int = 2,
    max_paths: int = 256,
    max_nodes: int = 512,
    timeout_ms: int = 2000,
    expected_instance: str | None = None,
    expected_revision: int | None = None,
) -> Walk:
    """Explain documented links, not observed faults or resolved network paths."""
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 5000:
        raise ValueError("invalid graph time budget")
    allowed = {key for (key, _), v in _definitions().items() if "inverse" in v}
    allowed.update(
        (
            "catalog.references",
            "project.references",
            "project.contains",
            "project.evidence_binding",
            "project.parent",
        )
    )
    if not isinstance(relations, tuple) or not all(k in allowed for k in relations):
        raise ValueError("unknown graph relation")
    deadline = monotonic() + timeout_ms / 1000
    try:
        with (
            engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn,
            Session(conn) as session,
            session.begin(),
        ):
            session.execute(text("SET TRANSACTION READ ONLY"))
            session.execute(
                text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(timeout_ms)}
            )
            reader = _Reader(session, principal, deadline, relations)
            start = reader.start(start_ref, record_id)
            if (
                expected_instance is not None
                and expected_instance != start.instance
                or expected_revision is not None
                and expected_revision != start.revision
            ):
                raise ValueError("stale graph start")
            return walk(
                start,
                reader.expand,
                direction=direction,
                relations=relations,
                depth=depth,
                max_paths=max_paths,
                max_nodes=max_nodes,
                deadline=deadline,
            )
    except _Exhausted as exc:
        return Walk(nodes=(), paths=(), truncated=(str(exc),))
    except DBAPIError as exc:
        if (
            getattr(exc.orig, "pgcode", None) != "57014"
            and getattr(exc.orig, "sqlstate", None) != "57014"
        ):
            raise
        return Walk(nodes=(), paths=(), truncated=("time",))
