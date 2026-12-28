"""Local experiment evidence and explicit reviews; never requirement assessments."""

from itertools import batched

from blockwart.domain.project_research import (
    Answer,
    Finding,
    Hypothesis,
    Observation,
    Run,
    Source,
    read_page,
)
from blockwart.domain.provenance import parse_rfc3339_utc
from blockwart.schemas.project_workspace import ProjectSearchHitOut
from blockwart.services.commands import CommandPreconditionFailed, CommandValidationFailed
from blockwart.services.research_citations import labels, link, pins, versions


def _load_basis(session, direct, authorized_ids):
    """Two more batches: observation → run → inputs, or finding → direct premises."""
    premises = versions(
        session,
        (
            p
            for data in direct.values()
            if isinstance(read_page(data), (Observation, Finding))
            for p in pins(data)
        ),
        authorized_ids,
    )
    inputs = versions(
        session,
        (p for data in premises.values() if isinstance(read_page(data), Run) for p in pins(data)),
        authorized_ids,
    )
    return direct | premises | inputs


def _paths(data, basis):
    """Yield every selected path. Descriptive citations need not form a DAG."""
    for pin in pins(data):
        yield (pin,)
        if isinstance(read_page(basis[pin]), (Observation, Finding)):
            for child in pins(basis[pin]):
                yield pin, child
                if isinstance(read_page(basis[child]), Run):
                    for source in pins(basis[child]):
                        yield pin, child, source


def _outdated(paths, current):
    return {key: current[key].version for *_, (key, v) in paths if current[key].version != v}


def validate_experiment(session, entry, prior, data, old, by_type, direct, rows):
    """Validate only new experiment types, after the workspace has checked all pins."""
    if not isinstance(entry, (Hypothesis, Run, Observation, Answer)):
        return
    targets = set(dict(pins(data)))
    if entry.origin:
        targets.remove(entry.origin.page_id)
    if isinstance(entry, Hypothesis):
        if targets:
            raise CommandValidationFailed("Link the question to the hypothesis, not vice versa")
        return
    if isinstance(entry, Observation):
        if len(by_type["run"]) != 1 or len(targets) != 1:
            raise CommandValidationFailed("An observation needs exactly one run")
        return
    if len(by_type["hypothesis"]) != 1:
        raise CommandValidationFailed("Cite exactly one hypothesis")
    hypothesis = by_type["hypothesis"][0][0]
    targets.remove(hypothesis)
    if isinstance(entry, Run):
        if set(entry.roles) != targets or len(by_type["source"]) != 2:
            raise CommandValidationFailed("Label two source citations as protocol and material")
        return
    evidence = {key for kind in ("observation", "source", "finding") for key, _ in by_type[kind]}
    if targets != evidence or set(entry.roles) != targets:
        raise CommandValidationFailed("Label each observation, source or finding as evidence")
    if not prior:
        if entry.review != "initial" or entry.reviewed_versions or data["lifecycle"] != "current":
            raise CommandValidationFailed("Start with a current initial review")
        return
    if entry == prior and pins(data) == pins(old) and data["lifecycle"] == old["lifecycle"]:
        return  # Unrelated edits do not acknowledge any changed evidence.
    if entry.scope != prior.scope or hypothesis not in dict(pins(old)):
        raise CommandValidationFailed("Use a new answer for a different hypothesis or scope")
    if (
        prior.review == "superseded"
        or entry.review == "initial"
        or entry.rationale == prior.rationale
    ):
        raise CommandValidationFailed("Choose an explicit reassessment and give a new rationale")
    if entry.review == "superseded":
        if data["lifecycle"] != "superseded":
            raise CommandValidationFailed("Mark the superseded answer as superseded")
    elif data["lifecycle"] != "current":
        raise CommandValidationFailed("Use an explicit supersession to retire an answer")
    if entry.review != "revised" and (
        entry.conclusion != prior.conclusion
        or entry.roles != prior.roles
        or dict(pins(data)) != dict(pins(old))
    ):
        raise CommandValidationFailed("Use revised to change the conclusion or evidence")
    if entry.reviewed_versions:
        current = {row.id: row for row in rows}
        basis = _load_basis(session, direct, current)
        outdated = _outdated(_paths(data, basis), current)
        if not entry.reviewed_versions.items() <= outdated.items():
            raise CommandPreconditionFailed("Refresh changed evidence before reassessment")


def _experiments(snapshot, entry, data, basis):
    for pin in pins(data):
        record = basis[pin]
        observation = read_page(record)
        if not isinstance(observation, Observation):
            continue
        run_pin = next(p for p in pins(record) if isinstance(read_page(basis[p]), Run))
        run_data = basis[run_pin]
        run = read_page(run_data)
        inputs = []
        for source in pins(run_data):
            ref = link(snapshot, source, basis[source])
            ref["role"] = labels(run_data, source[0], ref["type"])[0]
            inputs.append(ref)
        yield {
            "observation": {
                **link(snapshot, pin, record),
                **observation.model_dump(exclude_none=True),
                "role": entry.roles[pin[0]],
            },
            "run": {**link(snapshot, run_pin, run_data), **run.model_dump(exclude_none=True)},
            "inputs": inputs,
        }


def answer_context(session, snapshot, data, entry, direct):
    basis = _load_basis(session, direct, snapshot.by_id)
    paths = list(_paths(data, basis))
    changes = []
    for path in paths:
        key, version = path[-1]
        row = snapshot.by_id[key]
        reviewed = entry.reviewed_versions.get(key)
        if version == row.version or reviewed == row.version:
            continue
        trail = []
        previous = data
        for pin in path:
            target = link(snapshot, pin, basis[pin])
            target["role"] = labels(previous, pin[0], target["type"])[0]
            trail.append(target)
            previous = basis[pin]
        current = link(snapshot, (key, row.version), snapshot.graph[key])
        for ref, record in ((trail[-1], previous), (current, snapshot.graph[key])):
            if isinstance(source := read_page(record), Source):
                ref.update(source.model_dump(exclude_none=True))
        changes.append(
            {
                "path": trail,
                "current": current,
                "reviewed_version": reviewed,
            }
        )
    return {
        "lifecycle": data["lifecycle"],
        "experiments": list(_experiments(snapshot, entry, data, basis)),
        "needs_review": data["lifecycle"] == "current" and bool(changes),
        "changes": changes,
    }


def review_filter(term):
    """Name of an exact computed view for a normalized workspace query."""
    if term in {"research:due", "research:answers", "research:changes"}:
        return term.removeprefix("research:")
    if term and term.startswith("research:changes:"):
        return "changes"
    return None


def review_search(session, snapshot, term):
    """Reserved exact project queries; ordinary text cannot inject queue entries."""
    answers = []
    for row in snapshot.rows:
        data = snapshot.graph[row.id]
        if row.kind != "page" or data.get("lifecycle") != "current":
            continue
        entry = read_page(data)
        if term == "research:due":
            due = data.get("review_after")
            if entry and due and parse_rfc3339_utc(due) <= snapshot.now:
                yield ProjectSearchHitOut(kind="page", id=row.id, title=data["title"], text=due)
        elif isinstance(entry, Answer):
            answers.append((row.id, data, entry))
    _, scoped, scope = term.partition("research:changes:")
    for group in batched(answers, 32):
        direct = versions(
            session, (pin for _, data, _ in group for pin in pins(data)), snapshot.by_id
        )
        basis = _load_basis(session, direct, snapshot.by_id)
        for key, data, entry in group:
            paths = list(_paths(data, basis))
            stale = _outdated(paths, snapshot.by_id)
            pending = sorted(stale.items() - entry.reviewed_versions.items())
            if term != "research:answers" and (
                not pending or scoped and scope not in {k for k, _ in pending}
            ):
                continue
            lines = [entry.scope, entry.conclusion]
            for identity, version in pending:
                previous = sorted({v for *_, (key, v) in paths if key == identity and v != version})
                cited = ", ".join(f"v{v}" for v in previous)
                lines.append(f"{snapshot.by_id[identity].short_code} {cited} → v{version}")
            yield ProjectSearchHitOut(
                kind="page", id=key, title=data["title"], text="\n".join(lines)
            )
