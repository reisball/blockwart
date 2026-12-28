"""Append-only research provenance, installed after the frozen 0034 schema."""

from sqlalchemy import Connection, inspect, text
from sqlalchemy.orm import Session

# Both history FKs use their existing composite primary key. History does not
# carry the instance, so check that against the immutable record identity at
# insertion. No reference to a live catalog object can block Project deletion.
_LINKS = """
CREATE TABLE project_research_links (
    home_instance varchar(32) NOT NULL,
    home_id varchar(36) NOT NULL,
    home_version integer NOT NULL,
    source_instance varchar(32) NOT NULL,
    source_id varchar(36) NOT NULL,
    source_version integer NOT NULL,
    relation varchar NOT NULL CHECK (relation IN ('cite', 'promote')),
    created_task boolean NOT NULL CHECK (NOT created_task OR relation = 'promote'),
    author_id varchar(36) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    CONSTRAINT project_research_forward PRIMARY KEY
        (home_instance, home_id, home_version,
         source_instance, source_id, source_version, relation),
    FOREIGN KEY (home_id, home_version) REFERENCES project_record_versions (entry_id, version),
    FOREIGN KEY (source_id, source_version) REFERENCES project_record_versions (entry_id, version)
);
CREATE INDEX project_research_reverse ON project_research_links
    (source_instance, source_id, source_version, home_instance, home_id, home_version, relation);
CREATE UNIQUE INDEX project_research_one_task ON project_research_links
    (home_instance, source_instance, source_id) WHERE created_task;

CREATE FUNCTION graph_check_research_instances() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM project_records
                   WHERE id = NEW.home_id AND project_instance_id = NEW.home_instance)
       OR NOT EXISTS (SELECT FROM project_records
                      WHERE id = NEW.source_id AND project_instance_id = NEW.source_instance)
    THEN
        RAISE EXCEPTION 'invalid research instance binding' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER project_research_instances BEFORE INSERT ON project_research_links
FOR EACH ROW EXECUTE FUNCTION graph_check_research_instances();
CREATE TRIGGER project_research_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
ON project_research_links FOR EACH STATEMENT EXECUTE FUNCTION graph_reject_change();
"""


def research_links_installed(session: Session) -> bool:
    """Older graphs share the Alembic revision; never infer support from it."""
    return bool(session.scalar(text("SELECT to_regclass('project_research_links') IS NOT NULL")))


def check_research_links(conn: Connection) -> None:
    """Do not accept an unrelated table with the same name as a completed upgrade."""
    inspector = inspect(conn)
    key = [
        "home_instance", "home_id", "home_version",
        "source_instance", "source_id", "source_version", "relation",
    ]
    columns = inspector.get_columns("project_research_links")
    if (
        {c["name"] for c in columns} != {*key, "created_task", "author_id", "created_at"}
        or any(c["nullable"] for c in columns)
        or inspector.get_pk_constraint("project_research_links")["constrained_columns"] != key
    ):
        raise ValueError("unexpected research link layout")


def install_research_links(conn: Connection) -> None:
    """Only on a verified PostgreSQL graph, in the caller's upgrade transaction."""
    conn.exec_driver_sql(_LINKS)
