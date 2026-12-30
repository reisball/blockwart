"""One request-local projection. No inferred grants, writes or credential contents."""

import json
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from blockwart.db.graph_types import builtin_types
from blockwart.domain.auth import Permission, PrincipalContext
from blockwart.domain.object_schema import ObjectSchemaError, _resolve_values
from blockwart.domain.relationships import (
    dependency_relationships_from_data,
    iter_typed_reference_strings,
)
from blockwart.services.read_access import read_access_for_principal


@dataclass(frozen=True, slots=True, order=True)
class Node:
    instance: str
    ref: str
    revision: int
    record_id: str = ""
    record_kind: str = ""


@dataclass(frozen=True, slots=True, order=True)
class Edge:
    source: Node
    relation: str
    target: Node
    inverse: str
    origin: Node
    field: str
    target_version: int | None = None
    requirement_revision: int | None = None
    criteria: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Graph:
    """Internal snapshot, not a wire representation. Never cache across requests."""

    nodes: frozenset[Node]
    edges: tuple[Edge, ...]
    scope: str

    def incident(self, node: Node, *, incoming: bool = False) -> tuple[Edge, ...]:
        return tuple(e for e in self.edges if (e.target if incoming else e.source) == node)


@lru_cache(maxsize=1)
def _definitions():
    # Immutable application vocabulary only, never session or user data.
    return {(r["type_key"], r["version"]): r["definition"] for r in builtin_types()}


def _legacy_links(value, path):
    """Retain the concrete location of each typed leaf, not arbitrary prose."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _legacy_links(child, f"{path}[{json.dumps(key)}]")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _legacy_links(child, f"{path}[{index}]")
    else:
        for ref in iter_typed_reference_strings(value):
            yield path, ref


def _embedded(owner, fields, data, catalog, *, legacy):
    loose = legacy and owner.ref.startswith(("project:", "runbook:"))
    for field in fields:
        if field["type"] != "reference":
            continue
        declared = field["path"]
        if loose and "." not in declared:
            # 0.2 knowledge links can be scalars or structured entries even
            # when the catalog schema declares a list (same as preflight).
            key = declared.removesuffix("[]")
            values = _legacy_links(data.get(key), f"data.{key}")
        else:
            try:
                values = _resolve_values(data, declared)
            except ObjectSchemaError:
                if not legacy:
                    raise
                continue
        for path, ref in values:
            if (
                isinstance(ref, str)
                and ref in catalog
                and ref.partition(":")[0] in field["reference_kinds"]
            ):
                yield Edge(
                    owner, "catalog.references", catalog[ref], "catalog.referenced_by", owner, path
                )
    if owner.ref.startswith(("service:", "host:", "system:", "device:")):
        for index, link in enumerate(
            dependency_relationships_from_data(owner_ref=owner.ref, data=data)
        ):
            source = catalog.get(link["from_ref"])
            target = catalog.get(link["to_ref"])
            if source and target:
                side = "upstream" if source == owner else "downstream"
                offset = 0 if side == "upstream" else len(data["dependencies"].get("upstream", []))
                yield Edge(
                    source,
                    "catalog.depends_on",
                    target,
                    "catalog.required_by",
                    owner,
                    f"data.dependencies.{side}[{index - offset}]",
                )


def _records(rows, projects, catalog, definitions, *, peers=None):
    records = dict(peers or {})
    for row in rows:
        instance = row.project_instance_id
        owner = projects[instance]
        records[instance, row.id] = Node(instance, owner.ref, row.version, row.id, row.kind)
    edges = []
    for row in rows:
        instance = row.project_instance_id
        owner = projects[instance]
        node = records[instance, row.id]
        definition = definitions[row.graph_type, row.graph_version]
        data = row.graph_properties
        edges.append(
            Edge(owner, "project.contains", node, "project.belongs_to", node, "project_instance_id")
        )
        for path, kinds in definition["catalog_references"].items():
            for location, ref in _resolve_values(data, path):
                if ref in catalog and ref.partition(":")[0] in kinds:
                    edges.append(
                        Edge(
                            node,
                            "project.references",
                            catalog[ref],
                            "project.referenced_by",
                            node,
                            location,
                        )
                    )
        if parent := data.get("parent_id"):
            edges.append(
                Edge(
                    node,
                    "project.parent",
                    records[instance, parent],
                    "project.child",
                    node,
                    "data.parent_id",
                )
            )
        for index, link in enumerate(data.get("relations", [])):
            key = "project." + link["relation"]
            edges.append(
                Edge(
                    node,
                    key,
                    records[instance, link["target_id"]],
                    "project." + definitions[key, row.graph_version]["inverse"],
                    node,
                    f"data.relations[{index}]",
                    link.get("target_version"),
                )
            )
        if proof := data.get("evidence"):
            edges.append(
                Edge(
                    node,
                    "project.evidence_binding",
                    records[instance, proof["requirement_id"]],
                    "project.bound_evidence",
                    node,
                    "data.evidence",
                    requirement_revision=proof["requirement_revision"],
                    criteria=tuple(proof["criteria"]),
                )
            )
    return records.values(), edges


def authorized_graph(engine: Engine, principal: PrincipalContext) -> Graph:
    """Resolve permissions and instance bindings at the same PostgreSQL snapshot."""
    with (
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn,
        Session(conn) as session,
        session.begin(),
    ):
        session.execute(text("SET TRANSACTION READ ONLY"))
        access = read_access_for_principal(session, principal)
        ids = sorted(access.policy.authorized_ids(Permission.READ))
        definitions = _definitions()
        rows = session.execute(
            text("""
            SELECT graph_ref, instance_id, revision, graph_type, graph_version,
                   graph_properties - 'reference' AS graph_properties
            FROM catalog_objects WHERE id = ANY(:ids)
        """),
            {"ids": ids},
        ).all()
        catalog = {r.graph_ref: Node(r.instance_id, r.graph_ref, r.revision) for r in rows}
        instances = {n.instance: n for n in catalog.values()}
        edges = []
        for row in session.execute(
            text("""
            SELECT source_instance_id, target_instance_id, graph_type, graph_version
            FROM relationships WHERE source_instance_id = ANY(:visible)
              AND target_instance_id = ANY(:visible)
        """),
            {"visible": list(instances)},
        ):
            source = instances[row.source_instance_id]
            target = instances[row.target_instance_id]
            reverse = definitions[row.graph_type, row.graph_version]["inverse"]
            edges.append(
                Edge(source, row.graph_type, target, "catalog." + reverse, source, "relationship")
            )
        explicit = {(e.source, e.target) for e in edges if e.relation == "catalog.depends_on"}
        for row in rows:
            # Legacy pins describe the minimum readable data, not every link
            # in that data. Use the same version of the catalog path inventory.
            legacy = row.graph_type.startswith("legacy.v02.")
            key = row.graph_type.replace("legacy.v02.", "catalog.", 1) if legacy else row.graph_type
            fields = definitions[key, row.graph_version]["fields"]
            for edge in _embedded(
                catalog[row.graph_ref], fields, row.graph_properties, catalog, legacy=legacy
            ):
                if (
                    edge.relation != "catalog.depends_on"
                    or (edge.source, edge.target) not in explicit
                ):
                    edges.append(edge)
        projects = {k: n for k, n in instances.items() if n.ref.startswith("project:")}
        records = session.execute(
            text("""
            SELECT project_instance_id,id,version,kind,graph_type,graph_version,
              jsonb_build_object(
                'parent_id', graph_properties->'parent_id',
                'credential_reference', graph_properties->'credential_reference',
                'related_objects', coalesce(graph_properties->'related_objects','[]'::jsonb),
                'relations', coalesce(graph_properties->'relations','[]'::jsonb),
                'evidence', CASE WHEN jsonb_typeof(graph_properties->'evidence')='object'
                  THEN jsonb_build_object(
                    'requirement_id', graph_properties#>'{evidence,requirement_id}',
                    'requirement_revision', graph_properties#>'{evidence,requirement_revision}',
                    'criteria', graph_properties#>'{evidence,criteria}') END
              ) AS graph_properties
            FROM project_records WHERE project_instance_id = ANY(:projects)
        """),
            {"projects": list(projects)},
        ).all()
        nodes, links = _records(records, projects, catalog, definitions)
        return Graph(
            frozenset(instances.values()).union(nodes),
            tuple(sorted(edges + links)),
            access.cursor_scope,
        )


# Canonical instance-bound joins for the general graph and legacy views. The
# latter still display placement stubs and preserve the original edge metadata.
BOUND_EDGES = """
    FROM relationships r
    JOIN catalog_objects a ON a.instance_id=r.source_instance_id
    JOIN catalog_objects b ON b.instance_id=r.target_instance_id
"""


def visible_relationship_statement(session: Session, access, *, object_ref: str | None = None):
    """Composable edge projection; filter bound endpoints before any page limit."""
    from sqlalchemy import and_, any_, bindparam, func, literal_column, or_, select
    from sqlalchemy.dialects.postgresql import ARRAY
    from sqlalchemy.orm import aliased
    from sqlalchemy.types import String

    from blockwart.db.graph_history import graph_installed
    from blockwart.models import CatalogObject, Relationship

    statement = select(Relationship)
    if object_ref is not None:
        statement = statement.where(
            or_(Relationship.from_ref == object_ref, Relationship.to_ref == object_ref)
        )
    if graph_installed(session):
        source, target = aliased(CatalogObject), aliased(CatalogObject)
        statement = statement.join(
            source, source.instance_id == literal_column("relationships.source_instance_id")
        ).join(target, target.instance_id == literal_column("relationships.target_instance_id"))
        left, right = source.id, target.id
    else:
        left, right = (
            func.split_part(ref, ":", 2) for ref in (Relationship.from_ref, Relationship.to_ref)
        )

    def both(permission):
        ids = bindparam(
            permission.value, sorted(access.policy.authorized_ids(permission)),
            type_=ARRAY(String()),
        )
        return and_(left == any_(ids), right == any_(ids))

    return statement.where(or_(
        and_(Relationship.relation_type == "hosts", both(Permission.DISCOVER)),
        and_(Relationship.relation_type != "hosts", both(Permission.READ)),
    ))


def visible_relationships(session: Session, access, *, object_ref: str | None = None):
    """Select edges for the existing catalog views, preserving their order."""
    from blockwart.models import Relationship

    statement = visible_relationship_statement(session, access, object_ref=object_ref)
    yield from session.scalars(statement.order_by(
        Relationship.relation_type, Relationship.from_ref, Relationship.to_ref
    ))
