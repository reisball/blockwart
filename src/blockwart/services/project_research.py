"""Bounded research projections over authorized workspace pages and pinned links."""

from collections import defaultdict

from pydantic import ValidationError

from blockwart.domain.project_research import (
    Answer,
    Comparison,
    Finding,
    Idea,
    Recommendation,
    parse_page,
    read_page,
)
from blockwart.services import research_citations as citations
from blockwart.services.commands import CommandConflict, CommandValidationFailed
from blockwart.services.project_experiments import answer_context, validate_experiment
from blockwart.services.project_snapshot import ProjectSnapshot

MAX_CITATIONS = 8
MAX_COMPARISON_CITATIONS = 24
MAX_BACKLINKS = 20


def _origin_key(entry, data):
    if entry and entry.origin:
        page_id = entry.origin.page_id
        return page_id, dict(citations.pins(data)).get(page_id), entry.origin.line, entry.type
    return None


def validate_research(session, identity, data, old, graph, rows):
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
    pins = citations.pins(data)
    limit = MAX_COMPARISON_CITATIONS if isinstance(entry, Comparison) else MAX_CITATIONS
    if len(pins) > limit or len(dict(pins)) != len(pins):
        raise CommandValidationFailed(f"Use at most {limit} distinct research citations")
    versions = citations.versions(session, pins, graph)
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
    validate_experiment(session, entry, prior, data, old, by_type, versions, rows)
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
                citations.pins(finding)
            ).intersection(by_type["subject"]):
                raise CommandValidationFailed(
                    "Match each finding to a criterion and subject version"
                )
    if isinstance(entry, Recommendation) and len(by_type["comparison"]) != 1:
        raise CommandValidationFailed("A provisional recommendation needs one cited comparison")


def _matrix(session, entry, snapshot, versions, links):
    subjects = [link for link in links.values() if link["type"] == "subject"]
    findings = {pin: versions[pin] for pin, link in links.items() if link["type"] == "finding"}
    basis = citations.versions(
        session,
        (p for finding in findings.values() for p in citations.pins(finding)),
        snapshot.by_id,
    )
    cells = defaultdict(list)
    for pin, data in findings.items():
        finding = read_page(data)
        refs = [citations.link(snapshot, p, basis[p]) for p in citations.pins(data) if p in basis]
        subject = next((c for c in refs if c["type"] == "subject"), None)
        if subject:
            cells[subject["id"], finding.criterion].append(
                {**links[pin], **finding.model_dump(exclude_none=True), "citations": refs}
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
    narrative = data.get("item_type") in {"question", "decision"}
    if not entry and data["kind"] != "page" and not narrative:
        return None
    if narrative and not any(read_page(snapshot.graph[key]) for key, _ in citations.pins(data)):
        return None
    backlinks = []
    for other in snapshot.rows if not narrative else ():
        source = snapshot.graph[other.id]
        version = dict(citations.pins(source)).get(identity)
        if version and (entry or read_page(source)):
            link = citations.link(snapshot, (other.id, other.version), source)
            link["cited_version"] = version
            link["role"] = citations.labels(source, identity, entry.type if entry else "page")[1]
            if source.get("item_type") == "question":
                link["status"] = source["status"]
            backlinks.append(link)
            if len(backlinks) > MAX_BACKLINKS:
                break
    versions = (
        citations.versions(session, citations.pins(data), snapshot.by_id)
        if entry or narrative
        else {}
    )
    links = {}
    for pin in citations.pins(data):
        if pin not in versions or (narrative and not read_page(versions[pin])):
            continue
        link = citations.link(snapshot, pin, versions[pin])
        link["role"] = citations.labels(data, pin[0], link["type"])[0]
        links[pin] = link
    if not entry and not backlinks and not links:
        return None
    result = {
        "citations": list(links.values()),
        "backlinks": backlinks[:MAX_BACKLINKS],
        "has_more_backlinks": len(backlinks) > MAX_BACKLINKS,
    }
    if entry:
        result.update(entry.model_dump(exclude_none=True))
        if isinstance(entry, Answer):
            result.update(answer_context(session, snapshot, data, entry, versions))
        if isinstance(entry, Comparison):
            result["rows"] = _matrix(
                session,
                entry,
                snapshot,
                versions,
                links,
            )
    return result


def search_text(data):
    entry = read_page(data)
    if not entry:
        return data.get("body", "")
    values = entry.model_dump(exclude_none=True, exclude={"type", "origin", "reviewed_versions"})
    if roles := values.get("roles"):
        values["roles"] = list(roles.values())
    return "\n".join(
        [f"research:{entry.type}"]
        + [
            "\n".join(value) if isinstance(value, list) else str(value)
            for value in values.values()
            if value != ""
        ]
    )
