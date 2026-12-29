# Keep deployment history out of the current Service

**Which version runs now?** Read `data.service_information.running_version`.
**What ran immediately before it, and how could we restore it?** Look up the
previous deployment in a dedicated [Project chronology](object-comments.md).
Use the approved rollback record it names, not the technical audit trail.

This is an operator convention, not a required schema, automatic migration or
deployment action. The example uses only a disposable catalog. It changes no
live data, permissions, retention policies, historical audit events or software.

## Worked example: Orbit

Here is the complete **`data`** of the small Service (not a PUT body):

```json
{
  "schema_version": 1,
  "service_information": {"running_version": "2.4.33"},
  "release_monitoring": {
    "enabled": true,
    "provider": "github_releases",
    "interval_seconds": 86400,
    "github": {"owner": "example-org", "repo": "orbit"}
  },
  "deployment_sequence": 33,
  "deployment_journal": "/api/v1/projects/orbit-rollouts/chronology",
  "previous_window_enabled": false
}
```

- The operator verifies the running installation before recording it here.
  [Release monitoring](release-monitoring.md) compares that version with an
  upstream release. It does not discover installations or maintain history.
  No second release feed is needed.
- The last three fields are local metadata. Sequence numbers identify **successful
  deployments**, even if a version is installed twice. The journal path is an
  approved, non-sensitive locator visible to all Service readers. It grants no
  access and is not a managed relationship. If even the destination name is
  restricted, use an approved lookup convention outside the Service instead.
  The window flag is a **current setting**, not deployment history.
- The Project records what was installed, when, by whom and from what source.
  The referenced rollback record owns artifact, backup, compatibility,
  restore and validation instructions. An audit event can show who changed a
  catalog record, not that a deployment succeeded, a backup is recoverable or
  a rollback is safe or authorized.

For a concrete lookup, read `GET /api/v1/objects/orbit`, then, with separate
Project read permission, `GET /api/v1/projects/orbit-rollouts/chronology`
(MCP: `blockwart.list_project_chronology` with `object_id=orbit-rollouts`).
Follow `next_cursor` until null. The fixture uses a dedicated chronology of
`implementation` entries. Below is the JSON inside one entry's Markdown code
fence, abbreviated for display only:

```json
{
  "source": "service:orbit",
  "revision": 3,
  "path": "/data/previous_32",
  "provenance": {"source_type": "manual", "managed_by": "Ops", "manual_override": true},
  "deployment": {
    "service": "orbit", "sequence": 32, "version": "2.4.32",
    "installed": "2026-02-01", "operator": "Ops",
    "rollback_ref": "https://archive.example.invalid/orbit/32",
    "notes": "Überprüfung OK.…"
  }
}
```

For Orbit sequence 33, find exactly one Orbit entry with sequence **32**:
**2.4.32**, rollback record **/orbit/32** at the illustrative URL above.
Do not sort versions or trust append order: the newest entries in the final
fixture are backfilled deployments 1–16. Missing, conflicting or inaccessible
evidence means stop and reconcile, not guess. The example resolves the
reference, not the artifact; no external request is made.

## Review and copy first

1. **Inventory one full, writable Service snapshot.** Retain its identity,
   revision, strong ETag, provenance, ordered source paths and values, including
   original actors, dates and rollback references. The explicit inventory in
   [the fixture](../tests/test_deployment_history_example.py) lists 16 paths,
   `/data/previous_17` through `/data/previous_32`. Never select or delete by
   prefix. Unknown, redacted, invalid or ambiguous fields require review.
2. **Verify recovery before copying.** Store an approved protected copy of the
   original and the inventory; reopen it independently, reconstruct the
   original document and compare all values and ordering. Test its restoration
   in isolation. Keep this recovery source available through verification and
   any rollback window. The disposable test uses an in-memory JSON round trip,
   not an operational backup.
3. **Check the destination before writing.** Confirm the exact Project
   instance, retention and recovery coverage, and approve its entire audience
   (including global roles). Check Project write permission for the copier and
   actual read access for the intended recovery operators, including access
   to the referenced rollback material. Service permissions are independent.
   Service comments share the Service audience; choose them only when that is
   intended. Project chronology is append-only, not a private per-entry ACL.
   Check the content is safe for Markdown, contains no secrets, and fits the
   4,000-character limit including metadata and fences. For larger records use
   a durable, version-specific reference to an approved archive and verify the
   archived content as well. Never truncate a copy to fit.
4. **Copy, do not move yet.** Inspect existing entries first. Append each
   approved record with `POST /api/v1/projects/orbit-rollouts/chronology`,
   `{"kind":"implementation","body":"…"}` and a distinct, saved
   `Idempotency-Key` (e.g. `orbit-deployment-0032`). Preserve the original
   provenance **inside** the body: the server attributes the new entry to the
   copier at copy time. Save the returned entry IDs with the inventory.
5. **Read back through the intended access path.** Compare all pages against
   the copy: exactly one record per deployment, same source revision, path,
   provenance, sequence, complete values and rollback references. Resolve the
   previous deployment. A successful POST alone is not verification. Until
   cutover the original remains authoritative.
6. **Authorize removal separately.** Reconfirm source and destination, and
   review the exact proposed changes. Preserve all unrelated writable fields
   under the [object contract](object-validation.md), including stored
   `manual_health` as `health`, not effective health; omit computed fields
   such as provenance `is_stale`. Keep the small locator and sequence (already
   present here). Preview the full replacement with
   `POST /api/v1/objects/orbit/update-preview` and the reviewed **Service**
   `If-Match`. Check the complete documents too: the published diff can be
   bounded. Only with approval send that same body and ETag to
   `PUT /api/v1/objects/orbit`. Re-read and compare current version, release
   settings, metadata, relationships, grants, effective access and history.
   After verification the Project is authoritative for prior deployments.

### Stop, resume or reverse

These are separate writes, not a transaction across two objects. A failed
append, unreadable destination, missing or mismatched copy means **no removal**.
On uncertain delivery, reconcile by stable deployment identity, source and
receipt. Within the idempotency window retry only an identical request as the
same principal with the original key. After expiry, read the complete journal:
reuse one exact match, copy only proven gaps, and stop on duplicates or
disagreement. Never blindly repost or try to edit immutable entries.

On a stale ETag (`412`), leave the Service intact. Re-read and reconcile
against the original inventory; do not relabel old copies as coming from a
new revision. Recheck access, verification, preview and approval before any
new removal. On an uncertain PUT, first read the Service to establish whether
it committed. To reverse a completed cleanup, reconcile the verified copy
with the latest Service, restore only the removed paths without overwriting
intervening changes, preview and obtain approval for a fresh conditional PUT.
Verify again and record which copy now leads. Leave the journal and audit
intact. This reverses a documentation change, not an installation.

For future deployments, retain evidence for the outgoing deployment **before**
replacing current facts. Reuse an existing verified record or append and verify
one, including the rollback reference. After successful installation and
verification, update the current version and sequence together with a fresh
Service ETag; never add a new history blob to the Service. If recording fails,
reconcile against the actual installation before proceeding.

## Reproduce the measurements

From the repository root with development dependencies and the
[PostgreSQL test setup](ci.md), run:

```sh
python -m pytest -q -s tests/test_deployment_history_example.py
```

The test uses the in-process REST client and isolated test databases. Each of
16 synthetic deployment values has 2,890 characters in compact JSON, **46,240
characters** in total. These are measurements in **UTF-8 bytes**, not tokens
or storage estimates:

| Payload | Inline | 16 in Project | 32 in Project |
| --- | ---: | ---: | ---: |
| Writable Service document | 47,129 | 617 | 617 |
| Full `GET /api/v1/objects/orbit` response | 50,130 | 3,618 | 3,618 |
| `recent_comments` array inside that response | 349 | 349 | 349 |
| Version update preview request | 47,129 | 617 | 617 |
| Version update preview response | 621 | 621 | 621 |

The GET uses the same path, principal and default full projection each time.
Both preview directions measure the same proposed version change to
`2.4.34` at each current ETag, **not** the one-time cleanup diff. HTTP lengths
exclude headers; document and comment lengths use compact JSON with literal
Unicode. The full response already includes the one Service comment (at most
five are previewed); the writable document contains none. Project history has
its own read cost. The test asserts the reduction and that doubling history
leaves the Service unchanged, not exact byte budgets across releases.
