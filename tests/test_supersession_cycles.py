"""Historical graph damage cannot mask a cycle through the proposed node. Refs #271."""

import json

import pytest

from blockwart.domain.runbooks import RunbookIntegrityError, validate_runbook_integrity


def _row(name, target):
    return {
        "id": name,
        "kind": "runbook",
        "data_json": json.dumps({"superseded_by": f"runbook:{target}"}),
    }


@pytest.mark.parametrize("reverse_rows", [False, True])
@pytest.mark.parametrize("direction", ["superseded_by", "supersedes"])
def test_projected_cycle_is_not_masked_by_historical_cycle(reverse_rows, direction):
    rows = [_row("legacy-a", "legacy-b"), _row("legacy-b", "legacy-a")]
    if direction == "superseded_by":
        rows.append(_row("new-y", "new-x"))
        candidate = {"superseded_by": "runbook:new-y"}
    else:
        rows.append(_row("new-x", "new-y"))  # Current projected record is ignored.
        rows.append(_row("new-y", "new-z"))
        candidate = {"superseded_by": "runbook:new-y", "supersedes": ["runbook:new-z"]}
    if reverse_rows:
        rows.reverse()
    with pytest.raises(RunbookIntegrityError, match="would create a cycle"):
        validate_runbook_integrity(rows, object_id="new-x", data=candidate)


def test_reachable_historical_cycle_without_return_path_does_not_block():
    rows = [_row("legacy-a", "legacy-b"), _row("legacy-b", "legacy-a")]
    validate_runbook_integrity(rows, object_id="new-x", data={"superseded_by": "runbook:legacy-a"})
    validate_runbook_integrity(rows, object_id="new-x", data={})
