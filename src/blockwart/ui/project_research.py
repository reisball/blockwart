"""Browser adapters for explicitly selected, structured research pages."""

import json
from typing import get_args

from blockwart.domain.project_research import (
    PREFIX,
    Answer,
    EvidenceRole,
    Execution,
    Grade,
    IdeaState,
    Interpretation,
    MethodRole,
    Result,
    Review,
    read_page,
)
from blockwart.services.commands import CommandNotFound, CommandValidationFailed

FIELDS = {
    "hypothesis": ["scope"],
    "run": [
        "execution",
        "expected",
        "criterion",
        "configuration",
        "sample_unit",
        "grouping",
        "split",
        "reproducibility",
        "artifact_url",
    ],
    "observation": [
        "observed_at",
        "measurement",
        "unit",
        "denominator",
        "limitations",
        "interpretation",
    ],
    "answer": ["scope", "conclusion", "rationale", "uncertainties", "follow_up", "review"],
    "idea": ["state", "reason"],
    "subject": ["category", "identifier"],
    "source": [
        "identifier",
        "url",
        "publisher",
        "edition",
        "section",
        "published_at",
        "retrieved_at",
    ],
    "finding": [
        "criterion",
        "result",
        "grade",
        "observed_at",
        "verified_at",
        "scope",
        "limitations",
    ],
    "comparison": ["criteria"],
    "recommendation": ["rationale", "alternatives", "uncertainties"],
}
ROLES = {"run": get_args(MethodRole), "answer": get_args(EvidenceRole)}
CHOICES = {
    "execution": get_args(Execution),
    "interpretation": get_args(Interpretation),
    "review": get_args(Review),
    "state": get_args(IdeaState),
    "result": get_args(Result),
    "grade": get_args(Grade),
}


def prepare_editor(project, snapshot, kind, editing, requested, adopt):
    enabled = json.loads(project.data_json).get("category") in {"research", "experiment"}
    if (requested or adopt) and (not enabled or kind != "page" or editing):
        raise CommandValidationFailed("Select a new research page")
    if requested and requested not in FIELDS:
        raise CommandValidationFailed("Invalid research page type")
    current = read_page(editing.data) if editing else None
    selected = current.type if current else requested
    source = None
    if adopt:
        source = snapshot.by_id.get(adopt)
        if not source or source.kind != "page" or read_page(snapshot.graph[adopt]) or not selected:
            raise CommandNotFound("Report not found")
    checks = {}
    if selected == "answer" and editing:
        for change in editing.context["research"]["changes"]:
            link = change["current"]
            checks[link["id"]] = link
    return {
        "research_roles": ROLES.get(selected, ()),
        "review_checks": checks,
        "research_enabled": enabled,
        "research_fields": FIELDS,
        "research_choices": CHOICES,
        "research_type": selected,
        "research": current.model_dump(exclude_none=True) if current else {},
        "adopt": source,
        "report": snapshot.graph[adopt] if source else None,
    }


def research_body(form, previous=None):
    selected = form["research_type"]
    if selected not in FIELDS:
        raise ValueError("Invalid research page type")
    data = {"type": selected}
    for field in FIELDS[selected]:
        value = str(form.get(f"research_{field}") or "").strip()
        if value and field == "denominator":
            data[field] = int(value)
        elif value and field == "measurement":
            data[field] = float(value)
        elif value:
            data[field] = (
                [line.strip() for line in value.splitlines() if line.strip()]
                if field == "criteria"
                else value
            )
    if selected in ROLES:
        data["roles"] = {
            target: role
            for target, role in zip(
                form.getlist("relation_target"), form.getlist("research_role"), strict=True
            )
            if target and role
        }
    if selected == "answer":
        data["reviewed_versions"] = {
            identity: int(version)
            for pair in form.getlist("reviewed_version")
            for identity, version in [pair.split(":")]
        }
    if form.get("origin_page"):
        data["origin"] = {"page_id": form["origin_page"], "line": int(form.get("origin_line") or 0)}
    if selected == "answer":
        answer = Answer.model_validate(data)
        # Keep the original serialization for title-only edits of API/MCP pages.
        if previous and read_page(previous) == answer:
            return previous["body"]
        return PREFIX + answer.model_dump_json(exclude_none=True)
    return PREFIX + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
