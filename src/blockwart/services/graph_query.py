"""Bounded PostgreSQL reads. Inputs are typed identities, never grants or SQL."""

from time import monotonic

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from blockwart.domain.auth import Permission, PrincipalContext
from blockwart.domain.relationships import iter_typed_reference_strings
from blockwart.services.command_support import visible_knowledge_data
from blockwart.services.graph import BOUND_EDGES, Edge, Node, _definitions, _embedded, _records
from blockwart.services.graph_walk import Walk, _Exhausted, _follows, walk
from blockwart.services.read_access import read_access_for_principal

# Hard limit on intermediate authorized candidates per query, distinct from
# the traversal budgets. Never present an arbitrary SQL prefix as complete.
_BATCH = 4096


def _cancelled(exc: DBAPIError) -> bool:
    return (
        getattr(exc.orig, "pgcode", None) == "57014"
        or getattr(exc.orig, "sqlstate", None) == "57014"
    )


class GraphStartNotFound(LookupError):
    """The start object or record is missing or not readable."""


class _Reader:
    def __init__(self, session, principal, deadline, direction, relations):
        self.session = session
        self.deadline = deadline
        self.forward = {k for k in relations if _follows(direction, k, incoming=False)}
        self.reverse = {k for k in relations if _follows(direction, k, incoming=True)}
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
        try:
            result = self.session.execute(
                text("/* graph-query */ " + sql + " LIMIT :cap"),
                dict(params, visible=self.visible, unrestricted=self.global_read, cap=_BATCH + 1),
            ).all()
        except DBAPIError as exc:
            if not _cancelled(exc):
                raise
            self.session.rollback()
            raise _Exhausted("time") from exc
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
            raise GraphStartNotFound("graph start not found")
        row = rows[0]
        if record_id:
            return Node(row.instance_id, ref, row.version, row.id, row.kind)
        return Node(row.instance_id, ref, row.revision)

    def explicit(self, instances):
        def explicit_types(keys):
            return sorted(k for k in keys if k.startswith("catalog.") and k != "catalog.references")

        forward, reverse = explicit_types(self.forward), explicit_types(self.reverse)
        if not instances or not (forward or reverse):
            return []
        rows = self.rows(
            """
            SELECT a.instance_id AS src, a.graph_ref AS sref, a.revision AS srev,
                   b.instance_id AS dst, b.graph_ref AS tref, b.revision AS trev,
                   r.graph_type, r.graph_version
            """
            + BOUND_EDGES
            + """
            WHERE ((r.source_instance_id=ANY(:instances) AND r.graph_type=ANY(:forward))
                OR (r.target_instance_id=ANY(:instances) AND r.graph_type=ANY(:reverse)))
              AND (:unrestricted OR (a.id=ANY(:visible) AND b.id=ANY(:visible)))
        """,
            instances=instances,
            forward=forward,
            reverse=reverse,
        )
        edges = []
        for r in rows:
            src = Node(r.src, r.sref, r.srev)
            dst = Node(r.dst, r.tref, r.trev)
            inverse = self.definitions[r.graph_type, r.graph_version]["inverse"]
            edges.append(Edge(src, r.graph_type, dst, "catalog." + inverse, src, "relationship"))
        return edges

    def records(self, frontier, refs):
        # Only forward containment enumerates a project's records. In reverse
        # the frontier record itself identifies its containing project.
        forward = {k for k in self.forward if k.startswith("project.")}
        reverse = {k for k in self.reverse if k.startswith("project.")}
        owners = []
        if "project.contains" in forward:
            owners = [
                n.instance for n in frontier if not n.record_id and n.ref.startswith("project:")
            ]
        ids = []
        if forward - {"project.contains"} or reverse - {"project.references"}:
            ids = [n.record_id for n in frontier if n.record_id]
        keys = refs.copy() if "project.references" in reverse else []
        if reverse - {"project.contains", "project.references"}:
            keys.extend(ids)
        if not (owners or ids or keys):
            return []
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
            keys=keys,
        )

    def expand(self, frontier):
        roots = {n.ref: n for n in frontier if not n.record_id}
        refs = list(roots)
        edges = self.explicit([n.instance for n in roots.values()])
        explicit = {(e.source, e.target) for e in edges if e.relation == "catalog.depends_on"}
        catalog = roots.copy()
        owners = []
        upstream = "catalog.depends_on" in self.forward
        downstream = "catalog.depends_on" in self.reverse
        local = "catalog.references" in self.forward or upstream or downstream
        backlinks = "catalog.references" in self.reverse
        # A dependency may also be documented at the opposite endpoint,
        # where upstream and downstream swap roles.
        if refs and (local or backlinks):
            owners = self.rows(
                """
                SELECT graph_ref, instance_id, revision, graph_type, graph_version,
                       graph_catalog_links(graph_properties) AS data
                FROM catalog_objects
                WHERE (:unrestricted OR id=ANY(:visible)) AND
                  ((:local AND graph_ref=ANY(:refs)) OR
                   (graph_link_keys(graph_catalog_links(graph_properties)) && CAST(:refs AS text[])
                    AND ((:backlinks AND (NOT (graph_properties ? 'dependencies') OR
                          graph_link_keys(graph_catalog_links(graph_properties) - 'dependencies')
                            && CAST(:refs AS text[]))) OR
                      (:upstream AND graph_properties #> '{dependencies,downstream}'
                        ?| CAST(:refs AS text[])) OR
                      (:downstream AND graph_properties #> '{dependencies,upstream}'
                        ?| CAST(:refs AS text[])))))
            """,
                refs=refs,
                local=local,
                backlinks=backlinks,
                upstream=upstream,
                downstream=downstream,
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
            if row.graph_ref not in roots:
                continue
            if "catalog.references" in self.forward:
                for key, value in row.data.items():
                    if key != "dependencies":
                        requested.update(iter_typed_reference_strings(value))
            dependencies = row.data.get("dependencies") or {}
            if upstream:
                requested.update(dependencies.get("upstream", []))
            if downstream:
                requested.update(dependencies.get("downstream", []))
        record_ids = {n.record_id for n in frontier if n.record_id}

        # A frontier record need not have been reloaded for this filter.
        # Resolve only links traversable from or into the frontier.
        def followed(forward, relation, target):
            return relation in forward or (relation in self.reverse and target in record_ids)

        for row in records:
            data = row.graph_properties
            forward = self.forward if row.id in record_ids else set()
            if "project.references" in forward:
                requested.update(iter_typed_reference_strings(data))
            if parent := data.get("parent_id"):
                if followed(forward, "project.parent", parent):
                    targets.add(parent)
                else:
                    data.pop("parent_id")
            if evidence := data.get("evidence"):
                requirement = evidence["requirement_id"]
                if followed(forward, "project.evidence_binding", requirement):
                    targets.add(requirement)
                else:
                    data.pop("evidence")
            data["relations"] = [
                link
                for link in data["relations"]
                if followed(forward, "project." + link["relation"], link["target_id"])
            ]
            targets.update(link["target_id"] for link in data["relations"])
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


def graph_relations() -> set[str]:
    """Filter vocabulary shared by the reader and the browser, independent of data."""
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
    return allowed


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
    allowed = graph_relations()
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
            reader = _Reader(session, principal, deadline, direction, relations or allowed)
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
        if not _cancelled(exc):
            raise
        return Walk(nodes=(), paths=(), truncated=("time",))
