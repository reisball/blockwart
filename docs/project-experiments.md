# Experiments and reassessment (#446)

## Is a frontal camera enough?

Use **Research → New research page** in a Research or Experiment workspace.
This synthetic [worked example](../tests/test_project_experiments.py) uses no
media, participants, downloads or external actions. It separates three judgments:
**the program ran**, **the output preserved meaning**, and **a reviewer accepted
a requirement**. Only the first is true in the semantic experiment below.

1. Create a hypothesis *Frontal alone restores meaning*, scope *Paired views*.
   On an ordinary question *Is angle sufficient?*, cite the hypothesis via
   **Informed by**. Follow the hypothesis backlinks to see what tested it.
2. Use separate source pages for the protocol and material manifest. Record
   editions and retrieval dates. Create runs for unchanged local models A and B
   without messenger transport, each citing the hypothesis (blank role), protocol
   and material. Both **completed**. The success criterion was preservation of
   core meaning in both frontal passages. The same signer provided two distinct
   passages, each frontal and 30° left. Four files, not four independent meanings;
   no unseen signer. Keep configuration, grouping, split and reproduction notes
   with the runs.
3. Create an observation for each run: **0/4** originals retained meaning.
   A separate preprocessing run for A yielded **0/12** variants of those same
   passages. These observations contradict the remedy, not twenty independent
   messages. A negative control generated text on black frames: evidence of
   ungrounded output, **inconclusive** about the cause of these errors.
4. Save the reviewed answer *Frontal alone insufficient here* for this hypothesis.
   Cite the three misses as supporting the **answer** and the control as qualifying
   it. Keep a contrary report in another domain as challenging evidence. Capture
   gaps confound angle comparisons; the narrative is not an independent
   back-translation. Neither a population accuracy nor an isolated angle effect
   follows. Viewpoint sensitivity remains open. Propose comparing a permitted
   in-domain reference with a held-out everyday sample. To open this follow-up,
   cite the answer on another question. No assignment is implied.
5. The separate checkpoint and preprocessing test passed **1/1**. Give it its
   own technical hypothesis, run, observation and answer. Its success neither
   establishes semantic success nor disappears after a semantic failure.
6. Correct the paired manifest on its source page. Open **Answers needing
   reassessment**, or follow the scoped link on that source. Only the semantic
   answer appears. Expand its cited observations and compare each affected
   path and revision. If only a label changed, choose **Reassess answer**,
   select **Reaffirmed**, explain why and check the inspected revision. Save.
   The original citations still point to the original material. A further
   manifest revision puts the answer back on the list.

## Existing page operations, no new tools

Use the [structured page format, permissions, history, retries and paths](project-research.md)
with the existing `save_project_record` or `act_on_project_record`. All examples are
local to one authorized project instance. Put these fields in the JSON part of
the `blockwart-research/v1` body, not at the top level. Titles describe each page.
Use at most eight distinct versioned `informed_by` page references per page,
including any immutable adoption origin. No self-links. The existing relation
keeps the UUID and revision. Only the role is added in the body, keyed by that UUID.

- `hypothesis`: `scope`; use the title for the claim. No other inputs except
  optional adoption origin. A question investigates it (reverse: investigated by).
- `run`: `execution` (completed, failed or aborted), `expected`, `criterion`,
  `configuration` including model revision, `sample_unit`, `grouping`, `split`,
  `reproducibility`, optional safe HTTP(S) `artifact_url`. It tests exactly one
  hypothesis (tested by). Cite two distinct source pages and set
  `"roles":{"<protocol UUID>":"protocol","<material UUID>":"material"}`
  (reverse: protocol for, material for). Store only safe references.
- `observation`: the title records the outcome. Set `observed_at` (RFC3339),
  finite numeric `measurement`, `unit`, positive integer `denominator`,
  `limitations`, and `interpretation` of the tested hypothesis (supported,
  contradicted or inconclusive). Cite exactly one run (observed in / produced).
  Make separate observations for different measurements.
- `answer`: addresses one hypothesis (answered by). Cite one to seven observations,
  findings or sources. Give **each** one role, relative to the conclusion:
  supported_by / supports, challenged_by / challenges, qualified_by / qualifies.
  A follow-up question or explicit decision may cite the answer separately.
  The evidence role does not change observation interpretation or imply a
  dependency, task, decision, summary update or requirement acceptance.

### Answer size

Each of the five text fields allows up to 1,000 characters, but the **entire
page body** must fit in 4,000 Unicode code points. This includes the format
prefix, compact JSON structure, escaped quotes, backslashes and line breaks,
evidence roles, reviewed versions and any adoption origin. The title and
ordinary relations are separate. If the answer fields, including reviewed
versions, stay unchanged, a title-only edit preserves the original body and
any extra whitespace or escaping from REST or MCP. Check the review selections
first: when newer evidence is available, the editor leaves the previous
acknowledgement unchecked. Changing those selections requires a reassessment.

The editor shows the remaining budget and updates it locally as you type
when scripts are enabled. If the total is too large, the server shows how
far over the limit you are and returns the filled-in form, even without
scripts. If no evidence role was selected, the form also flags that omission.
Choose the missing roles and shorten the text to fit. The rejected draft stays
in that response only: it creates no revision and is not saved for later retrieval.

When adopting a report line, the selector previews the cited revision even
if the report has changed. If you leave the report version blank, the selector
shows the current report and the version field stays blank. Saving the new
answer captures that revision.

A selected evidence revision stays checked even if someone else has already
reassessed the answer or updated its citations. The form flags outdated
selections without acknowledging any newer revision for you. It keeps the
original project version: if it conflicts, copy your draft and reopen the
editor to review the changes before saving.

Example inner JSON (substitute real authorized record UUIDs and include the
hypothesis and both evidence pins in the page's ordinary relations):

```json
{
  "type": "answer",
  "scope": "Two passages only",
  "conclusion": "Frontal alone insufficient here",
  "rationale": "Neither unchanged model recovered meaning",
  "uncertainties": "No population estimate or clean angle effect",
  "follow_up": "Compare permitted in-domain and held-out everyday samples?",
  "review": "initial",
  "roles": {
    "11111111-1111-4111-8111-111111111111": "supported_by",
    "22222222-2222-4222-8222-222222222222": "qualified_by"
  }
}
```

## Read and reassess

Use `GET /search?q=research:changes&limit=10` or
`blockwart.search_project_workspace` with that query. Follow `next_cursor`.
These exact project queries are computed views, not substring matches:

- `research:answers`: latest version of each current answer, including pending reviews.
- `research:changes`: current answers with unreviewed version changes, once per
  answer. Append `:<record UUID>` to restrict the list to a changed input.
- `research:due`: current research pages whose optional `review_after` has arrived,
  independent of evidence changes, publication and observation dates or task deadlines.

Open `GET /record/{id-or-code}` or `blockwart.get_project_record` for
`context.research`: citations and backlinks with roles, selected `experiments`
(observation, run and inputs), `needs_review` and `changes` containing each
pinned `path`, `current` revision and any `reviewed_version`. The detail follows
direct pins, observation → run → inputs and findings' direct premises (including
inputs of a directly cited run). It does not recursively crawl arbitrary background
citations, infer relevance from text, or follow operational edges. Descriptive
links may cycle; expansion stops at those boundaries. Even a metadata edit
creates a new version, not a finding of invalidity. The queue checks pinned
history in batches of 32 answers, not one query per source. In the camera test
after the manifest edit, one answer detail was about 13.1 kB versus about
24.0 kB for a page list plus manifest history (compact JSON, known IDs,
excluding transport; not a latency guarantee).

Browser, REST and MCP answer comparisons treat CRLF, CR and LF as the same
line break. Changing line endings alone does not count as a new rationale.
A browser title-only edit retains the original answer body.

Use record history for earlier rationales, author and time. Each answer starts
as `initial` with lifecycle `current`. Change its structured body with a new
rationale and one of the following outcomes:

- `reaffirmed`: keep conclusion and pins. For retained older citations, set
  `"reviewed_versions":{"<changed UUID>":2}` to acknowledge the inspected current
  revision across its affected paths. Include all retained acknowledgements.
  Unacknowledged changes remain pending. A stale acknowledgement fails with
  412; read again before submitting a fresh review.
- `revised`: update the conclusion or evidence and its roles. Use explicit
  target versions for refreshed pins. Remove obsolete acknowledgements.
  A different hypothesis or scope needs its own answer.
- `superseded`: retain conclusion and pins, and set page lifecycle to
  `superseded`. This retires the answer from current lists, not from history.

Unrelated edits do not acknowledge changes. Existing PM diagnostics still
compare raw pins; reviewer acknowledgement does not change those versions.
No project-wide or cross-project rewrite, automated observation or monitoring.
