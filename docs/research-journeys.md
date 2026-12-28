# Research journeys: three projects, three access paths

[The joint test](../tests/test_research_journeys.py) puts the synthetic
[platform comparison](project-research.md) and [camera study](project-experiments.md)
in the same Research workspace. Two other projects cite that work. It uses no external services, media or participant
data. After setup, the browser user and service account both have **Viewer/self**
on all three projects. REST and MCP use separate token audiences for that account.
The test compares their complete JSON results and checks the corresponding
search results, links, table cells and experiment details in session-authenticated
HTML. It does not drive a graphical browser.

## Follow the evidence

- **Q1 — Verified capture and review?** Search `research:idea`, open the phone
  idea and follow its backlink to *Collection platforms*. Neither candidate has
  both verified capabilities. Common A has unknown free capture and conflicting
  review claims. Its manual is pinned to v1 (now v2); a dated 404 concerns code
  access, not abandonment. Prompt B has verified review but only inferred,
  partial capture support. Its implementation access is unknown, not negative.
- **Q2 — Why not build?** Follow the comparison's backlink to *Clarify reuse first*.
  Review claims disagree and free capture is unverified. Confirmed partner
  demand and unsuccessful reuse would warrant reconsideration. The proposal
  cites comparison v2. The workspace contains four open questions, including
  partner acceptance, not an accepted decision or an implementation task.
- **Q3 — Independent meanings?** From *Is angle sufficient?* follow the
  hypothesis to *Angle remedy*. Expand the runs: each model preserved meaning in
  **0/4** original files, covering the **same two passages**
  from one signer. No unseen signer was tested. The 0/12 preprocessing variants
  add no passages. Capture gaps and the lack of an independent back-translation
  limit the conclusion. Text on black frames does not explain the errors.
- **Q4 — Technical success?** Open both `research:answers` hits. The 1/1
  checkpoint and preprocessing check still passes. The semantic runs completed
  but contradicted the frontal-only remedy here. Neither is PM acceptance.
- **Q5 — Who cites this version?** Open **Used by** on *Collection platforms*.
  The portal cites v1; the page is now at v2. Evaluation cites that same v2.
  This compares page versions only, not the evidence behind them.
  On the revised finding *Manual review claim narrowed*, only the portal
  cites the original v1. Its earlier title remains visible. Open that pin
  or follow the citation back from the proposal. Neither project copies
  the page. See [research links](project-research-links.md).
- **Q6 — Changes and ideas?** `research:changes` lists only *Angle remedy*.
  Its three affected observation → run → material paths still cite manifest
  v1 (edition A), alongside corrected v2 (edition B). The phone idea remains
  captured and links to line 2 of the original report revision.

**Limits:** the change queue identifies outstanding changes to reviewed answers,
not a timeline of every edit since a date. Inspect the comparison itself for
the manual revision. Idea search is text discovery; check the type and state in
detail. Signer grouping and split are authored descriptions, not an automatic
independence calculation.

## Reproduce and count

With the [development dependencies and disposable PostgreSQL 17 URL](ci.md#disposable-postgresql-prerequisite)
configured, run `PYTHONPATH=src python -m pytest -qs tests/test_research_journeys.py`.
The [comparison tests](../tests/test_project_research.py) cover selective adoption,
legacy saves and ordinary projects. The [experiment tests](../tests/test_project_experiments.py)
also exercise revocation, stale review attempts and historical pins.

Per channel: **13 reads** = three searches (ideas, answers, changes), one item
list and seven details (idea, comparison, proposal, angle question, hypothesis,
semantic answer, technical answer), plus two incoming link lists (comparison and finding). Relative to `/api/v1/projects/work/workspace`,
use `GET /search?q=…&limit=2`, `GET /item?limit=4`, `GET /record/{id}` and `GET /research-links/{id}?direction=incoming&limit=2`;
the corresponding MCP tools are `blockwart.search_project_workspace`,
`blockwart.list_project_records` and `blockwart.get_project_record` (add `link_direction="incoming"` for links). This fixture
fits each page; follow cursors on larger projects. No page export or per-source
reads are needed.

One run measured **37,593 bytes** for REST, **37,593 bytes** for the authenticated
HTTP reads behind MCP and **106,747 bytes** for HTML. These are response bodies
after fixture setup, excluding headers, MCP framing and browser assets. The
test prints observed sizes and checks request counts, not latency or exact bytes.
