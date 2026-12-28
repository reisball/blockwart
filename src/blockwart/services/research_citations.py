"""Local, version-bound research citations shared by comparisons and experiments."""

import json

from sqlalchemy import select, tuple_

from blockwart.domain.project_research import Answer, Observation, Run, read_page
from blockwart.models import ProjectRecordVersion


def pins(data):
    return [
        (e["target_id"], e["target_version"])
        for e in data.get("relations", [])
        if e["relation"] == "informed_by" and e.get("target_version")
    ]


def versions(session, pins, authorized_ids):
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


def link(snapshot, pin, data):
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


def labels(source, target_id, target_type):
    """Forward and reverse labels, relative to the stored informed_by edge."""
    if source.get("item_type") == "question" and target_type == "hypothesis":
        return "investigates", "investigated_by"
    if source.get("item_type") == "question" and target_type == "answer":
        return "follows_up", "follow_up_question"
    entry = read_page(source)
    if isinstance(entry, Answer) and target_type == "hypothesis":
        return "addresses", "answered_by"
    if isinstance(entry, Run) and target_type == "hypothesis":
        return "tests", "tested_by"
    if isinstance(entry, Observation) and target_type == "run":
        return "observed_in", "produced"
    if isinstance(entry, (Run, Answer)) and (role := entry.roles.get(target_id)):
        reverse = {
            "protocol": "protocol_for",
            "material": "material_for",
            "supported_by": "supports",
            "challenged_by": "challenges",
            "qualified_by": "qualifies",
        }
        return role, reverse[role]
    return "informed_by", "informs"
