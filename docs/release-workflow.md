# Atomic Container Release Workflow

This is the **instance deployment** workflow. Publishing a product version,
Git tag or GitHub release is a separate process described in
[Versioning and software releases](versioning.md); it never invokes this
controller automatically. The commands below describe
[0.3.0 in development](../CHANGELOG.md#unreleased), not a published release.

`blockwart-release` is the packaged host-side release controller for one
containerized, PostgreSQL-backed Blockwart service. It is host-neutral: the
operator supplies absolute host paths and a local Docker or Podman runtime in
a version-1 JSON specification. It does not provision a VM, network, TLS,
proxy, credentials, grants, schedules, or client/agent configuration.

Dry-run is the default. These commands are equivalent and make no filesystem,
database, image, container, or pointer change:

```bash
blockwart-release --spec /etc/blockwart/release-v1.json
blockwart-release plan --spec /etc/blockwart/release-v1.json
blockwart-release release --spec /etc/blockwart/release-v1.json
```

**Before applying:** check the [runtime layout](#check-the-runtime-layout-before-scheduling-a-release).
Never use `--expect-current none` for an existing Safe overlay, even if it is
stopped or the controller reports no current release.

A real release requires both the mutation flag and an explicit compare-and-set
expectation for the managed current release:

```bash
blockwart-release release \
  --spec /etc/blockwart/release-v1.json \
  --apply \
  --expect-current none

blockwart-release release \
  --spec /etc/blockwart/release-v1.json \
  --apply \
  --expect-current aaaaaaaaaaaa-bbbbbbbbbbbb
```

Use `none` only for the first managed installation. A later mismatch is
`stale_current_pointer` and fails before image build, backup, or service
mutation. `status` is read-only:

```bash
blockwart-release status --spec /etc/blockwart/release-v1.json
```

JSON is the default output. `--format summary` is an explicit human-readable
alternative. Exit codes are stable: `0` planned/succeeded, `1` failed before a
completed rollback, `2` invalid CLI use, `3` release failed and verified
rollback succeeded, and `4` rollback itself failed closed. Version-1 JSON
Schemas are installed with the CLI:

```bash
blockwart-release --print-schema spec
blockwart-release --print-schema manifest
blockwart-release --print-schema report
blockwart-release --print-schema pointer
blockwart-release --print-schema status
blockwart-release --print-schema error
```

The complete generic example is
[`examples/release/spec-v1.json`](../examples/release/spec-v1.json). Unknown
fields and versions are rejected. Replace example paths and the source commit
for your instance. `expected_schema_revision` is also release-specific: it must
match the selected artifact's packaged Alembic head, not the schema of your
currently running database. From a clean checkout of the selected commit with
its dependencies installed, inspect it without migrating a database:

```bash
PYTHONPATH=src python -c 'from alembic.script import ScriptDirectory; from blockwart.db.migrations import build_alembic_config; print(ScriptDirectory.from_config(build_alembic_config("postgresql+psycopg2:///packaged_schema")).get_current_head())'
```

The example's `20261223_0034` is the head at this documentation revision, not a
permanent default. A packaged mismatch fails with `packaged_schema_mismatch`.

The printed spec schema and the parser both require exactly 40 lowercase
hexadecimal characters for `source.commit`. Source verification also rejects
ambiguous SHA-shaped refs, missing objects, non-commit objects and commits
unreachable from every ref. The repository must be at that exact `HEAD` with
a clean index and worktree. Verification disables optional Git writes, so
checking staged, unstaged and untracked changes does not refresh the index.
Source evidence is checked again after image resolution so a concurrent ref
or tree change cannot reach backup or cutover.
Build mode never passes the host checkout to Docker/Podman. It materializes a
temporary archive of the accepted commit, rejects archive links, devices, and
traversal, and builds with the container file from that tracked-tree context.
Ignored or untracked `.env`, dump, credential, and other private host files
therefore cannot enter an image even when `.dockerignore` does not name them.

## Check the runtime layout before scheduling a release

The version-1 controller manages its own single-service layout, not arbitrary
Compose stacks. Compare the deployment definition with the release spec first:

- The managed service uses exactly one writable data bind, the configured
  loopback port, `unless-stopped`, the image environment plus the specified
  overrides and Docker `default` or Podman `bridge` networking.
- The [Safe overlay](../compose.safe.yaml) adds a read-only `/safe-control`
  mount, broker settings and access to an internal Safe network alongside
  the Compose default network. The controller cannot recreate that layout
  or coordinate the separate backend. A Compose project network is not
  automatically the runtime's default network, even without the overlay.

A successful dry-run **does not inspect the current container layout**.
Do not start an apply to probe compatibility. During apply, a mismatched
managed container fails at `current_pointer_verified` with
`current_runtime_layout_drift` before backup or cutover. Without a managed
pointer, the controller checks **only the exact** `service.container_name`.
A container found under that name causes `unmanaged_service_state`. Only
confirmed absence permits a first installation. Inspection timeouts, daemon
errors and incomplete identities stop the gate before build or backup. A Compose
name such as `project-blockwart-1` instead of `blockwart` can go undetected,
including when the stack has been stopped or removed for maintenance.
In that case `--expect-current none` can pass this gate and proceed to backup
and cutover without recreating the overlay. Absence of a refusal is **not**
proof of compatibility.

Neither error identifies the Safe by itself. Stop and compare the actual
mounts, network mode and service settings locally without publishing values.
For an overlay, keep isolation intact and use a separately reviewed
[Safe upgrade and recovery procedure](credential-safe-operations.md#existing-instance-configuration-and-rollback)
for the entire stack. Do not remove mounts or relax validation to force a match.

### Changing a managed environment

Keep the effective settings in `service.environment_file` stable **between
releases**, not just during a run. The pointer digest includes every parsed
override, with `BLOCKWART_BUILD_REVISION` set by the controller. Even a
password change in the database URL or a poller toggle can cause
`current_runtime_layout_drift` before backup. Recreating the container with
the new values does not update the pointer.

Version 1 has **no in-place configuration change or adoption command**.
Do not edit pointers, discard release state or use `--expect-current none`
to bypass the check. An existing pointer causes `stale_current_pointer`;
a fresh state root with the same container still present causes
`unmanaged_service_state`.

- If only the file changed accidentally, restore the verified settings from
  protected configuration **only if still valid and approved**. Compare them
  privately with the running layout and check the current release ID with
  `status` before retrying. Never reinstate a revoked credential.
- For an intentional change, plan a separate replacement in a maintenance
  window. Pause writers, preserve the original installation and
  [verify an independent backup and restore](deployment.md#backup-and-forward-recovery).
  Rehearse the new settings in isolation. For a new managed installation,
  use a separate prepared copy of the catalog, separate data, state and
  backup directories, a free port and an unused container name. Follow the
  [first-install requirements](#backup-and-candidate-gates); there is
  **no managed predecessor** for automatic service rollback.
  Verify readiness, integrity and the recovery plan before switching traffic.
  The controller does not perform that migration or traffic switch.

## Host layout and trust boundary

The repository, release state root, backup root, and live data directory must
be absolute, disjoint, symlink-free paths. Existing state, backup, data and
the mandatory environment file must be owned by the invoking user and not
group/world writable. Keep the environment file outside all mounts and the
repository, preferably mode `0600`. The data bind is not PGDATA and is not
part of database recovery. The service is always published on explicit
IPv4 loopback using `127.0.0.1:HOST_PORT:8000`. The host port is configurable
(1–65535); the container port must match the application listener on 8000.
TLS and the trusted reverse proxy remain outside this tool.

When the configured backup root is absent, apply creates that single directory
as the invoking user with mode `0750`, durably records the parent update, and
validates it before creating an attempt directory. Missing parents, symlinks,
foreign ownership, and group/world-writable roots fail closed; caller umask
cannot make a newly created root more permissive.

The release state root contains only non-secret release evidence:

```text
STATE_ROOT/
  lock
  pointers.json
  history.jsonl
  image-tags.json
  releases/RELEASE_ID/
    manifest.json
    manifest.sha256
    artifacts/{build,contract,source}.json
  releases/.deleting-<uuid>/  # only while bundle deletion is pending
  reports/
```

`pointers.json` holds `current` and `previous` together, so the pair is one
atomic, durable replacement rather than two independently updated links. Each
pointer binds the release id, generation, source SHA, image content digest,
manifest digest, packaged schema revision, and an opaque digest of the
persistent runtime layout. Before a new release, the controller verifies the
complete current bundle and every artifact digest, the exact local rollback
image and its embedded `BLOCKWART_BUILD_REVISION`, the running container image,
and daemon-reported runtime layout. The inspected bind mounts and read/write
mode, published address/ports, restart policy, network mode, and effective
environment are compared to the image plus configured service overrides. Only
an opaque digest is persisted; environment values and paths are never emitted.
A same-name, same-image container with different wiring fails before backup.
Missing evidence, a stopped/missing managed
service, or drift fails before backup or cutover. The controller normalizes
bare 64-character lowercase hexadecimal image IDs from runtime inspection
to `sha256:<id>`. Specs, pointers and manifests still require prefixed digests;
a short ID is never expanded.

Bundles are staged in the release store, fsynced, renamed atomically, and
replayed only when all immutable bytes match. On failure before publication,
the controller attempts to remove only its own incomplete staging directory
so the release can be retried. Pre-existing staging blocks publication with
`bundle_staging_exists` and is preserved for inspection.

Retrying a release that already has a bundle but is not current verifies the
bundle and reuses the recorded image by digest. In build mode, a missing
image is rebuilt under a temporary tag. Only an exact digest and embedded
build revision match can restore a missing release tag. A different rebuild
or a conflicting release tag stops the retry before backup or cutover; the
existing evidence and release tag are left intact. Existing-image mode never
builds. Unlike replay of the current release, a retry still takes a fresh
backup and repeats rehearsal and target verification.

Canonical JSON uses sorted
keys, compact separators, UTF-8, and no non-finite numbers. A manifest binds
the exact source commit/tree, immutable image digest and build revision,
container build metadata, expected and packaged Alembic head, host-neutral
contract digest, and the SHA-256 of every artifact. Host paths, bind addresses,
environment-file locations/values, database content, endpoints, credentials,
and hook commands are not copied into the bundle or manifest.

The configured retention is bounded to `2..100`. Successful housekeeping
keeps the newest managed bundles/backups plus every bundle named by both the
committed and pre-transaction current/previous pairs until completion evidence
is durable. Thus a late report failure can restore two pointers that still
name complete bundles. Housekeeping never deletes the current invocation's
backup. Unrelated content in the backup root is never considered managed.
A rollback failure does not run retention, so its backup, failed database,
bundle, and report remain for diagnosis. Retention trouble is a recorded
`retention_incomplete` diagnostic and never invalidates an otherwise verified
cutover.

The controller records verified rollback pins and, before pruning a bundle,
its managed build tag in `image-tags.json` under the release lock. It atomically
renames obsolete bundles to a reserved `.deleting-<uuid>` directory before
unlinking files. Housekeeping resumes interrupted deletions there without
treating partial contents as published evidence.

The controller captures a temporary `retry-<uuid>` build tag's digest before
checking its revision. If cleanup cannot inspect or remove that binding, the
controller records the original digest, runtime and reference in the same
registry without replacing the release error. It never removes a temporary
tag without a matching observed digest. A successful cutover retries unfinished
cleanup even if the bundle is gone or the configured repository changed.
Only recorded references in the same
runtime still pointing to the recorded digest are removed. A tag reassigned
to another image, a spec's pre-existing image, and older rollback tags with
no ownership record are not inferred from the current repository or deleted.

## Backup and candidate gates

This is **not** an installer or a conversion tool. Prepare a dedicated
PostgreSQL graph catalog first; use the offline `blockwart-db migrate-graph`
route for a legacy catalog. Do not reuse SQLite pointers, database files or
images as PostgreSQL rollback targets. Keep the old source and verified
backup intact. Start a new release state root for the first managed PostgreSQL
service. Remove `service.database_filename` from the spec and set
`service.environment_file` to a protected file with one literal, unquoted
`BLOCKWART_DATABASE_URL` entry. For example (illustrative endpoint only):

```text
BLOCKWART_DATABASE_URL=postgresql+psycopg2://catalog_owner@database.example.invalid:5432/blockwart?sslmode=verify-full
```

Use an explicit host and database accessible as the same owner from both
the release host and the service container. Do not use loopback to mean two
different servers. Supported query parameters are host, port and the
libpq TLS options `sslmode`, `sslcert`, `sslkey`, `sslrootcert`, `sslcrl`.
Paths must resolve in both environments. Keep routing stable for the entire
invocation and the [managed environment](#changing-a-managed-environment)
stable across releases. The controller checks for graph tables and
database ownership before backup. The database must be dedicated to Blockwart:
only the standard public application schema, no extra extensions or large
objects. Use a non-superuser owner. Keep global roles and their credentials
separately backed up; a database archive does not create cluster roles.

Run the controller as a **non-root** user with a trusted PostgreSQL toolchain
on PATH: `pg_dump`, `pg_restore` (including `--restrict-key` support),
`psql`, `initdb` and its sibling `postgres`. Use matching patched PostgreSQL
17 tools and server. Provide enough private temporary space for a disposable
cluster and uncompressed SQL. Use a short local temporary path accessible to
the container daemon for the socket bind. Never put the live data directory
or release credentials in the container image.

The host takes a consistent custom-format `pg_dump` archive in
`pre-release.dump`. The read-only archive and canonical receipt (mode `0400`)
bind release/source, filename, SHA-256, size, creation time and a logical
snapshot digest. Before use the controller rechecks permissions, receipt and
archive digests and reads the full archive through `pg_restore`. For comparing
two dumps only, the digest covers restored SQL with a fixed comparison-only
restriction key, excluding variable archive timestamps. This stream is
never executed. The file digest always refers to the actual archived bytes.

Candidate migration never mounts the live data directory or the live database
socket. The controller initializes a disposable socket-only PostgreSQL cluster,
restores the archive in one transaction as a non-superuser owner (no source
ownership or grants), and exposes only its socket via a read-only bind. The
candidate receives the configured environment with the database URL replaced
beforehand, a private data mount, no published port and `--network none`.
The ordered, bounded gates on the exact image digest are:

1. `blockwart-db upgrade` on the restored copy;
2. packaged Alembic head equals the specification;
3. `blockwart-db check`;
4. `blockwart-db integrity` for catalog/relationship integrity;
5. Blockwart's internal `/api/health/ready` contract; and
6. the OCI container healthcheck.

The daemon-reported candidate mount, environment, restart policy, network mode,
and absence of published ports are verified before readiness. Each migration,
schema, and database-check container has a deterministic release-scoped name;
after success, failure, or client timeout the controller force-removes that
exact name and never enumerates or cleans unrelated containers.

Readiness and container health are different gates. A readiness success can
arrive before Docker/Podman records its next health probe. A `healthy` value is
therefore accepted only when the newest probe has exit code zero and ended
strictly after readiness was observed. A stale, failed or incomplete probe is
polled until the health timeout. This applies to rehearsal, cutover and rollback.

## Target compatibility and explicit upgrade

A successful rehearsal upgrades **only the restored copy**. A graph from an earlier
development build and one with research links can both report `20261223_0034`. Neither the
image revision, `blockwart-db check` nor readiness proves that the target
supports links.

On a new apply, after candidate cleanup and **before stopping the managed
service**, the `target_capabilities` gate opens the database named by
`service.environment_file` (the same URL used for backup). It checks the
actual revision and, on the application search path, the presence and layout
of `project_research_links` using the upgrade's layout check. The probe runs
in a PostgreSQL read-only transaction under the command timeout. A dry run
only **plans** this gate. Neither path installs anything on the target.

A failed gate leaves the current service and pointers alone; no automatic
rollback runs because cutover has not started. Keep the report and archive.

- `target_research_links_upgrade_required`: for a graph from an earlier build, pause
  writers, take and verify an independent full backup and rehearse on an
  isolated restoration. Follow [the graph upgrade instructions](graph-migration.md#upgrading-an-existing-03-graph).
  As schema owner, explicitly point `BLOCKWART_DATABASE_URL` at the intended
  target and run the selected version's **`blockwart-db upgrade`** separately.
  Do not edit the revision marker.
- `target_capabilities_unverified`, `target_capabilities_timeout` or
  `target_schema_mismatch`: verify the connection, owner, search path,
  revision and table layout. Resolve the cause before retrying; do not
  treat an unknown or incompatible schema as permission to install one.

Confirm `SELECT to_regclass('project_research_links') IS NOT NULL;` on the
target, then repeat `release --apply` with the verified current pointer. This
takes a **new** backup and repeats rehearsal and the target check. Keep writers
paused through verification. Release rollback uses the cutover snapshot, not
the independent pre-upgrade backup. After a [generation 1 or 2 to 3 registry
upgrade](graph-upgrade-contract.md), the old image cannot serve that
generation 3 snapshot. To undo the explicit upgrade before writes
resume, restore the latter with the matching application version. After writes
resume, use [forward recovery](deployment.md#backup-and-forward-recovery).

## Cutover and rollback

The current image is pinned under a release-specific rollback tag before
rehearsal. Only after candidate and target checks pass does cutover begin.
It rechecks the full container ID recorded at preflight (or confirmed absence).
A changed ID, even on the same image, aborts cutover. Stop and removal use
the verified ID, not the reusable name. After confirming the name is free,
the controller takes and verifies a final PostgreSQL archive (`cutover.dump`). Its logical
digest, not its timestamp-dependent archive SHA-256, must match
the snapshot proved by the candidate. A concurrent write between candidate
proof and service stop produces `stale_live_database`; rollback uses the final
snapshot, so that write is preserved, and the operator can retry in a quiet
window. Only an unchanged database proceeds to start the exact candidate
digest against the live PostgreSQL catalog,
and repeats readiness, fresh container health, schema, and relationship
integrity gates. For both cutover and rollback the controller probes
`http://127.0.0.1:HOST_PORT/api/health/ready` directly from the host and
checks the expected schema and build revisions. Only the unpublished
candidate uses an in-container readiness probe.

Cutover and rollback capture the full ID returned by `create` and use it to
`start` the service within the same timeout budget. This lets rollback identify
the instance even if the start fails or times out after creation. Start,
readiness and health results received at or after their deadlines cannot
authorize success. Readiness and health each use their own monotonic budget:
each probe and sleep is capped at the remaining time, and polling stops
at expiry even if the configured interval is longer than the timeout.
If the new instance was renamed, containment can still stop and remove its
confirmed ID. A name conflict blocks database restoration.
A different occupant is never adopted for removal. After hooks, the published
instance must still be running with that ID, the resolved image and the expected
layout before success is recorded. If rollback cannot verify the stopped state,
database restoration does not proceed. Failed containment checks are reported
as unverified (`service_contained: false`), not as successful removal.

Every command, poll, stop, start, cutover, rollback, and hook
has a finite configured timeout.

Stopping the managed service is the point of no return. Any timeout or failure
from that point through hooks or pointer/history commit automatically:

1. stops/removes the failed candidate container;
2. re-verifies the exact pre-release backup;
3. rehearses restoration into a fresh private PostgreSQL server;
4. saves the failed catalog as read-only `failed.dump` and replays the
   verified archive with ownership and grants into the **stopped** catalog,
   replacing the public schema and its contents in one database transaction;
5. re-dumps committed data and checks table contents and sequence values
   against the backup before starting the exact previous image digest; and
6. verifies its daemon-reported runtime layout, rollback readiness, a fresh
   health probe, packaged schema, and relationship integrity before restoring
   the pointer pair.

**Use an exclusive maintenance window.** Stop all other clients and prevent
reconnections; keep external writes blocked until verification completes.
The controller checks for other client sessions but does not control incoming
traffic. Never use a shared database: rollback drops the application schema
with dependent objects and recreates it. The database itself, its identity,
database grants and role settings are retained. SQL errors abort the transaction.
If staging fails, the original remains in place. If the controller is
interrupted or loses contact around commit, keep writers stopped and inspect
the actual catalog, service and pointer pair before resuming. Verify archive
checksums against retained receipts and restore into a fresh isolated database
for inspection, not over the running service. Check the matching image's
`blockwart-db check` and `blockwart-db integrity` before resuming. Preserve the
failed archive and any interrupted attempt evidence; use a new attempt rather
than overwriting evidence. On abrupt host termination also check for abandoned
private rehearsal processes and temporary directories before cleanup.

Rollback never invokes Alembic downgrade. If no managed predecessor exists,
the database is restored and the service stays stopped rather than selecting
an image by guess. A rollback failure returns exit `4`, keeps all evidence,
and reports both the original and rollback errors. If the restored service
fails runtime-layout, readiness, health, schema, or integrity verification, the
controller attempts to stop and force-remove that exact container. Check
`rollback.service_contained`: if containment fails or cannot be verified,
`rollback.containment_error` records a separate failure. The original and
rollback errors and exit code `4` still apply.

`rollback.failed_database_preserved` means this attempt completed and synced
`failed.dump`. It can be true even with `database_restored: false` if replay
or the subsequent data comparison failed. A pre-existing file or an
incomplete archive is not proof of preservation.

If rollback fails, `pointers.current` and `pointers.previous` describe the
pair read under the release lock, not the intended rollback target. For
example, after a failed completion-report write and failed predecessor
restart, the new release can still be current. If the pair cannot be read,
both summaries are null and diagnostics include `pointer_state_unknown`.
Do not interpret that diagnostic as an empty installation or a successful
restoration. Inspect the durable state before recovery.

## Reports and hooks

Plans, completion reports, and failure reports use canonical version-1 JSON.
They contain source/image/manifest/artifact digests, expected and packaged
schema, ordered gate results, pointer summaries, backup evidence, outcome,
rollback evidence, hook results, and stable redacted diagnostics. They never
contain command stdout/stderr, host paths, environment values, SQL/database
content, private endpoints, credentials, or exception text.

Hooks are optional and run only after the new service passes every cutover
gate. Each hook is an explicit absolute executable plus at most 31 literal
arguments and a bounded timeout; no shell is involved. Credential-shaped
arguments are rejected. In addition to a fixed non-secret `PATH`/locale, a
hook receives only:

- `BLOCKWART_RELEASE_ID`
- `BLOCKWART_RELEASE_SOURCE_COMMIT`
- `BLOCKWART_RELEASE_IMAGE_DIGEST`
- `BLOCKWART_RELEASE_MANIFEST_DIGEST`
- `BLOCKWART_RELEASE_SCHEMA_REVISION`
- `BLOCKWART_RELEASE_OUTCOME`

Hooks are verification/reporting contracts only. They must not deploy,
rewrite proxy/TLS/network policy, rotate credentials, mutate Blockwart grants
or catalog data, or rewrite an external client, Gateway, MCP, or agent
configuration. A timeout or nonzero exit triggers the same automatic rollback.
