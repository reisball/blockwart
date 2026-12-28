"""One-hop research provenance. No edge or peer is embedded in an ordinary record."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Integer,
    String,
    and_,
    case,
    cast,
    column,
    func,
    select,
    table,
    tuple_,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Bundle, Session, aliased

from blockwart.db.graph_research import research_links_installed
from blockwart.domain.auth import Permission
from blockwart.domain.project_research import Idea, read_page
from blockwart.models import CatalogObject, ProjectRecord, ProjectRecordEvent, ProjectRecordVersion
from blockwart.schemas.project_workspace import ProjectItemIn
from blockwart.schemas.research_links import (
    CitationVersions,
    LinkDirection,
    ResearchEndpointOut,
    ResearchLinkCommandOut,
    ResearchLinkIn,
    ResearchLinkOut,
    ResearchLinksOut,
)
from blockwart.services.audit import add_audit_event
from blockwart.services.commands import (
    CommandConflict,
    CommandNotFound,
    CommandPreconditionFailed,
    CommandValidationFailed,
    WriteContext,
    authorize_object_command,
    parse_if_match,
    refresh_write_context,
    reserve_idempotency_record,
    revision_etag,
)
from blockwart.services.pagination import InvalidCursor, decode_page_cursor, encode_page_cursor
from blockwart.services.project_management import _event
from blockwart.services.project_snapshot import CITATION_REVIEW
from blockwart.services.project_workspace import (
    _record,
    read_project,
    require_record_origin,
    save_record,
)
from blockwart.services.read_access import ReadAccess

# This extension is not part of the legacy ORM/import inventory.
_LINKS = table(
    "project_research_links",
    column("home_instance", String),
    column("home_id", String),
    column("home_version", Integer),
    column("source_instance", String),
    column("source_id", String),
    column("source_version", Integer),
    column("relation", String),
    column("created_task", Boolean),
    column("author_id", String),
    column("created_at"),
)
_L = _LINKS.c


class ResearchUpgradeRequired(CommandConflict):
    """The original graph is readable but has no citation extension yet."""


def _require_extension(session):
    if not research_links_installed(session):
        raise ResearchUpgradeRequired("Research links require a database upgrade")


def _endpoint(project_id, record, version, pinned):
    data = json.loads(record.data_json)
    return ResearchEndpointOut(
        project_id=project_id,
        record_id=record.id,
        version=version,
        title=pinned["title"],
        current_version=record.version,
        current_title=data["title"],
        current_lifecycle="archived" if data.get("archived") else data.get("lifecycle", "current"),
    )


def _projection(name, project, record, pin):
    """Project titles and version metadata, not report bodies or embedded links."""
    current = cast(record.data_json, JSON)
    history = cast(pin.data_json, JSON)
    return Bundle(
        name,
        project.id.label("project_id"),
        record.id.label("record_id"),
        pin.version.label("version"),
        history["title"].as_string().label("title"),
        record.version.label("current_version"),
        current["title"].as_string().label("current_title"),
        case(
            (current["archived"].as_boolean(), "archived"),
            else_=func.coalesce(current["lifecycle"].as_string(), "current"),
        ).label("current_lifecycle"),
    )


def _review_of_link():
    """Match one exact old citation, not every use of a record or page revision."""
    event = ProjectRecordEvent
    data = cast(event.data_json, JSON)
    return and_(
        _L.relation == "cite",
        event.kind == CITATION_REVIEW,
        event.project_instance_id == _L.home_instance,
        event.record_id == _L.home_id,
        data["home_version"].as_integer() == _L.home_version,
        data["source_instance"].as_string() == _L.source_instance,
        data["source_id"].as_string() == _L.source_id,
        data["source_version"].as_integer() == _L.source_version,
    )


def _window(after, *, pending):
    identity, rest = after
    try:
        ids = identity.split(":")
        home, source, relation = rest.split(":")
        if (
            len(ids) != (2 if pending else 1)
            or any(len(key) != 36 for key in ids)
            or not 1 <= int(home) <= 2147483647
            or not 1 <= int(source) <= 2147483647
            or relation not in {"cite", "promote"}
            or "\x00" in identity
        ):
            raise ValueError
        return *ids, int(home), int(source), relation
    except ValueError as exc:
        raise InvalidCursor("Invalid link position") from exc


def list_research_links(
    session: Session,
    access: ReadAccess,
    *,
    object_id: str,
    record_id: str | None,
    direction: LinkDirection,
    limit: int = 20,
    cursor: str | None = None,
    version: int | None = None,
) -> ResearchLinksOut:
    """Without a record, return only this project's unresolved outgoing citations."""
    pending = record_id is None
    if (
        direction not in {"incoming", "outgoing"}
        or (pending and (direction != "outgoing" or version is not None))
        or not 1 <= limit <= 50
        or (version is not None and not 1 <= version <= 2147483647)
    ):
        raise CommandValidationFailed("Invalid link filter")
    project = read_project(session, access, object_id)
    anchor = None if pending else _record(session, project, record_id)
    if anchor is not None and anchor.kind not in {"page", "item"}:
        raise CommandNotFound("Record not found")
    _require_extension(session)
    scope = dict(
        resource="research_links",
        sort="peer",
        direction="asc",
        query={
            "scope": access.cursor_scope,
            "instance": project.instance_id,
            "record": anchor.id if anchor else None,
            "side": direction,
            "version": version,
        },
    )
    after = decode_page_cursor(cursor, **scope)
    home, source = aliased(CatalogObject), aliased(CatalogObject)
    h, s = aliased(ProjectRecord), aliased(ProjectRecord)
    hp, sp = aliased(ProjectRecordVersion), aliased(ProjectRecordVersion)
    outgoing = direction == "outgoing"
    focus, peer = (home, source) if outgoing else (source, home)
    anchor_id, anchor_version, peer_id = (
        (_L.home_id, _L.home_version, _L.source_id)
        if outgoing
        else (_L.source_id, _L.source_version, _L.home_id)
    )
    keys = (peer_id, _L.home_id) if pending else (peer_id,)
    order = (*keys, _L.home_version, _L.source_version, _L.relation)
    query = (
        select(
            _projection("citing", home, h, hp),
            _projection("cited", source, s, sp),
            _L.relation,
            _L.created_task,
            cast(ProjectRecordEvent.data_json, JSON)["replacement"],
        )
        .select_from(_LINKS)
        .join(home, home.instance_id == _L.home_instance)
        .join(source, source.instance_id == _L.source_instance)
        .join(h, (h.id == _L.home_id) & (h.project_instance_id == home.instance_id))
        .join(s, (s.id == _L.source_id) & (s.project_instance_id == source.instance_id))
        .join(hp, (hp.entry_id == h.id) & (hp.version == _L.home_version))
        .join(sp, (sp.entry_id == s.id) & (sp.version == _L.source_version))
        .outerjoin(ProjectRecordEvent, _review_of_link())
        .where(
            home.kind == "project",
            source.kind == "project",
            h.kind.in_(("item", "page")),
            s.kind == "page",
            focus.instance_id == project.instance_id,
            peer.id.in_(access.policy.authorized_ids(Permission.READ)),
        )
        .order_by(*order)
        .limit(limit + 1)
    )
    if pending:
        query = query.where(
            _L.relation == "cite",
            _L.home_instance != _L.source_instance,
            _L.source_version != s.version,
            ProjectRecordEvent.id.is_(None),
        )
    else:
        query = query.where(anchor_id == anchor.id)
    if version is not None:
        query = query.where(anchor_version == version)
    if after:
        query = query.where(tuple_(*order) > _window(after, pending=pending))
    rows = session.execute(query).all()
    items = [
        ResearchLinkOut(
            home=ResearchEndpointOut.model_validate(citing, from_attributes=True),
            source=ResearchEndpointOut.model_validate(cited, from_attributes=True),
            relation=relation,
            created_task=created,
            needs_review=replacement is None and cited.version != cited.current_version,
            superseded_by=replacement,
        )
        for citing, cited, relation, created, replacement in rows[:limit]
    ]
    token = None
    if len(rows) > limit:
        last = items[-1]
        primary = (last.source if outgoing else last.home).record_id
        if pending:
            primary += ":" + last.home.record_id
        token = encode_page_cursor(
            **scope,
            primary=primary,
            tie_breaker=f"{last.home.version}:{last.source.version}:{last.relation}",
        )
    return ResearchLinksOut(items=items, next_cursor=token)


def _pin(session, project, identity, version=None):
    row = _record(session, project, identity)
    if row.kind not in {"page", "item"} or row.id != identity:
        raise CommandNotFound("Record not found")
    pin = session.get(ProjectRecordVersion, (row.id, version or row.version))
    if pin is None:
        raise CommandNotFound("Record not found")
    data = json.loads(pin.data_json)
    return _endpoint(project.id, row, pin.version, data), data


def _check_review(session, project, peer, payload, source, supersedes):
    """Under both project locks, require a still-open use and the latest replacement."""
    if payload.relation != "cite" or supersedes.source_version >= source.version:
        raise CommandValidationFailed("Choose an earlier citation of the same page")
    if source.version != source.current_version:
        raise CommandPreconditionFailed("Source version changed")
    use = session.execute(
        select(_L.home_id, ProjectRecordEvent.id)
        .select_from(_LINKS)
        .outerjoin(ProjectRecordEvent, _review_of_link())
        .where(
            _L.home_instance == project.instance_id,
            _L.home_id == payload.home_record_id,
            _L.home_version == supersedes.home_version,
            _L.source_instance == peer.instance_id,
            _L.source_id == source.record_id,
            _L.source_version == supersedes.source_version,
            _L.relation == "cite",
        )
    ).one_or_none()
    if use is None:
        raise CommandNotFound("Citation not found")
    if use.id is not None:
        raise CommandConflict("Citation already superseded")


def _insert(session, project, peer, home, source, payload, actor, now, *, reuse_citation=False):
    result = session.execute(
        insert(_LINKS)
        .values(
            home_instance=project.instance_id,
            home_id=home.record_id,
            home_version=home.version,
            source_instance=peer.instance_id,
            source_id=source.record_id,
            source_version=source.version,
            relation=payload.relation,
            created_task=payload.new_task_title is not None,
            author_id=actor,
            created_at=now,
        )
        .on_conflict_do_nothing()
        .returning(_L.home_id)
    ).scalar_one_or_none()
    # For a citation the only possible conflict is the identical two-pin primary key.
    if result is None and not reuse_citation:
        raise CommandConflict("Research link already exists")


def research_destination_tag(project: CatalogObject) -> str:
    """Bind browser confirmations to one project without exposing its internal instance ID."""
    return sha256(f"research-link:{project.instance_id}".encode()).hexdigest()


def save_research_link(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    payload: ResearchLinkIn,
    expected_revision: str | None,
    idempotency_key: str,
    idempotency_ttl_seconds: int,
    supersedes: CitationVersions | None = None,
    expected_source_version: int | None = None,
    expected_destination_tag: str | None = None,
) -> ResearchLinkCommandOut:
    """Caller owns the single transaction, including optional normal task creation."""
    context = refresh_write_context(session, context, object_id=object_id)
    authorize_object_command(session, context, object_id=object_id, permission=Permission.WRITE)
    require_record_origin(context, object_id)
    access = ReadAccess(context.principal, context.policy)
    project = read_project(session, access, object_id)
    peer = read_project(session, access, payload.source_project_id)
    expected = parse_if_match(expected_revision)
    if project.id == peer.id and payload.relation != "promote":
        raise CommandValidationFailed("Use informed_by for a local citation")
    # Serialize both directions in the same order. Check identity before replay,
    # even if a public project id has since been reused with the same grants.
    instances = {project.instance_id, peer.instance_id}
    locked = session.scalars(
        select(CatalogObject)
        .where(CatalogObject.instance_id.in_(instances))
        .order_by(CatalogObject.instance_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if len(locked) != len(instances):
        raise CommandNotFound("Project not found")
    if (
        expected_destination_tag is not None
        and expected_destination_tag != research_destination_tag(project)
    ):
        raise CommandPreconditionFailed("Project instance changed")
    source, data = _pin(session, peer, payload.source_record_id, payload.source_version)
    entry = read_page(data)
    if not entry or (payload.relation == "promote" and not isinstance(entry, Idea)):
        raise CommandValidationFailed("Cite a research page or promote an idea")
    _require_extension(session)
    now = datetime.now(UTC).replace(tzinfo=None)
    replay = None
    if not payload.preview:
        receipt, replay = reserve_idempotency_record(
            session,
            context,
            key=idempotency_key,
            operation_context=f"research_link:{project.instance_id}",
            request_payload={
                "data": payload.model_dump(),
                "revision": expected,
                "instance": peer.instance_id,
                **(
                    {"expected_source_version": expected_source_version}
                    if expected_source_version is not None else {}
                ),
                **({"supersedes": supersedes.model_dump()} if supersedes else {}),
            },
            ttl_seconds=idempotency_ttl_seconds,
            now=now,
        )
    if replay is None and project.revision != expected:
        raise CommandPreconditionFailed("Project revision changed")
    if (
        replay is None
        and expected_source_version is not None
        and source.current_version != expected_source_version
    ):
        raise CommandPreconditionFailed("Source version changed")
    if replay is None and supersedes is not None:
        _check_review(session, project, peer, payload, source, supersedes)
    home = None
    if replay:
        home, _ = _pin(session, project, replay["id"], replay["version"])
    elif payload.home_record_id:
        home, target = _pin(session, project, payload.home_record_id)
        if payload.relation == "promote" and target.get("item_type") not in {"task", "decision"}:
            raise CommandValidationFailed("Promote to a task or decision")
    elif session.scalar(
        select(_L.home_id).where(
            _L.home_instance == project.instance_id,
            _L.source_instance == peer.instance_id,
            _L.source_id == source.record_id,
            _L.created_task.is_(True),
        )
    ):
        raise CommandConflict("This idea already created a task in this project")
    if replay is None and not payload.preview:
        if home is None:
            # The outer receipt binds the entire operation. Its retry never reissues
            # this internal command; both receipts and the edge commit or roll back together.
            result = save_record(
                session,
                context,
                object_id=object_id,
                payload=ProjectItemIn(kind="item", title=payload.new_task_title),
                record_id=None,
                expected_revision=expected_revision,
                idempotency_key=uuid4().hex,
                idempotency_ttl_seconds=idempotency_ttl_seconds,
            )
            home, _ = _pin(session, project, result.record.id)
        else:
            project.revision += 1
            project.updated_at = now
            session.flush()
        _insert(
            session, project, peer, home, source, payload, context.principal.id, now,
            reuse_citation=supersedes is not None,
        )
        if supersedes is not None:
            _event(
                session, project, _record(session, project, home.record_id), context,
                CITATION_REVIEW,
                {
                    **supersedes.model_dump(),
                    "source_instance": peer.instance_id,
                    "source_id": source.record_id,
                    "replacement": {"home_version": home.version, "source_version": source.version},
                },
            )
        add_audit_event(
            session,
            object_id=object_id,
            action="project_research_link",
            actor=context.principal.login,
            details={
                "record_id": home.record_id,
                "record_version": home.version,
                "relation": payload.relation,
                **({"supersedes": supersedes.model_dump()} if supersedes else {}),
                "to_ref": f"project:{peer.id}",
            },
        )
        # No peer metadata in idempotency storage; both pins are projected afresh.
        receipt.resource_id = object_id
        receipt.response_json = json.dumps({"id": home.record_id, "version": home.version})
    revision = expected if payload.preview else expected + 1
    return ResearchLinkCommandOut(
        relation=payload.relation,
        source=source,
        home=home,
        new_task_title=payload.new_task_title,
        preview=payload.preview,
        replayed=replay is not None,
        revision=revision,
        etag=revision_etag(revision),
    )
