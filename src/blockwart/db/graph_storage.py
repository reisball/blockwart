"""Transactional PostgreSQL storage step for the offline 0.3 migration.

Install only on an explicitly initialized empty target or via the migration
coordinator after backup verification. Server startup never installs storage.
"""

import json
from typing import Any

from sqlalchemy import Connection, text

from blockwart.db.graph_history import install_graph_history
from blockwart.db.graph_research import install_research_links
from blockwart.db.graph_types import REGISTRY_VERSION, builtin_types, node_type_key
from blockwart.domain.relationships import EndpointDescriptor, validate_relationship_collection

SOURCE_REVISION = "20261223_0034"

_REGISTRY = """
CREATE TABLE graph_types (
    domain text NOT NULL CHECK (domain IN ('node','edge','record','project_edge')),
    name text NOT NULL CHECK (name <> ''),
    type_key text NOT NULL CHECK (type_key LIKE '%.%'),
    version integer NOT NULL CHECK (version > 0),
    definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
    PRIMARY KEY (type_key, version),
    UNIQUE (domain, name, type_key, version)
);
CREATE FUNCTION graph_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'immutable graph declaration or identity' USING ERRCODE = '23514';
END $$;
CREATE TRIGGER graph_types_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON graph_types
FOR EACH STATEMENT EXECUTE FUNCTION graph_reject_change();
"""


# JSON text remains the single write surface for existing domain commands.
# Generated columns cannot diverge, even on direct SQL updates or rollbacks.
def _pin(table: str, domain: str, name: str, payload: str) -> str:
    return f"""
    ALTER TABLE {table}
      ADD COLUMN graph_domain text GENERATED ALWAYS AS ('{domain}'::text) STORED,
      ADD COLUMN graph_version integer NOT NULL DEFAULT {REGISTRY_VERSION},
      ADD COLUMN graph_type text,
      ADD COLUMN graph_properties jsonb GENERATED ALWAYS AS ({payload}::jsonb) STORED
        CHECK (jsonb_typeof(graph_properties) = 'object'),
      ADD FOREIGN KEY (graph_domain, {name}, graph_type, graph_version)
        REFERENCES graph_types (domain, name, type_key, version);
    """


# In a BEFORE trigger PostgreSQL has not computed NEW's generated graph
# columns. The 0028 whole-row comparison would advance every no-op. Restrict
# invocation to changes to the persisted representation (including revision).
_NODES = """
DROP TRIGGER catalog_revision_advance ON catalog_objects;
CREATE TRIGGER catalog_revision_advance BEFORE UPDATE ON catalog_objects
FOR EACH ROW WHEN (
    (NEW.id, NEW.instance_id, NEW.kind, NEW.label, NEW.status, NEW.lifecycle,
     NEW.health, NEW.summary, NEW.data_json, NEW.provenance_json,
     NEW.created_at, NEW.updated_at, NEW.revision)
    IS DISTINCT FROM
    (OLD.id, OLD.instance_id, OLD.kind, OLD.label, OLD.status, OLD.lifecycle,
     OLD.health, OLD.summary, OLD.data_json, OLD.provenance_json,
     OLD.created_at, OLD.updated_at, OLD.revision)
) EXECUTE FUNCTION blockwart_catalog_revision();

ALTER TABLE catalog_objects
    ADD COLUMN graph_ref text GENERATED ALWAYS AS (kind || ':' || id) STORED,
    ADD UNIQUE (graph_ref, instance_id);

CREATE FUNCTION graph_pin_node() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.graph_type := coalesce(NEW.graph_type, 'catalog.' || NEW.kind);
        IF NEW.graph_type LIKE 'legacy.v02.%' THEN
            RAISE EXCEPTION 'legacy pin is import-only' USING ERRCODE = '23514';
        END IF;
    ELSIF (NEW.id, NEW.instance_id, NEW.graph_version)
          IS DISTINCT FROM (OLD.id, OLD.instance_id, OLD.graph_version) THEN
        RAISE EXCEPTION 'immutable graph identity or version' USING ERRCODE = '23514';
    ELSIF (NEW.kind, NEW.graph_type) IS DISTINCT FROM (OLD.kind, OLD.graph_type)
          OR (OLD.graph_type LIKE 'legacy.v02.%'
              AND NEW.data_json IS DISTINCT FROM OLD.data_json) THEN
        -- A validated write must submit the matching current declaration in
        -- the same UPDATE. Never infer a conversion from a raw kind change.
        IF NEW.graph_type = 'catalog.' || NEW.kind
           AND (NEW.kind IS DISTINCT FROM OLD.kind OR
                (OLD.graph_type LIKE 'legacy.v02.%'
                 AND NEW.data_json IS DISTINCT FROM OLD.data_json)) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'explicit graph conversion required' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER graph_node_pin BEFORE INSERT OR UPDATE ON catalog_objects
FOR EACH ROW EXECUTE FUNCTION graph_pin_node();

UPDATE project_records SET graph_type = 'project.' || kind;
ALTER TABLE project_records ALTER COLUMN graph_type SET NOT NULL;
CREATE FUNCTION graph_pin_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.graph_type := coalesce(NEW.graph_type, 'project.' || NEW.kind);
    RETURN NEW;
END $$;
CREATE TRIGGER graph_record_pin BEFORE INSERT ON project_records
FOR EACH ROW EXECUTE FUNCTION graph_pin_record();
CREATE TRIGGER graph_record_identity BEFORE UPDATE ON project_records
FOR EACH ROW WHEN (
    (NEW.id, NEW.project_instance_id, NEW.kind, NEW.graph_type, NEW.graph_version)
    IS DISTINCT FROM
    (OLD.id, OLD.project_instance_id, OLD.kind, OLD.graph_type, OLD.graph_version)
) EXECUTE FUNCTION graph_reject_change();
"""

_EDGES = """
ALTER TABLE relationships
    ADD COLUMN source_instance_id varchar(32),
    ADD COLUMN target_instance_id varchar(32);
CREATE FUNCTION graph_bind_edge() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    source_kind text;
    target_kind text;
    source_instance text;
    target_instance text;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.graph_type IS NOT NULL THEN
        IF (NEW.from_ref, NEW.to_ref, NEW.relation_type, NEW.graph_type, NEW.graph_version,
            NEW.source_instance_id, NEW.target_instance_id) IS DISTINCT FROM
           (OLD.from_ref, OLD.to_ref, OLD.relation_type, OLD.graph_type, OLD.graph_version,
            OLD.source_instance_id, OLD.target_instance_id) THEN
            RAISE EXCEPTION 'explicit edge replacement required' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    NEW.graph_type := coalesce(NEW.graph_type, 'catalog.' || NEW.relation_type);
    SELECT kind, instance_id INTO STRICT source_kind, source_instance
      FROM catalog_objects WHERE graph_ref = NEW.from_ref;
    SELECT kind, instance_id INTO STRICT target_kind, target_instance
      FROM catalog_objects WHERE graph_ref = NEW.to_ref;
    IF NEW.source_instance_id <> source_instance OR NEW.target_instance_id <> target_instance THEN
        RAISE EXCEPTION 'stale edge instance binding' USING ERRCODE = '23503';
    END IF;
    NEW.source_instance_id := source_instance;
    NEW.target_instance_id := target_instance;
    IF NOT EXISTS (
        SELECT 1 FROM graph_types
        WHERE type_key = NEW.graph_type AND version = NEW.graph_version
          AND domain = 'edge' AND name = NEW.relation_type
          AND EXISTS (
              SELECT 1 FROM jsonb_array_elements(definition->'pairs') AS pair
              WHERE pair = jsonb_build_array(source_kind,target_kind)
          )
    ) THEN
        RAISE EXCEPTION 'invalid graph endpoints or declaration' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER graph_bind_edge BEFORE INSERT OR UPDATE ON relationships
FOR EACH ROW EXECUTE FUNCTION graph_bind_edge();
UPDATE relationships SET graph_type = 'catalog.' || relation_type;
ALTER TABLE relationships
    ALTER COLUMN graph_type SET NOT NULL,
    ALTER COLUMN source_instance_id SET NOT NULL,
    ALTER COLUMN target_instance_id SET NOT NULL,
    ADD FOREIGN KEY (from_ref, source_instance_id)
        REFERENCES catalog_objects (graph_ref, instance_id) DEFERRABLE INITIALLY DEFERRED,
    ADD FOREIGN KEY (to_ref, target_instance_id)
        REFERENCES catalog_objects (graph_ref, instance_id) DEFERRABLE INITIALLY DEFERRED,
    DROP CONSTRAINT ck_relationships_known_type;
CREATE INDEX graph_forward ON relationships
    (source_instance_id, relation_type, target_instance_id);
CREATE INDEX graph_reverse ON relationships
    (target_instance_id, relation_type, source_instance_id);
CREATE UNIQUE INDEX graph_one_primary ON relationships (source_instance_id, relation_type)
    WHERE relation_type IN ('attached_to','uplinks_to') AND graph_properties->'primary'='true';
"""


def _unique_keys(items: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("ambiguous JSON object in graph source")
    return value


def _validate_source(conn: Connection) -> list[dict[str, str]]:
    endpoints = {}
    pins = []
    for row in conn.execute(text("SELECT id, kind, data_json FROM catalog_objects")):
        data = json.loads(row.data_json, object_pairs_hook=_unique_keys)
        pins.append({"id": row.id, "key": node_type_key(row.kind, data)})
        endpoints[row.id] = EndpointDescriptor(row.kind, data)
    edges = (
        conn.execute(
            text("SELECT from_ref, to_ref, relation_type, metadata_json FROM relationships")
        )
        .mappings()
        .all()
    )
    for edge in edges:
        json.loads(edge["metadata_json"], object_pairs_hook=_unique_keys)
    validate_relationship_collection(edges, endpoints)
    for payload in conn.scalars(text("SELECT data_json FROM project_records")):
        json.loads(payload, object_pairs_hook=_unique_keys)
    return pins


def check_graph_types(conn: Connection) -> None:
    """Fail closed on an unknown pin or a declaration changed in place."""
    expected = {(row["type_key"], row["version"]): row for row in builtin_types()}
    actual = conn.execute(
        text("SELECT domain,name,type_key,version,definition FROM graph_types")
    ).mappings()
    for row in actual:
        known = expected.pop((row["type_key"], row["version"]), None)
        if known != row:
            raise ValueError("unrecognized graph declaration; explicit conversion required")
    if expected:
        raise ValueError("missing graph declaration")


def insert_graph_types(conn: Connection) -> None:
    conn.execute(
        text(
            "INSERT INTO graph_types (domain,name,type_key,version,definition) "
            "VALUES (:domain,:name,:type_key,:version,CAST(:definition AS jsonb))"
        ),
        [dict(row, definition=json.dumps(row["definition"])) for row in builtin_types()],
    )


def install_graph_storage(conn: Connection) -> None:
    """Upgrade a fresh or populated 0034 target within the caller's transaction."""
    if conn.dialect.name != "postgresql" or not conn.in_transaction():
        raise ValueError("graph migration requires a PostgreSQL transaction")
    conn.exec_driver_sql(
        "LOCK TABLE alembic_version, catalog_objects, relationships, project_records, audit_events "
        "IN ACCESS EXCLUSIVE MODE"
    )
    if (
        conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        != SOURCE_REVISION
    ):
        raise ValueError("unexpected graph source revision")
    pins = _validate_source(conn)
    conn.execute(text(_REGISTRY))
    insert_graph_types(conn)
    check_graph_types(conn)
    conn.exec_driver_sql(_pin("catalog_objects", "node", "kind", "data_json"))
    conn.exec_driver_sql(_pin("project_records", "record", "kind", "data_json"))
    conn.exec_driver_sql(_pin("relationships", "edge", "relation_type", "metadata_json"))
    if pins:
        # The 0028 trigger treats any changed column as a domain edit. Only
        # backfill the storage pin under the transaction's exclusive lock;
        # rolling back the migration also rolls back the trigger state.
        conn.exec_driver_sql("ALTER TABLE catalog_objects DISABLE TRIGGER catalog_revision_advance")
        conn.execute(text("UPDATE catalog_objects SET graph_type=:key WHERE id=:id"), pins)
        conn.exec_driver_sql("ALTER TABLE catalog_objects ENABLE TRIGGER catalog_revision_advance")
    conn.exec_driver_sql("ALTER TABLE catalog_objects ALTER COLUMN graph_type SET NOT NULL")
    conn.execute(text(_NODES))
    conn.exec_driver_sql(_EDGES)
    install_graph_history(conn)
    conn.exec_driver_sql(_LINK_INDEXES)
    install_research_links(conn)


# Only candidate lookups: the pinned domain schema and access policy still
# determine which leaves actually produce edges. No duplicate graph writes.
CATALOG_LINKS_SQL = """
CREATE FUNCTION graph_catalog_links(data jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT coalesce(jsonb_object_agg(key, value), '{}'::jsonb)
  FROM jsonb_each(data)
  WHERE key IN ('dependencies', 'related_assets', 'related_services', 'related_systems',
    'related_projects', 'related_runbooks', 'runbooks',
    'credential_references', 'access_methods', 'auth', 'applies_to', 'supersedes',
    'superseded_by', 'scope', 'used_by')
$$;
"""

_LINK_INDEXES = CATALOG_LINKS_SQL + """
CREATE FUNCTION graph_record_links(data jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT jsonb_build_object(
    'parent_id', data->'parent_id',
    'credential_reference', data->'credential_reference',
    'related_objects', coalesce(data->'related_objects','[]'::jsonb),
    'relations', coalesce(data->'relations','[]'::jsonb),
    'evidence', CASE WHEN jsonb_typeof(data->'evidence')='object'
      THEN jsonb_build_object(
        'requirement_id', data#>'{evidence,requirement_id}',
        'requirement_revision', data#>'{evidence,requirement_revision}',
        'criteria', data#>'{evidence,criteria}') END)
$$;
CREATE FUNCTION graph_link_keys(data jsonb) RETURNS text[]
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT ARRAY(SELECT leaf #>> '{}'
    FROM jsonb_path_query(data, 'strict $.** ? (@.type() == "string")') leaf
    WHERE octet_length(leaf #>> '{}') <= 2048)
$$;
CREATE INDEX graph_catalog_backlinks ON catalog_objects
    USING gin (graph_link_keys(graph_catalog_links(graph_properties)));
CREATE INDEX graph_record_backlinks ON project_records
    USING gin (graph_link_keys(graph_record_links(graph_properties)));
"""
