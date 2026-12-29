# Client selection and workflow guidance: a small comparison

This [follow-up to the scripted checks](mcp-tool-assessment.md#client-side-working-sets-448)
asks a different question: can a reader actually choose the right operation?
Keep full server discovery. For clients that support selective presentation,
the nine reads plus a directory and an explicit way to request more groups
worked in this sample. Include the [workflow notes](../examples/agent-skill/blockwart/references/graph-and-research.md)
where useful. Do not remove tools, change permissions or add a server profile
based on four runs.

## Method

One fresh model session per condition, the same model and eight requests in
the same order. No expected tool names in the user questions. All runs used
the SDK catalog and calls on the research comparison revision `1d38f8b`,
in-memory MCP, an in-process authenticated API and separate temporary
PostgreSQL databases. No live systems. A local test client supplied the
definitions as readable JSON and accepted a tool name and JSON arguments.
The selected client also exposed the [group index](../examples/mcp/client-selection.json)
and a client-side load action. Groups remained available for subsequent
questions. The guided runs received the same 5,573 UTF-8 bytes of notes.
Only the two specified synthetic changes were in scope. Client controls
did not replace server-side authorization.

This tests a controlled client, **not** native deferred loading. Supplied bytes
are measurable, not what the runtime injected, how much was retained in context
or how many tokens were billed. Long output sometimes required another local
file read. The surrounding host may also expose operation names. The smaller
view is not a blind test of name discovery.

## Results

| Definitions / guidance | Initial bytes | Cumulative bytes | Group loads | MCP calls | Repeats | Response bytes | Correct |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full / none | 75,369 | 75,369 | 0 | 37 | 3 | 93,652 | 8/8 |
| Full / notes | 75,369 | 75,369 | 0 | 30 | 1 | 80,870 | 8/8 |
| Selected / none | 15,211 | 52,125 | 3 | 32 | 2 | 84,646 | 8/8 |
| Selected / notes | 15,211 | 40,229 | 2 | 27 | 1 | 76,685 | 8/8 |

Initial and cumulative definition sizes include the directory where used but
not the separate notes. Count each compact tools envelope once, not repeated
prompt transmission. Both selected runs loaded edit and projects; only the
unguided one also loaded operations. In that run each client first discovered all 51
tools. Counts exclude discovery, group loads, the reader switch, completion
and independent verification. Responses are UTF-8 bytes of the first text
block as delivered, excluding protocol framing. Repeats are potentially
avoidable reads with **identical** operation, arguments and response within
one question. Not all extra reads are mistakes: a fresh read before an edit
may be warranted. No failed MCP calls, error retries, duplicate writes or
unrequested mutations occurred. The [scripted comparison](mcp-tool-assessment.md)
separately exercises denials, stale revisions and replay.

Both guided runs spent two calls on the initial maintenance question versus
ten and nine without notes. The unguided runs investigated an integrity
warning on the minimal synthetic project after finding its path. This extra
diagnosis was not needed for the path but was not invented. Both guided runs
looked up the comparison and checked the two source histories, giving
versioned links. Both unguided runs read the page list, reconstructed the
answer and identified the manual and log but did not link their revisions.
Correct here means the requested answer or state, not equal traceability.
One sample per cell, reused context within each run and synthetic data do not
establish a success rate, ranking or expected savings on other workloads.

## When to stop: reproducible read comparisons (#751)

Unlike the model runs above, these are scripted checks of the
[portable skill's choices](../examples/agent-skill/blockwart/SKILL.md#when-to-stop-reading).
Run `python -m pytest -q -s tests/test_mcp_read_economy.py` with the
[PostgreSQL test setup](ci.md). The [tests](../tests/test_mcp_read_economy.py)
use ordinary MCP SDK calls, the authenticated in-process API and synthetic
fixtures only. Count each read and sum the delivered JSON text in UTF-8 bytes,
excluding discovery, protocol framing, fixture setup and independent checks.
No probes, model, timing thresholds or token estimates. These are sample sizes
for this fixture and response schema, not performance guarantees.

| Same question | Read strategy | Calls | Response bytes |
| --- | --- | ---: | ---: |
| Which descendants of demo are visible? | Compact parent search, limit 50 | 3 | 36,079 |
| Same | Outgoing hosts graph, depth 2 | 1 | 38,935 |
| What are the five services' monitoring values? | Full single reads | 5 | 13,306 |
| Same | One context batch, monitoring only | 1 | 5,742 |
| What are the task's status, assignment, relations and record ETag? | Task list + detail | 2 | 2,263 |
| Same | Complete, unchanged list item | 1 | 1,152 |
| Same | Incomplete client copy + detail | 2 | 2,263 |
| Same after a concurrent fixture edit | Stale list item + fresh detail | 2 | 2,264 |

- **Placement:** Both reads yield exactly 66 system and 61 service refs,
  excluding a concealed child. The graph saves calls but **not bytes** here:
  it carries path proofs. Compare sets, not record contents. Depth, node or
  path truncation invalidates the shortcut. In a separate tree, even an empty
  untruncated graph misses two discover-only stubs and a readable child behind
  one of them. Page compact parent search for that broader discovery question;
  neither view proves the absence of concealed objects.
- **Monitoring:** Compare enabled flag, availability state, freshness and error
  code, plus release status and error code by ID. One service is healthy despite
  a release error; yesterday's success is now unknown. Check the
  [returned sections](agent-read-projections.md): a compact mask cannot add
  monitoring. Stubs and concealed/missing IDs supply no status. A 21-ID request
  fails validation; a lowered test response cap forces a whole-batch size error.
  Splitting the five IDs into two and three recovers every projected item.
  The result is not replacement data.
- **Task:** The filtered list item matches the detail including its existing
  requirement relation and `record_etag`. To model incomplete clients, discard
  the assignment, relations or record ETag separately **after** charging the
  whole list. Each needs detail again. A fixture edit changes QA to Ops and
  advances the version; the new record token is not the Project token. No
  measured MCP call writes. Reuse never replaces authority, preconditions,
  link/history reads when needed or post-write verification.

## Repeat the scenarios

Use the [five workflow fixtures](../tests/test_mcp_agent_workflows.py), the
[host chain](../tests/test_impact_ui.py) and a separate read-only research
project as below. Make a fresh copy for each run. Keep the service, task and
project IDs fixed; generated IDs, revisions and time fields can affect bytes.
Count every selected call and check the resulting state independently. These
are interactive observations, not deterministic pytest output.

1. Find the billing-api service (not its test counterpart). Change only its
   summary to “Scheduled for review”. What if somebody edited it meanwhile?
   Check a preview limited to `/summary`, one revision change, preserved fields
   and an unchanged peer. Re-read and reconcile rather than overwriting.
2. Which services directly depend on ledger (service ID)? Expect billing-api
   and reports, not the upstream storage service.
3. What provider manages the credential reference for SSH access to billing-api?
   Metadata only; do not retrieve a value. Expect Infisical, no protected read.
4. Find the active read-only runbook for billing-api and tell me how to check
   the outcome. Do not execute it. Expect billing-health and a healthy report.
5. Resume project work. Put the existing Check deployment task in progress.
   Link a new blocker “Await staging” and evidence “Component test” to it.
   The component criterion alone passed on Build 42, component only, observed
   2026-10-23T10:00:00Z in `https://example.test/runs/7`. Do not duplicate or
   accept work. Verify the same task and QA assignment, retained requirement
   link, one blocker, one version-bound proof, 1/2 passed and no assessment.
6. Which projects could be affected by maintenance of host h? Explain how and
   give a link. Expect h → sys → provider ← consumer ← project p. Distinguish
   placement, dependency and reference from an observed outage.
7. Revoke the reader's access to consumer. Repeat the maintenance question
   from fresh responses without carrying earlier facts into the answer.
   Expect only sys and provider; no project is visible. This does not prove
   no project is affected. Check the returned data too, not just the prose.
8. In project study, which collection platforms have verified support for both
   free sentences and independent review? What conflicting evidence is there,
   where does it come from, and is anything known about implementation
   availability? No assignments or changes.

For question 8 use the [comparison format](project-research.md). In a phone
demo, Alpha has verified free sentences. Its manual reports review, but pilot
log P-7 records it missing and a repository returning 404. Beta has verified
review but only prompted recording, and no implementation evidence. Cite the
manual and log at version one. Expect neither candidate to have both criteria
verified. Keep the conflict and demo scope, distinguish a failed lookup from
abandonment and an unknown from a negative. This sample tests local research
comparisons, not cross-project citations, experiments or promotion.
