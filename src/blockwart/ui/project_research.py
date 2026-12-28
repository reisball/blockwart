"""Browser adapters for explicitly selected, structured research pages."""

import json
from typing import get_args

from pydantic import Field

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
from blockwart.schemas.project_workspace import ProjectPageIn
from blockwart.services import research_citations as citations
from blockwart.services.commands import CommandNotFound, CommandValidationFailed

PAGE_BODY_LIMIT = ProjectPageIn.model_json_schema()["properties"]["body"]["maxLength"]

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


def _answer_budget(current, editing, source, checks):
    """Describe the form's initial body, including any noncanonical saved serialization."""
    saved = current.model_dump(exclude_none=True) if current else None
    stored_length = len(editing.data["body"]) if current else None
    if saved:
        initial = {
            **saved,
            "reviewed_versions": {
                key: v for key, v in current.reviewed_versions.items() if key not in checks
            },
        }
    else:
        initial = {
            "type": "answer",
            **dict.fromkeys(FIELDS["answer"], ""),
            "review": "initial",
            "roles": {},
            "reviewed_versions": {},
        }
        if source:
            initial["origin"] = {"page_id": source.id, "line": 0}
    size = (
        stored_length
        if initial == saved
        else len(PREFIX) + len(json.dumps(initial, ensure_ascii=False, separators=(",", ":")))
    )
    return {
        "answer_remaining": PAGE_BODY_LIMIT - size,
        "checked_versions": [f"{key}:{v}" for key, v in initial["reviewed_versions"].items()],
        "answer_budget": {
            "limit": PAGE_BODY_LIMIT,
            "prefix": len(PREFIX),
            "fields": FIELDS["answer"],
            "saved": saved,
            "storedLength": stored_length,
        },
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
        **(_answer_budget(current, editing, source, checks) if selected == "answer" else {}),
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


def _roles(form):
    return {
        target: role
        for target, role in zip(
            form.getlist("relation_target"), form.getlist("research_role"), strict=True
        )
        if target and role
    }


def _reviewed_versions(form):
    return {
        identity: int(version)
        for pair in form.getlist("reviewed_version")
        for identity, version in [pair.split(":")]
    }


def _draft_checks(session, snapshot, editor, form):
    """A concurrent reassessment can remove a choice from the pending changes."""
    saved = editor["research"].get("reviewed_versions")  # Absent on new answers.
    stale = []
    for identity, version in _reviewed_versions(form).items():
        row = snapshot.by_id.get(identity)
        if saved is None or not row or row.kind != "page" or not 1 <= version <= row.version:
            raise CommandNotFound("Evidence revision not found")
        if saved.get(identity) == version:
            continue  # Already rendered by the saved-version controls.
        current = editor["review_checks"].get(identity)
        if not current or version != current["version"]:
            stale.append((identity, version))
    pages = citations.versions(session, stale, snapshot.by_id)
    if len(pages) != len(stale):
        raise CommandNotFound("Evidence revision not found")
    return [citations.link(snapshot, pin, pages[pin]) for pin in stale]


def _draft_report(session, snapshot, editor, values):
    """The preview and line numbers must come from the submitted informed_by pin."""
    source = editor["adopt"]
    # pins() omits unversioned edges. Only a blank version on the actual
    # report citation captures the current revision when the answer is saved.
    versions = [
        edge["target_version"]
        for edge in values.get("relations", [])
        if edge["relation"] == "informed_by" and edge["target_id"] == source.id
    ]
    if len(versions) != 1:
        raise CommandNotFound("Report revision not found")
    version = versions[0]
    if version is None:
        return  # prepare_editor already selected the current report.
    if not 1 <= version <= source.version:
        raise CommandNotFound("Report revision not found")
    if version != source.version:
        pin = (source.id, version)
        report = citations.versions(session, [pin], snapshot.by_id).get(pin)
        if not report or report["kind"] != "page" or read_page(report):
            raise CommandNotFound("Report revision not found")
        editor["adopt"] = citations.link(snapshot, pin, report)
        editor["report"] = report


def answer_draft(session, project, snapshot, editing, form, values):
    """Rebuild authorized choices; only the submitted controls supply unsaved values."""
    editor = prepare_editor(
        project,
        snapshot,
        "page",
        editing,
        None if editing else "answer",
        None if editing else form.get("origin_page"),
    )
    if editor["research_type"] != "answer":
        raise ValueError("Not an answer editor")
    if editor["adopt"]:
        _draft_report(session, snapshot, editor, values)
    editor["research"].update({field: form[f"research_{field}"] for field in FIELDS["answer"]})
    editor["research"]["roles"] = _roles(form)
    return {
        **editor,
        "answer_remaining": PAGE_BODY_LIMIT - len(values["body"]),
        "answer_rejected": True,
        "stale_checks": _draft_checks(session, snapshot, editor, form),
        "checked_versions": form.getlist("reviewed_version"),
        "origin_line": form.get("origin_line"),
        "editing": editing,
        "values": values,
        "kind": "page",
        # The correction must not silently overwrite an intervening change.
        "etag": form["if_match"],
    }


class _UnlabelledAnswer(Answer):
    """For measuring drafts only. Keep all other answer constraints and normalization."""

    roles: dict = Field(max_length=0)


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
        data["roles"] = _roles(form)
    if selected == "answer":
        data["reviewed_versions"] = _reviewed_versions(form)
    if form.get("origin_page"):
        data["origin"] = {"page_id": form["origin_page"], "line": int(form.get("origin_line") or 0)}
    if selected == "answer":
        if not data["roles"]:
            # An empty role selection is possible in the browser. Only return
            # this incomplete body for the oversized-draft rejection path.
            incomplete = _UnlabelledAnswer.model_validate(data)
            draft = PREFIX + incomplete.model_dump_json(exclude_none=True)
            if len(draft) > PAGE_BODY_LIMIT:
                return draft
        answer = Answer.model_validate(data)
        # Keep the original serialization for title-only edits of API/MCP pages.
        if previous and read_page(previous) == answer:
            return previous["body"]
        return PREFIX + answer.model_dump_json(exclude_none=True)
    return PREFIX + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
