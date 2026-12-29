# Catalog object concurrency

Object ETags remain strong, quoted `"rev-N"` tokens. Clients must treat them as
opaque and echo the current token for PUT, DELETE, rename, relationships and
project workspace writes. A newly created ID starts at revision 1, but a reused
ID no longer restarts at 1. No client should assume that creation means `rev-1`.

For Projects, Decisions and Runbooks, the set of visible links can change
without a revision change. See the [additional link precondition](api-v1.md#put-apiv1objectsobject_id)
for preview and PUT.

## Revision continuity (Refs #272)

Migration `20261022_0028` introduces `object_revision_clocks`, a durable per-ID
high-water mark without a foreign key to the catalog. Database triggers allocate
a revision above the retained floor on every INSERT, retain every UPDATE high-water
mark, and retain at least the last revision on DELETE. This covers ORM, command and direct SQL writes. PostgreSQL
uses an atomic UPSERT/RETURNING to serialize allocation in an AFTER INSERT
trigger. The normal post-insert refresh
reads the allocated revision before returning a response.

This is the monotonically increasing revision alternative to adding instance IDs
to public tokens. Existing authorization, If-Match parsing and atomic ID/revision
CAS all use the same persistent revision namespace. The unchanged wire format
also preserves UI/MCP/admin-token separation. No new runtime configuration is
required. Polling does not allocate revisions.

On upgrade, existing objects seed their current revisions without being changed.
Revision continuity is guaranteed from this migration forward; it cannot recover
identities or revision history already deleted before upgrade. Clocks are part of
the database backup and must not be pruned or reset while old tokens may exist.
They contain only an object ID and integer, not deleted object contents.
Use [forward recovery](deployment.md#backup-and-forward-recovery). Restore the complete database
(including clocks); a partial catalog-only restore does not preserve concurrency. A point-in-time
restore also cannot retain tokens/revisions issued after that backup; handling
stale client state across such an operational rollback remains a separate gate.

Regression coverage includes REST delete/recreate followed by stale PUT and
DELETE (412), a valid replacement token, changed and no-op stale plans at the
atomic SQL boundary, raw SQL deletion, repeated revisions and rollback on
PostgreSQL. Ordinary same-instance revision/no-op semantics
are unchanged. No deployment or issue closure is implied by this change.

Monitoring's target binding is separate from the catalog revision clock. A
monitoring observation does not claim or advance an object's business revision.

## UPDATE enforcement and delayed imports

Every representation-changing database UPDATE now retains its high-water mark,
not only creation/deletion. If a legacy ORM importer or maintenance helper writes
a lower revision (or changes stored fields without advancing the revision), the
database allocates a revision above the current row instead. An exact SQL no-op
retains its revision. This keeps the namespace monotone even for helpers that do
not use the public command CAS and may hold an old ORM snapshot. These existing
unversioned import operations keep their replacement semantics; they cannot lower
the concurrency counter or cause a later incarnation to reuse an issued token.

PostgreSQL normalizes NEW before UPDATE and serializes the clock UPSERT.
Application response paths refresh stored rows before publishing the resulting
ETag; public expected-revision/CAS and true no-op behavior remain unchanged.
The migration and model-create definitions contain the same UPDATE guard.

The seed-import/REST interleaving is covered on PostgreSQL: import reads
revision 1, REST publishes 2/3/4, delayed import cannot lower the stored
revision, delete/recreate cannot reuse 4, and the original rev-4 PUT returns 412.
Raw lower/equal/omitted increments, exact SQL no-op, clock retention and subsequent
recreation are checked separately. This corrects a review finding; initial CI
success alone did not establish this cross-write-path invariant.

Relationship commands synchronize an already persisted SQL-CAS revision into the
ORM identity map as committed state. A plain attribute assignment would emit a
redundant UPDATE at flush (including a new timestamp) after the response token was
computed; the new monotonic guard correctly exposed that double-write. Create,
metadata replacement and delete therefore avoid scheduling that redundant write,
retaining one revision increment and the same response ETag/audit semantics.

## Allocation follows successful insertion

PostgreSQL allocates from an AFTER INSERT trigger. A
BEFORE INSERT trigger also runs for an INSERT later skipped by `ON CONFLICT DO
NOTHING`; reserving there would move the clock without changing the live row.
That could make a subsequent command's computed token differ from the stored one
and would turn a later SQL no-op into a revision change. Allocating only after an
actual insertion keeps ignored inserts and no-op upserts inert.
The reused-ID correction occurs before transaction completion; application create
paths refresh the inserted row before issuing a token (an INSERT RETURNING value
alone can precede AFTER-trigger corrections). PostgreSQL conflict resolution and
the atomic clock UPSERT serialize successful ID reuse without reserving skipped
attempts. The regression checks ignored inserts, no-op upserts/updates and a real
REST relationship create/GET/delete using the returned ETag.

## Command modules

Import application commands through `services.commands`. Object lifecycle,
preview and rename workflows live in `object_commands`. Relationship mutations
live in `relationship_commands`, and service credential linking lives in
`credential_commands`. Reuse the authority, revision, idempotency and audit
helpers in `command_support`. Keep transaction ownership with the caller.

## Browser edits and retries

Clearing the summary, platform, a hardware field or a service information
field removes that value. A partial edit that omits the control leaves its
value alone, even when it updates a sibling field.
If a saved platform is not in the overview's list of choices, the editor
displays it without submitting it. Select a listed platform to replace it
or the blank option to clear it.

An untouched blank finding does not count as research data. Filling in any
part of the row subjects it to the usual finding and citation rules.
If validation fails after you remove the last Project source or Runbook
step, the correction form keeps the list empty. Opening the editor afresh
still shows the saved rows until you submit a valid edit.

Project, Runbook and Decision text lists use one nonblank line per entry
when edited. Leaving the displayed text unchanged preserves the original
entries, including embedded line breaks, order and duplicates. This also
applies to scope lists in the Project workspace.

Device and Decision editors bind form controls in `ui.object_forms`.
These adapters prepare data and retry values only. They do not authorize or
persist a change. The object update route passes the original revision to
the same catalog command and keeps it on rejected drafts. The Runbook,
Decision and Project editors, including the Project workspace, also keep
the submitted visible-link confirmation when you correct a validation error.
They never issue a fresh confirmation for a draft. If the revision or visible
links have changed, reload the object and reconcile the edit before saving.

An access method's **Remove on save** selection stays with its saved row
when another removal is blocked. Correct the blocked selection before
resubmitting. A concurrent change to the list invalidates the retry.

Network and installed-software editors keep the submitted revision with the
rows returned for correction. The credential-reference metadata editor
restores the saved, editable metadata after invalid JSON. It never includes
protected reference content in the metadata field or echoes the rejected
document. In all three editors the form keeps its original revision even
when the response ETag describes a newer object. If another writer saved
in the meantime, the corrected submission returns 412. Reload the object
and reconcile the changes before trying again.
