# Installation and operation

Blockwart is prepared for controlled deployment, but this repository does not deploy or register a
persistent service by itself.

For a first local evaluation, start with [First useful catalog](quickstart.md):
checkout, prerequisites, a four-object demo, executable local HTTPS and a browser
tour. This reference covers operating decisions, existing databases and upgrades.
The [README](../README.md#is-it-for-you) states the product boundaries.

## Deployment decisions

Before a real deployment, decide and document:

- target host or container
- localhost bind port and reverse-proxy address
- backup location and retention
- HTTPS certificate source, HSTS policy, and exact trusted-proxy network
- fully covering Owner anchors already bootstrapped in the mounted database
- whether agents reach Blockwart through REST, MCP, or both
- credential reference name for runtime configuration

Do not bind Blockwart to LAN or public networks until those decisions are made.

All pages use the same `app.css` URL with a content version computed at process
startup. Restart the application with the new package after an upgrade and
ensure any proxy cache includes the query string in its cache key.

## Local Package Run

Obtain the source first with `git clone https://github.com/reisball/blockwart.git`
and `cd blockwart`. For production, select a published tag from
[Releases](https://github.com/reisball/blockwart/releases) and use its matching
docs; `main` can contain unreleased work. Commands below run from the checkout root.
Install the package (Python 3.12+, including venv support):

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --constraint requirements/runtime.txt .
```

Initialize a database, bootstrap the first identity, and import the pilot seed
with that identity as the explicit first Owner of every seeded object. Supply the
password through a TTY or `--password-stdin`:

```bash
BLOCKWART_DATABASE_URL=sqlite:////tmp/blockwart.sqlite3 blockwart-db upgrade
BLOCKWART_DATABASE_URL=sqlite:////tmp/blockwart.sqlite3 \
  blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" --catalog-owner
BLOCKWART_DATABASE_URL=sqlite:////tmp/blockwart.sqlite3 \
  blockwart-seed --seed seeds/pilot_objects.yaml --owner-login example-owner
```

A seed or Markdown import never creates an ownerless object: without a valid
active `--owner-login` it fails before writing anything. For a catalog that
already contains objects, bootstrap Owner anchors instead: repeat `--object-id`
for every disconnected canonical component:

```bash
BLOCKWART_DATABASE_URL=sqlite:////tmp/blockwart.sqlite3 \
  blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" \
  --object-id COMPONENT_ROOT_ID --scope subtree --catalog-owner
```

`blockwart-db owners` is a read-only report of legacy objects that no active
Owner grant reaches. Repair them before the first start with the protected
`blockwart-db adopt-owners` sequence in
[Legacy Upgrade: Adopt Ownerless Objects Before Start](#legacy-upgrade-adopt-ownerless-objects-before-start),
or later through the online audited adoption flow described in `auth-rbac.md`.

`bootstrap-owner` makes that protected first human a platform admin while
scoped catalog access still comes only from the listed Owner anchors.
`--catalog-owner` additionally assigns the independent global catalog-owner
role in the same transaction; without it, startup and readiness fail with
`catalog_owner_missing`. For an existing database upgraded from an earlier
release, explicitly run `blockwart-auth promote-admin --login example-owner` and
`blockwart-auth bootstrap-catalog-owner --login example-owner`; migrations `0012`,
`0015`, and `0019` never guess an admin, catalog-owner, or catalog-viewer
identity.

The packaged `blockwart-start` launcher runs migration/readiness checks and
then binds **`0.0.0.0:8000`**, not just localhost. It has no `--host` option.
Use it only inside the loopback-published container below or an explicitly
approved network boundary.

For a loopback-only package run, keep the migration and readiness gates before
starting Uvicorn (all commands below use the same database URL):

```bash
export BLOCKWART_DATABASE_URL=sqlite:////tmp/blockwart.sqlite3
blockwart-db upgrade &&
  blockwart-db check &&
  python -c 'from blockwart.config import get_settings; from blockwart.db.readiness import check_database_readiness; check_database_readiness(get_settings())' &&
  python -m uvicorn blockwart.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Direct HTTP remains useful for local health probes, but browsers will not send Blockwart's
unconditionally `Secure` identity cookies over it. Browser use therefore requires the HTTPS
reverse-proxy contract below.

## Container Example

The example compose file binds only to localhost:

```bash
BLOCKWART_BUILD_REVISION="$(git rev-parse HEAD)" \
  docker compose -f compose.example.yaml build
docker compose -f compose.example.yaml run --rm blockwart \
  blockwart-db upgrade
docker compose -f compose.example.yaml run --rm blockwart \
  blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" --catalog-owner
docker compose -f compose.example.yaml run --rm blockwart \
  blockwart-seed --seed seeds/pilot_objects.yaml --owner-login example-owner
docker compose -f compose.example.yaml up
```

This is an example only. It binds the published port to `127.0.0.1` and does not set up TLS,
backups, monitoring, or service registration.
For the optional internal OpenBao backend, see [credential-safe setup and operation](credential-safe.md).

The image command is `blockwart-start`. It runs the packaged Alembic upgrade against the effective
`BLOCKWART_DATABASE_URL`, verifies the packaged head, full active effective Owner coverage, and an
active global catalog owner, and only then replaces itself with Uvicorn with Uvicorn's implicit
proxy-header processing disabled. Migration errors use the redacted
`startup_error=database_migration_failed`; authorization-invariant failures use
`startup_error=owner_catalog_empty`, `startup_error=owner_coverage_incomplete`, or
`startup_error=catalog_owner_missing`. The last code means the catalog is fully owned but no
active global catalog owner has been selected yet; see `auth-rbac.md` for the explicit
`--catalog-owner` bootstrap choice and the `bootstrap-catalog-owner` recovery command. Nothing
promotes an existing principal automatically.

Revision `20260822_0019` only expands the catalog-role constraint for the
explicit `catalog_viewer` value. It creates no role and no grant. Before a
downgrade to `20260818_0018`, remove every viewer role through the protected
catalog-role UI/REST lifecycle; downgrade fails closed otherwise. SQLite
recreates the existing platform-admin and catalog-owner invariant triggers and
counters during its table rebuild, while PostgreSQL retains those owner-specific
objects unchanged. Back up and test the upgrade/downgrade against the normal
restored candidate before changing traffic.

Revision `20260909_0022` likewise only expands the object-grant role constraint
for the new narrow `renamer` value. It writes no grant and rewrites no existing
row: the `rename` permission that `editor`, `owner`, and `catalog_owner` gain is
derived from the role each grant already stores, so existing assignments keep
working without a data migration. Before a downgrade to `20260825_0021`, revoke
every `renamer` grant; downgrade fails closed otherwise. `object_grants` carries
no trigger, so the SQLite table rebuild restores its constraints and indexes
only.

Revision `20260909_0023` again only expands the catalog-role constraint, for the
new narrow `project_creator` value. It assigns no role and changes no existing
`catalog_owner` or `catalog_viewer` row. The role carries no catalog-wide object
permission and no last-active-holder invariant, so no counter row or trigger is
added for it; SQLite recreates the existing platform-admin and catalog-owner
guards and counters during its table rebuild, and PostgreSQL retains them
unchanged. Before a downgrade to `20260909_0022`, remove every
`project_creator` role through the protected catalog-role UI/REST lifecycle;
downgrade fails closed otherwise.

Revision `20260925_0024` adds `principals.project_creator` as an independent
boolean capability. Existing `catalog_role = project_creator` rows are backfilled
to true; catalog owner/viewer roles and object grants are untouched. Downgrade
refuses to discard a capability that is not represented by the legacy role.
Assign the capability to agent accounts through the protected admin API/UI
after deployment, then verify each agent can create a root Project and receives
only its own direct Owner/self grant. New-agent onboarding must request the same
capability; this migration does not automatically grant it to human users.

Revision `20260926_0025` again only expands the object-grant role constraint,
for the new narrow `credential_reference_creator` value. It writes no grant and
rewrites no existing row; `owner` and `catalog_owner` gain the
`create_credential_reference` permission from the role they already store, and
no other assignment is widened. After deployment, delegate service-bound
credential-reference creation explicitly by granting
`credential_reference_creator` on each service an agent may record references
for, then verify the agent sees `create_credential_reference` in that service's
capabilities and receives only its own Owner/self grant on a reference it
creates. Before a downgrade to `20260925_0024`, revoke every
`credential_reference_creator` grant; downgrade fails closed otherwise.

The image healthcheck calls `/api/health/ready`. An unhealthy result therefore means the process
may still be alive but must not receive normal traffic.

## Legacy Upgrade: Adopt Ownerless Objects Before Start

A database written by a release before the ownership invariant can contain
catalog objects that no active Owner grant reaches. It upgrades normally, but
readiness and `blockwart-start` keep failing with `owner_coverage_incomplete`,
so the online adoption command is unreachable. `blockwart-db adopt-owners` is the
supported protected repair for exactly that state. It works on the stopped
database directly and leaves readiness unchanged: there is no bypass flag, and
the application starts only once every object is owned.

Run the complete sequence with the new release's package or image:

1. Stop the service and take a verified backup of the database.
2. Upgrade and verify the schema: `blockwart-db upgrade`, then `blockwart-db check`.
3. Inventory: `blockwart-db owners` prints one line per ownerless object and exits
   `1` while any exist.
4. Choose the explicit target: any existing active principal. It needs no catalog
   role. Readiness separately requires an active catalog owner. A database without
   one also selects it once with
   `blockwart-auth bootstrap-catalog-owner --login CATALOG_OWNER_LOGIN`.
5. Preview, which writes nothing:

   ```bash
   blockwart-db adopt-owners \
     --owner-login OWNER_LOGIN \
     --reason "Adopt legacy ownerless objects for the owner-enforcing upgrade"
   ```

   It prints one `owner_adoption_candidate` line per object (ref, ID, kind,
   revision), then `database_adopt_owners_ok ... mode=dry-run` with
   `ownerless=N`, `by_kind={...}`, and a `plan_digest=sha256:...`.
6. Review the exact list, then apply that reviewed plan:

   ```bash
   blockwart-db --apply adopt-owners \
     --owner-login OWNER_LOGIN \
     --reason "Adopt legacy ownerless objects for the owner-enforcing upgrade" \
     --request-id CHANGE-ID \
     --expect-plan-digest sha256:PLAN_DIGEST_FROM_PREVIEW
   ```

   It prints one `owner_adopted` line per object (with the new grant ID and
   old/new revision) and `mode=apply adopted=N remaining=0`.
7. Verify: the same apply command now reports `adopted=0 remaining=0` and writes
   nothing, `blockwart-db owners` exits `0`, and `blockwart-db integrity` passes.
8. Start normally with `blockwart-start` or the container, and require readiness to
   report `authorization=ok`.

With the example compose file, prefix each command with
`docker compose -f compose.example.yaml run --rm blockwart`, for example
`docker compose -f compose.example.yaml run --rm blockwart blockwart-db adopt-owners ...`.
The atomic release workflow never adopts anything: a legacy catalog's candidate
fails its readiness gate and the release stops before cutover. Repair the
stopped database with this sequence first.

The command's rules:

- The target is never inferred. A missing, blank, or malformed login fails with
  `owner_principal_required` or `owner_principal_malformed`; an unknown or
  inactive principal with `owner_principal_inactive`. Any existing active human
  or service-account principal is accepted without a catalog role. The trusted
  operator running this protected CLI is the administrative authority, as the
  catalog owner is for the online command. The target's actual `catalog_role`
  (possibly none) is recorded in the evidence. Hand individual objects to other
  principals after start through ordinary Owner grant management.
- `--reason` is required (`adoption_reason_required`) and must be one printable
  line of at most 500 characters without secret-shaped content
  (`adoption_reason_invalid`). `--request-id` is optional, must match
  `[A-Za-z0-9._-]{1,64}` (`adoption_request_id_invalid`), and is generated and
  printed when absent.
- The plan digest binds the target principal ID and every object's ID, kind, and
  revision. Apply without it fails with `adoption_plan_digest_required`. Apply
  takes SQLite's writer lock, or on PostgreSQL the shared Owner-coverage row
  locks (principals, Owner grants, canonical placements) followed by the object
  rows in ID order, then recomputes the ownerless set. Any difference from the
  reviewed digest, or any concurrent change to a planned object, fails with
  `adoption_plan_drift` and writes nothing; preview again.
- One transaction writes exactly one direct `Owner/self` grant per object through
  the same primitive every creation path uses and advances each object's revision
  (its access ETag). IDs, kinds, labels, data, placement, relationships, and all
  other grants, including inactive historical Owner grants, are unchanged. Any
  failure rolls the whole repair back.
- When nothing is ownerless, apply is a no-op that writes nothing and exits `0`
  with `adopted=0`. Given the same `--request-id`, the rerun output is identical.
- Evidence: one `owner_adopt` audit event per object (actor `protected_cli`,
  channel `cli`, target principal ID and login, reason, request ID, plan digest,
  old/new revision, and the grant), one catalog-level `legacy_owner_adoption`
  audit event (object IDs, grant IDs, counts by kind), and one
  `legacy_owner_adoption` security event carrying the request ID.
- Failures print `database_adopt_owners_error=<code>` and exit `1`. Database and
  schema errors are redacted as `failed`. The database must already be at the
  packaged Alembic head.

## Liveness And Readiness

The health endpoints have separate operational meanings:

- `GET /api/health` and `GET /api/health/live` return `200` when the application process can
  answer HTTP. They deliberately do not touch the database.
- `GET /api/health/ready` returns `200` only when `SELECT 1` succeeds, the current Alembic revision
  exactly matches the packaged head, SQLite has the expected connection settings, every object in
  a nonempty catalog has an active effective Owner, at least one active catalog owner exists, and a
  rolled-back write against the Alembic revision succeeds without changing data. The probe first
  acquires a write lock, changes the revision only inside that transaction, and rolls it back.

Readiness failures return `503` with a stable `error_code`, check statuses, package version, build
revision, and current schema revision where available. The public response never includes database
paths, SQL text, driver exceptions, or credentials. Expected codes are
`database_missing`, `database_unavailable`, `schema_revision_mismatch`,
`sqlite_configuration_invalid`, `database_not_writable`, `owner_catalog_empty`,
`owner_coverage_incomplete`, and `catalog_owner_missing`. Scoped Owner coverage is evaluated
before the catalog-owner gate, so a partially owned catalog still reports the precise
`owner_coverage_incomplete` cause.

Example:

```bash
curl -fsS http://127.0.0.1:8000/api/health/live
curl -fsS http://127.0.0.1:8000/api/health/ready
```

These endpoints are Blockwart's own deployment probes, not catalog service
observations. The separate opt-in, allowlisted service-check contract is
documented in [Service monitoring](service-monitoring.md). Alerting, dashboards,
and external service registration remain deployment concerns.

The default SQLite lock wait is five seconds. The image's HTTP probe waits seven seconds and
Docker allows eight seconds for the complete healthcheck, so readiness can return its stable
`200`/`503` result before either client deadline expires.

## HTTPS Reverse Proxy Contract

For an executable **same-machine evaluation** example, see the
[local Caddy setup](quickstart.md#2-start-local-https) and its
[Caddyfile](../examples/quickstart/Caddyfile). Its local CA and port 8443 are not
a production public-domain certificate or HSTS policy.

Production compose publishes Blockwart only on `127.0.0.1:8000`. The approved reverse proxy is
the sole network entry point: it terminates HTTPS with a validated certificate, forwards to that
loopback address, and adds an HSTS response such as
`Strict-Transport-Security: max-age=31536000; includeSubDomains` only after the HTTPS domain and
subdomains are verified. Blockwart identity, login-challenge, CSRF, and cookie-clearing responses
always carry `Secure`; there is no configuration downgrade for direct HTTP browser sessions.

Blockwart does not infer trust from `Forwarded`, `X-Forwarded-Proto`, or arbitrary
`X-Forwarded-*` headers. Browser login challenges, password attempts, and service-token failures
share the same source policy for rate limiting. By default, only the direct transport peer counts.
Blockwart uses `X-Forwarded-For` only when that peer belongs to `BLOCKWART_AUTH_TRUSTED_PROXY_CIDRS`
and exactly one header field contains exactly one valid IP address. The trusted proxy must
overwrite, never append, `X-Forwarded-For`. Configure the smallest exact proxy IP/CIDR set;
duplicate, malformed, or chained values are ignored in favor of the direct peer. A missing or
invalid peer maps to `unknown`. The packaged launcher disables Uvicorn's
own proxy-header rewriting so this explicit Blockwart allowlist is the sole source-attribution
policy.

## Authorization Rollout Checklist

Perform the authorization transition against a restored candidate before changing live traffic:

1. Inventory and remove the retired `BLOCKWART_ADMIN_TOKEN`,
   `BLOCKWART_ADMIN_SESSION_TTL_SECONDS`, `BLOCKWART_ADMIN_COOKIE_SECURE`, and
   `BLOCKWART_AUTH_COOKIE_SECURE` settings from the deployment environment and secret injection.
2. Upgrade the candidate, inventory every disconnected catalog component privately, and run one
   atomic `bootstrap-owner` invocation with all required anchors and the explicit `--catalog-owner`
   choice, or select the existing owner once with `bootstrap-catalog-owner` and repair any legacy
   ownerless objects with the `blockwart-db adopt-owners` sequence above. Require readiness to
   report `authorization=ok` without exposing object identifiers.
3. Verify the public HTTPS certificate, HSTS response, localhost-only application bind, and
   `Secure`, `HttpOnly`, and `SameSite=Strict` attributes on identity responses.
4. Prove `/admin`, `/admin/unlock`, and `/admin/lock` are absent, schema HTTP POST is rejected, and
   a stale `blockwart_admin_session` cookie grants no access.
5. Run the approved anonymous, Viewer, Editor, and Owner role matrix through UI, API, and MCP;
   correlate the resulting safe responses, security events, and object audits by request ID.

Do not manufacture automatic grants to make a failed candidate ready. Correct the explicit anchor
set while the service is stopped, repeat the candidate proof, and preserve the failed copy for
diagnosis.

## Service-Token Limiter Incident And Recovery

Service-token failures return one uniform `401`; clients cannot use the response to distinguish a
missing, malformed, expired, revoked, unknown, or limited credential. The protected security-event
store emits at most one aggregate event for each global, source, or token-fingerprint bucket in a
window. Events contain only dimension, bounded count, channel, and correlation context. Bucket keys
are one-way digests, so neither the submitted token nor the raw network source is available there.
If the bounded bucket table must reclaim a still-active bucket, Blockwart saturates the global
window first. Authentication therefore fails closed until the next window instead of losing a
source or fingerprint threshold.

For an authentication-denial incident:

1. Preserve application/proxy logs and the database backup, then correlate only allowlisted request
   IDs and aggregate dimensions. Never add Authorization headers, cookies, token values, request
   bodies, SQL parameters, or exception tracebacks to diagnostics.
2. Confirm the direct peer and exact `BLOCKWART_AUTH_TRUSTED_PROXY_CIDRS` setting. A malformed,
   duplicate, chained, or untrusted forwarded address is intentionally ignored; the proxy must
   overwrite rather than append the field. Do not widen the allowlist to silence an event.
3. Check for expired/revoked credentials and expected client retry behavior. Rotate or revoke a
   suspected service token through `blockwart-auth`, update the protected runtime token file, and
   repeat the cross-channel authorization proof.
4. Let fixed-window buckets expire and bounded pruning remove them. Do not truncate the live table
   or raise thresholds during an active incident. Any deliberate threshold change is a reviewed
   configuration rollout followed by load and denial tests.
5. Treat sustained `503` responses or SQLite lock failures as an availability incident, not an
   authentication hint. Remove traffic, preserve evidence, verify database integrity and lock
   ownership, and use the matching verified backup/image recovery procedure below when needed.

## SQLite Migration And Rollback

Treat application code and its database revision as one release. Before updating the live image:

For a containerized self-hosted installation, the packaged
[`blockwart-release`](release-workflow.md) controller implements this proof as
a dry-run-first, single-writer state machine. It creates the SQLite online
backup, migrates and checks only a restored candidate copy, separates internal
readiness from fresh container health, and automatically restores the exact
previous image/backup pair after any post-stop failure. It never uses database
downgrade. The manual steps below remain the underlying recovery contract and
apply to installations that have not adopted the managed release state.

Revision `0013` deliberately keeps legacy Network rows without `data.network.category` readable
while rejecting every write to them. It does not classify or mutate those rows. Do not deploy that
transitional revision to production until the separately reviewed Network classification dry run,
mapping/apply plan, backup, and production acceptance are complete.

Revision `0014` creates the append-only object-comment timeline, migrates each
string `data.comment` losslessly as legacy plain text, and removes the old key.
Before rollout, inspect a restored candidate for invalid/non-string legacy
values, record object/comment/audit counts, and verify that object revisions
advance once while `updated_at` and audit counts remain unchanged. All existing
catalog rows also receive a unique internal instance ID; all existing service
tokens become `api` audience. Once any timeline row exists, downgrade
is intentionally refused; rollback requires the paired pre-`0014` backup and
matching image. See `object-comments.md`.

Revision `0016` is additive: it creates the normalized source snapshot, entry,
and many-to-many mapping tables and does not rewrite existing catalog objects,
provenance, relationships, grants, comments, or principals. After upgrading a
restored candidate, run the Markdown collector with `--record-coverage`, review
its digest and state counts, then query `/api/v1/source-coverage` using both an
ordinary service account and the explicit platform-admin `scope=all` view. The
collector is the only workspace filesystem trust boundary; application HTTP
and MCP workers need no OpenClaw workspace mount. The same `0015` -> `0016`
upgrade and `0016` -> `0015` downgrade contract applies to SQLite and
PostgreSQL: downgrade removes only the three source-coverage tables. The entry
and mapping integer keys retain native auto-increment/sequence behavior, while
the composite entry/snapshot foreign key prevents mappings from crossing
snapshot boundaries.

Revision `0017` is additive: it creates provider-neutral service-observation
and database-lease tables and does not rewrite catalog JSON or another existing
row. Absent monitoring configuration is disabled, the process poller is
disabled by default, and the target-network allowlist is empty. An upgrade
therefore performs no DNS or probe and leaves existing services byte-for-byte
unchanged. Prove a restored candidate with the read-only `blockwart-db
monitoring` plan. Downgrade drops only the two monitoring tables; normal live
recovery remains the verified pre-upgrade backup plus matching image. See
[Service monitoring](service-monitoring.md).

Revision `0018` adds the nullable Project chronology kind to the existing
append-only `object_comments` table. Existing Project and non-Project rows are
not rewritten; untyped Project comments project as `note` in the application.
SQLite uses a batch rebuild and recreates the update/delete rejection triggers,
while PostgreSQL adds the column and seven-value check constraint directly.
Downgrade refuses when typed chronology exists. Prove a restored candidate by
checking migration parity, direct update/delete rejection, legacy comment text,
and the focused Project API before rollout; normal recovery remains the paired
pre-upgrade backup and image.

For a fresh Markdown import, bind the reviewed mapping directly to both the
dry-run and apply commands. The importer requires exact coverage of all Network
rows and rejects missing, unknown, or conflicting evidence before schema or
catalog writes:

```bash
blockwart-import-markdown \
  --tools /path/to/workspace/TOOLS.md \
  --references-root /path/to/workspace \
  --network-mapping seeds/pilot_network_mapping.yaml
```

Run the classification gate against a restored candidate database:

```bash
blockwart-db --database-url "$CANDIDATE_DATABASE_URL" \
  --mapping reviewed-network-mapping.yaml networks
```

The mapping is evidence, not an apply instruction. Review every JSON line and
require `blocked=0 diagnostics=0`. The command never writes; `--apply networks`
fails closed until the later reviewed import/apply slice implements the paired
transaction, owner-coverage proof, backup, and rollback evidence.

1. Record the current application commit and image ID.
2. Create a SQLite online backup outside `/opt/blockwart-data`.
3. Run `PRAGMA integrity_check` against the backup and record the catalog, relationship, and audit
   counts.
4. Keep the previous image under a release-specific rollback tag.
5. Start the new image and require `blockwart-db check`, `blockwart-db integrity`, and the normal
   application smoke tests.

For a service-interface data rollout, run `blockwart-db interfaces` against the
restored candidate first and review every diagnostic. `blockwart-db --apply
interfaces` is a separate explicit step; application startup never performs
that JSON normalization automatically. Re-run the dry run afterward and
require zero changes before switching live traffic.

Example host-side backup:

```bash
install -d -m 0750 /opt/blockwart-backups
sqlite3 /opt/blockwart-data/blockwart.sqlite3 \
  ".backup '/opt/blockwart-backups/blockwart-before-upgrade.sqlite3'"
sqlite3 /opt/blockwart-backups/blockwart-before-upgrade.sqlite3 \
  "PRAGMA integrity_check;"
```

Also run `blockwart-db upgrade` and `/api/health/ready` against a disposable restored copy before
depending on a backup. This proves that the backup is readable, migratable, and compatible with
the current image without mutating the live database.

For rollback, stop Blockwart first, preserve the failed database for diagnosis, restore the
verified pre-upgrade backup, select the matching previous image, and start the service again. Do
not run an automatic Alembic downgrade on live data. The `0011` downgrade drops only the transient
service-token failure-bucket table; the `0013` device/relationship foundation explicitly refuses a
downgrade because its two SQLite rebuilds require the matching pre-migration backup. Revision
`0014` likewise refuses downgrade while any comment exists, preventing silent timeline loss. Primary
recovery remains the matching verified pre-upgrade database plus pinned old image. Never supply a
retired global-bypass credential to an old image.

The packaged `blockwart-release` workflow additionally compares the daemon's
actual managed-container mounts, loopback publication, environment, network
mode, and restart policy with the release contract before mutation and after
both cutover and rollback start. A restored service that cannot pass those and
the readiness/health/schema/integrity gates is stopped and removed; it is never
left restart-enabled while rollback is reported failed.

Revision `0018` similarly refuses downgrade while any typed Project chronology
entry exists. Untyped legacy rows can remain object comments across downgrade;
typed semantic metadata requires the matching pre-upgrade backup rather than a
lossy rollback.

Downgrading `0016` drops only recorded coverage snapshots and mappings; it does
not change catalog objects or their `CatalogProvenance.source_ref`. Treat those
snapshots as reproducible audit inventory: export or re-collect them if their
history is needed after rollback.

An existing unversioned Blockwart database is adopted only if Alembic finds no model/schema
differences. The adopter stamps the known initial revision and then applies later revisions
normally. Unknown JSON fields are data and remain untouched. Missing tables, columns or indexes,
extra schema objects, an unknown revision, and unwritable targets all abort startup instead of
being guessed or repaired.

## Runtime Configuration

Use the [server configuration reference](config.md#server-settings) for all
supported environment variables, defaults and validation bounds. Explicitly
set `BLOCKWART_DATABASE_URL` for the intended instance; the development default
is not a production database selection. Keep runtime secrets in protected
files, not catalog documents or committed environment files.

Every SQLite connection enables foreign-key enforcement and applies the configured busy timeout.
The five-second default absorbs short UI/import lock contention while still failing a stuck writer
within a bounded interval. Persistent database files use WAL by default so readers can proceed
during a write transaction. In-memory SQLite retains its compatible `memory` journal mode.
Disabling WAL selects SQLite's `DELETE` journal for an explicitly incompatible filesystem, but
reduces concurrency and must be documented in the deployment configuration.

On SQLite, the application write context uses `BEGIN IMMEDIATE` before checking
permissions and references. A competing writer waits up to the configured busy
timeout before entering its own write phase. Commit or rollback releases the
reservation; a multi-phase command reacquires it on its next database access.
Read-only transaction scopes do not reserve the writer. Authentication can
still use a write transaction even for a GET request (for example, bearer
token accounting).

For both monitoring features, `lease_seconds * 1000 >= total_timeout_ms + 1000`
(the mandatory acquisition safety margin); connect timeout cannot exceed total
timeout. Invalid combinations fail
configuration validation. Do not enable polling until the exact target plan,
smallest necessary CIDRs/ports, backup, and recovery procedure have been
reviewed. A broad public CIDR still does not allow special-purpose networks.
Gatus catalog documents name only a source identity plus group and endpoint;
they cannot select the status URL or credential. Startup rejects duplicate,
malformed, or cross-source credential bindings, and acquisition fails closed
when a declared credential file is missing or unreadable.

`BLOCKWART_SECRET_REFERENCE` is a reference label only. It must not contain a raw token, password,
private key, cookie, or `.env` body.

When `BLOCKWART_SCHEMA_OVERRIDES_PATH` is configured, Blockwart persists the versioned UI metadata
document through a temporary file in the same directory and atomically replaces the previous
document only after the written JSON and its complete structure validate. A malformed, unsupported,
or unreadable existing document fails diagnostically instead of silently falling back to defaults.
The configured directory must therefore be writable by the application process.

Catalog access now requires principals and an effective policy from object
grants or an explicit catalog role. `/auth` uses the
`BLOCKWART_AUTH_*` settings for browser sessions; service-account bearer
tokens authenticate and filter `/api/objects`, `/api/agent`, and `/api/v1`.
Production bootstrap, token injection, writable authorization, and deployment
rollout each require explicit approval. See `auth-rbac.md`.

Changing either browser-session lifetime affects only sessions issued by a
later successful `/auth/login`; it never extends an existing session. Keep the
standard value at or below one hour and choose the remembered value within its
validated bounds. Invalid values prevent settings initialization. Deployment
smoke checks should verify that unchecked login sets session-only identity and
CSRF cookies, checked login gives both cookies the same configured `Max-Age`,
and both responses preserve `Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`,
and `Cache-Control: no-store`. Do not add proxy cookie rewriting or sliding
renewal.

## Agent Access

The stable object-authorized API lives under `/api/v1`; `/api/agent` remains a
read-only compatibility namespace. The local MCP wrapper uses v1 through
`BLOCKWART_API_BASE_URL` for both reads and writes. Deployment of the MCP
wrapper into OpenClaw/Gateway config is a separate approval step.

For an approved MCP deployment, inject a service-account token through the
protected `BLOCKWART_API_TOKEN_FILE`. `BLOCKWART_API_TOKEN` is an environment
fallback; configuring both sources is an error. The service account must have
the exact object grants needed by its tools, or explicitly receive
`catalog_viewer` through the protected admin lifecycle when complete read-only
catalog access is the approved requirement. Migration, startup, bootstrap,
login, token injection, and platform-admin assignment never make that choice.
Any private-instance role assignment is a separate rollout with named principal,
approval, verification, and rollback; this repository change performs none.
To enable comment writes, rotate
the exact named runtime token with `blockwart-auth rotate-token --audience mcp`
to a new protected output file, atomically replace the runtime secret file, and
verify `blockwart.list_comments` plus one explicitly approved idempotent
`blockwart.add_comment` smoke. Token rotation and runtime injection remain
separate deployment approvals; migration does not rotate live credentials.

Before a scoped wrapper rollout, run `blockwart-mcp --doctor` and follow the
[MCP wrapper/API contract evidence and controlled refresh](mcp.md#wrapperapi-contract-evidence-and-controlled-refresh)
procedure. The verifier is read-only: it does not alter OpenClaw configuration,
perform a deployment, or restart Blockwart, Gateway, or another agent.
