"""Bounded research projections over authorized workspace pages and pinned links."""

import json
from collections import defaultdict

from pydantic import ValidationError
from sqlalchemy import select, tuple_

from blockwart.domain.project_research import (
    Comparison,
    Finding,
    Idea,
    Recommendation,
    parse_page,
    read_page,
)
from blockwart.models import ProjectRecordVersion
from blockwart.services.commands import CommandConflict, CommandValidationFailed
from blockwart.services.project_snapshot import ProjectSnapshot

MAX_CITATIONS = 8
MAX_COMPARISON_CITATIONS = 24
MAX_BACKLINKS = 20


def _pins(data):
    return [
        (e["target_id"], e["target_version"])
        for e in data.get("relations", [])
        if e["relation"] == "informed_by" and e.get("target_version")
    ]


def _versions(session, pins, authorized_ids):
    """Only pins in this instance. One batch per depth, never recurse through citations."""
    keys = {(identity, v) for identity, v in pins if identity in authorized_ids}
    if not keys:
        return {}
    versions = session.scalars(
        select(ProjectRecordVersion).where(
            tuple_(ProjectRecordVersion.entry_id, ProjectRecordVersion.version).in_(keys)
        )
    )
    return {(r.entry_id, r.version): json.loads(r.data_json) for r in versions}


def _origin_key(entry, data):
    if entry and entry.origin:
        page_id = entry.origin.page_id
        return page_id, dict(_pins(data)).get(page_id), entry.origin.line, entry.type
    return None


def validate_research(session, identity, data, old, graph):
    """Run after native endpoint/version checks under the project write lock."""
    if data["kind"] != "page":
        return
    prior = read_page(old) if old else None
    try:
        entry = parse_page(data)
    except ValidationError as exc:
        raise CommandValidationFailed.from_validation("Invalid research page", exc) from exc
    except ValueError as exc:
        raise CommandValidationFailed("Invalid research page") from exc
    if not prior and not entry:
        return
    if old and (not prior or not entry or prior.type != entry.type):
        raise CommandValidationFailed("Keep the original page; create a separate research page")
    pins = _pins(data)
    limit = MAX_COMPARISON_CITATIONS if isinstance(entry, Comparison) else MAX_CITATIONS
    if len(pins) > limit or len(dict(pins)) != len(pins):
        raise CommandValidationFailed(f"Use at most {limit} distinct research citations")
    versions = _versions(session, pins, graph)
    by_type = defaultdict(list)
    for pin in pins:
        target = versions[pin]
        if target["kind"] != "page":
            raise CommandValidationFailed("Research cites pages, not requirement evidence")
        page = read_page(target)
        by_type[page.type if page else "page"].append(pin)

    origin = _origin_key(entry, data)
    if prior and _origin_key(prior, old) != origin:
        raise CommandValidationFailed("Research origin is immutable")
    if origin:
        page_id, version, line, _ = origin
        if (page_id, version) not in by_type["page"]:
            raise CommandValidationFailed("Origin requires a cited report revision")
        lines = versions[page_id, version]["body"].splitlines()
        if line > len(lines) or not lines[line - 1].strip():
            raise CommandValidationFailed("Select a nonempty line of the cited report")
        if not prior and any(
            key != identity and _origin_key(read_page(other), other) == origin
            for key, other in graph.items()
        ):
            raise CommandConflict("This report line was already adopted for this type")
    if isinstance(entry, Idea):
        changed = prior and entry.state != prior.state
        if (changed or entry.state in {"parked", "declined"}) and not entry.reason:
            raise CommandValidationFailed("Explain the idea state change")
    if isinstance(entry, Finding):
        if len(by_type["subject"]) != 1:
            raise CommandValidationFailed("A finding needs exactly one cited subject")
        if entry.grade == "source_backed" and not by_type["source"]:
            raise CommandValidationFailed("A source-backed finding needs a cited source")
        if entry.grade == "inferred" and not (by_type["finding"] or by_type["source"]):
            raise CommandValidationFailed("An inference needs a cited premise")
    if isinstance(entry, Comparison):
        if len(by_type["subject"]) > 8:
            raise CommandValidationFailed("Compare at most eight subjects")
        for pin in by_type["finding"]:
            finding = versions[pin]
            if read_page(finding).criterion not in entry.criteria or not set(
                _pins(finding)
            ).intersection(by_type["subject"]):
                raise CommandValidationFailed(
                    "Match each finding to a criterion and subject version"
                )
    if isinstance(entry, Recommendation) and len(by_type["comparison"]) != 1:
        raise CommandValidationFailed("A provisional recommendation needs one cited comparison")


def _link(snapshot, pin, data):
    identity, version = pin
    row = snapshot.by_id[identity]
    entry = read_page(data)
    return {
        "id": identity,
        "short_code": row.short_code or identity,
        "version": version,
        "current_version": row.version,
        "title": data["title"],
        "type": entry.type if entry else data.get("item_type", data["kind"]),
    }


def _matrix(session, entry, snapshot, versions, links):
    subjects = [link for link in links.values() if link["type"] == "subject"]
    findings = {pin: versions[pin] for pin, link in links.items() if link["type"] == "finding"}
    basis = _versions(
        session, (p for finding in findings.values() for p in _pins(finding)), snapshot.by_id
    )
    cells = defaultdict(list)
    for pin, data in findings.items():
        finding = read_page(data)
        citations = [_link(snapshot, p, basis[p]) for p in _pins(data) if p in basis]
        subject = next((c for c in citations if c["type"] == "subject"), None)
        if subject:
            cells[subject["id"], finding.criterion].append(
                {**links[pin], **finding.model_dump(exclude_none=True), "citations": citations}
            )
    rows = []
    for subject in subjects:
        row = []
        for criterion in entry.criteria:
            evidence = cells[subject["id"], criterion]
            results = {f["result"] for f in evidence}
            row.append(
                {
                    "criterion": criterion,
                    "result": "mixed" if len(results) > 1 else next(iter(results), "unknown"),
                    "verified_yes": results == {"yes"}
                    and any(f.get("verified_at") for f in evidence),
                    "findings": evidence,
                }
            )
        rows.append({"subject": subject, "cells": row})
    return rows


def research_context(session, snapshot: ProjectSnapshot, identity: str, data: dict):
    """Only expand a single record; never multiply the matrix into list/search pages."""
    entry = read_page(data)
    if not entry and data["kind"] != "page":
        return None
    backlinks = []
    for other in snapshot.rows:
        source = snapshot.graph[other.id]
        version = dict(_pins(source)).get(identity)
        if version and (entry or read_page(source)):
            link = _link(snapshot, (other.id, other.version), source)
            link["cited_version"] = version
            if source.get("item_type") == "question":
                link["status"] = source["status"]
            backlinks.append(link)
            if len(backlinks) > MAX_BACKLINKS:
                break
    if not entry and not backlinks:
        return None
    result = {
        "backlinks": backlinks[:MAX_BACKLINKS],
        "has_more_backlinks": len(backlinks) > MAX_BACKLINKS,
    }
    if entry:
        versions = _versions(session, _pins(data), snapshot.by_id)
        links = {pin: _link(snapshot, pin, versions[pin]) for pin in _pins(data) if pin in versions}
        result.update(entry.model_dump(exclude_none=True), citations=list(links.values()))
        if isinstance(entry, Comparison):
            result["rows"] = _matrix(session, entry, snapshot, versions, links)
    return result


def search_text(data):
    entry = read_page(data)
    if not entry:
        return data.get("body", "")
    values = entry.model_dump(exclude_none=True, exclude={"type", "origin"})
    return "\n".join(
        [f"research:{entry.type}"]
        + [
            "\n".join(value) if isinstance(value, list) else value
            for value in values.values()
            if value
        ]
    )
