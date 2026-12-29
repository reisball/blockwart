# Installation and operation

This guide covers the [unreleased 0.3.0 build](../CHANGELOG.md#unreleased).
For the published version, follow the
[v0.2.0 installation guide](https://github.com/reisball/blockwart/blob/v0.2.0/docs/deployment.md).
This repository does not deploy or register a persistent service by itself.

For a first local evaluation, start with [First useful catalog](quickstart.md):
checkout, prerequisites, a four-object demo, executable local HTTPS and a browser
tour. This reference covers operating decisions, existing databases and upgrades.
See [Is it for you?](README.md#is-it-for-you) for what Blockwart does and does not do.

## Choose the database path first

This development build runs **only on PostgreSQL**. Provision a dedicated database
and a role that can create and own the schema during initialization. The
running application needs read/write access, including the readiness probe
on `alembic_version`. Use a separate disposable server for [tests](ci.md).
Never point test tooling at deployment data.

- **New catalog:** select a known empty database. Initialize it explicitly
  with `blockwart-db upgrade`, then bootstrap and seed as below.
- **Pre-graph catalog (SQLite or PostgreSQL):** first [check eligibility](graph-migration.md#check-the-legacy-source-revision).
  For v0.2.0 (0030) through 0033, [prepare a separate 0034 working copy](graph-migration.md#prepare-a-0034-working-copy).
  From 0034 follow the [offline migration](graph-migration.md)
  and [cutover checks](#offline-cutover-from-02).
  Do not initialize, stamp, seed or upgrade the original in place.
- **Graph from an earlier development build:** provide the verified PostgreSQL target URL. For a
  graph predating research links, follow the [explicit graph upgrade](graph-migration.md#upgrading-an-existing-03-graph).
  Check [readiness](#liveness-and-readiness); never initialize a replacement
  database in response to a connection or schema failure.

## Deployment decisions

Before a real deployment, decide and document:

- target host or container
- localhost bind port and reverse-proxy address
- backup location and retention
- HTTPS certificate source, HSTS policy, and exact trusted-proxy network
- PostgreSQL connection, credentials and full Owner coverage in the selected database
- whether agents reach Blockwart through REST, MCP, or both
- credential reference name for runtime configuration

Do not bind Blockwart to LAN or public networks until those decisions are made.

All pages use the same `app.css` URL with a content version computed at process
startup. Restart the application with the new package after an upgrade and
ensure any proxy cache includes the query string in its cache key.

## Local Package Run

Obtain the source first with `git clone https://github.com/reisball/blockwart.git`
and `cd blockwart`. Record the commit with `git rev-parse HEAD`. Commands
below run from the checkout root. For a [published release](https://github.com/reisball/blockwart/releases),
use the instructions from its tag instead.
Install the package (Python 3.12+, including venv support):

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --constraint requirements/runtime.txt .
```

For a new catalog, export the [PostgreSQL URL](config.md#application-database-lifetime)
once for all commands. This local example assumes a dedicated empty database
named `blockwart` and a role matching your OS user on the local socket. Check the target
before proceeding. Copy the [single-host template](../seeds/first-host.example.yaml)
to a **new file outside the checkout**. For example, if the destination does
not exist, run `cp -n seeds/first-host.example.yaml "$HOME/first-host.yaml"`.
Edit the copy, replacing `my-host` and the label with the first machine's
stable ID and display name. Review the file; include no credentials. Keep
the same ID on retries. Replace the example login and name in the commands
below. Supply the password through a TTY or `--password-stdin`. Stop on any error:

```bash
export BLOCKWART_DATABASE_URL='postgresql+psycopg2:///blockwart'
blockwart-db upgrade
blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" --catalog-owner
(cd "$HOME" && blockwart-seed --seed first-host.yaml --owner-login example-owner)
```

A seed or Markdown import never creates an ownerless object: without a valid
active `--owner-login` it fails before writing anything. For an already
converted catalog with objects **but no first identity**, bootstrap on the
verified target instead: repeat `--object-id` for every disconnected canonical
component:

```bash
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
`catalog_owner_missing`. For an existing catalog, check current assignments
first. Only if the respective role is missing, use the protected
`blockwart-auth promote-admin --login example-owner` or
`blockwart-auth bootstrap-catalog-owner --login example-owner`; migrations `0012`,
`0015`, and `0019` never guess an admin, catalog-owner, or catalog-viewer
identity.

The packaged `blockwart-start` launcher checks readiness without migrating and
then binds **`0.0.0.0:8000`**, not just localhost. It has no `--host` option.
Use it only inside the loopback-published container below or an explicitly
approved network boundary.

For a loopback-only package run, check the schema and readiness before
starting Uvicorn (all commands use the same database URL):

```bash
blockwart-db check &&
  python -c 'from blockwart.config import get_settings; from blockwart.db.readiness import check_database_readiness; check_database_readiness(get_settings())' &&
  python -m uvicorn blockwart.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Direct HTTP remains useful for local health probes, but browsers will not send Blockwart's
unconditionally `Secure` identity cookies over it. Browser use therefore requires the HTTPS
reverse-proxy contract below.

### First owner, first host, normal startup

Use this path only for an intentionally new catalog. Expect
`seed_imported objects=1 relationships=0` and a summary of one object.
Check the counts with `blockwart-seed --summary-only` on the same target,
then use the normal startup command and verify the host as its owner.
An import without `--seed` exits 2 (`seed_error=seed_required`) before
connecting or upgrading, even with `--owner-login`. Only choose
`--seed seeds/quickstart.yaml` or `--seed seeds/pilot_objects.yaml` for
a deliberate demo on a separate, disposable database.

- **Stop or retry:** cancel before import to leave the catalog empty. A
  successful bootstrap persists; don't bootstrap again. The host, its
  direct Owner/self grant and the `seed_create` audit event commit together.
  A missing owner or invalid payload cannot leave a partial import.
  Retry the same reviewed file and login on the verified target. A repeat
  processes the existing imported ID (`seed_update`, not another host or
  grant); the count is processed objects, not just inserts. Review changes
  before rerunning: imported values can be updated. Objects marked as
  manual overrides are skipped (`seed_skip_manual_override`, zero processed
  for a single skipped host); inspect the saved host instead of assuming
  the YAML replaced it. The seed path becomes the source reference: the
  package example uses a relative filename to avoid personal path details.
- **Unexpected startup failure:** stop and verify the database host, name
  and configuration used for every command before making any changes. If
  the wrong target was selected, restore the intended connection and
  check readiness there; don't seed or upgrade the unexpected database.
  `owner_catalog_empty` means no objects; only an intentional new catalog
  should proceed with its first import. `owner_coverage_incomplete` means
  missing object ownership; use the ownership recovery procedure below.
  `catalog_owner_missing` requires a catalog owner as described above.
- **Decision:** keep one explicit, reviewable import path rather than add
  a pre-readiness browser wizard. The one-host file works before the web
  app starts and preserves wrong-database detection. Acceptance is an
  empty, bootstrapped test database refusing readiness until the import,
  then one readable host with its named owner and successful readiness
  even after a repeat. There is no startup exception.

## Container Example

The example publishes the application only on localhost. It does **not** run
PostgreSQL or store the catalog in an application volume. Supply
`BLOCKWART_DATABASE_URL` before invoking Compose, including for the build.
Use a database endpoint reachable **from the container**; its loopback is
not the host's. The following sequence is for a new empty database only.
Prepare and review `$HOME/first-host.yaml` as in the local example above.
It must be a readable regular file. Mount it read-only for the import only.
Stop on any error:

```bash
BLOCKWART_BUILD_REVISION="$(git rev-parse HEAD)" \
  docker compose -f compose.example.yaml build
docker compose -f compose.example.yaml run --rm blockwart \
  blockwart-db upgrade
docker compose -f compose.example.yaml run --rm blockwart \
  blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" --catalog-owner
docker compose -f compose.example.yaml run --rm \
  -v "$HOME/first-host.yaml:/tmp/first-host.yaml:ro" blockwart \
  blockwart-seed --seed /tmp/first-host.yaml --owner-login example-owner
docker compose -f compose.example.yaml up
```

This is an example only. It binds the published port to `127.0.0.1` and does not set up TLS,
backups, monitoring, or service registration.
For the optional internal OpenBao backend, see [credential-safe setup and operation](credential-safe.md).

The image command is `blockwart-start`. It validates the connection settings
and runs the [readiness checks](#liveness-and-readiness) against the selected
PostgreSQL database **without** running a migration. Only on success does it
replace itself with Uvicorn with implicit proxy-header processing disabled.
For `startup_error=configure_postgresql`, set a named PostgreSQL URL and remove
both [obsolete SQLite settings](config.md#application-database-lifetime).
For `startup_error=invalid_settings`, correct the application settings before
retrying. In particular, the monitoring connect timeout cannot exceed the
total timeout, and the lease must cover that total plus a one-second margin.
These errors stop the launcher before readiness checks; they do not call for
a database migration.
Authorization-invariant failures use
`startup_error=owner_catalog_empty`, `startup_error=owner_coverage_incomplete`, or
`startup_error=catalog_owner_missing`. The last code means the catalog is fully owned but no
active global catalog owner has been selected yet; see `auth-rbac.md` for the explicit
`--catalog-owner` bootstrap choice and the `bootstrap-catalog-owner` recovery command. Nothing
promotes an existing principal automatically.

The image healthcheck calls `/api/health/ready`. An unhealthy process must
not receive normal traffic.

### Historical role migrations (before 0.3)

These notes explain the permissions inherited from earlier schemas. The old
downgrade guards are not a recovery path for 0.3.

Revision `20260822_0019` only expands the catalog-role constraint for the
explicit `catalog_viewer` value. It creates no role and no grant. Its downgrade
guard refuses while any viewer role exists.

Revision `20260909_0022` likewise only expands the object-grant role constraint
for the new narrow `renamer` value. It writes no grant and rewrites no existing
row: the `rename` permission that `editor`, `owner`, and `catalog_owner` gain is
derived from the role each grant already stores, so existing assignments keep
working without a data migration. Its downgrade guard refuses while
`renamer` grants exist.

Revision `20260909_0023` again only expands the catalog-role constraint, for the
new narrow `project_creator` value. It assigns no role and changes no existing
`catalog_owner` or `catalog_viewer` row. The role carries no catalog-wide object
permission and no last-active-holder invariant, so no counter row or trigger is
added for it. Its downgrade guard refuses while any `project_creator` role
exists.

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
creates. The historical downgrade guard refuses while
`credential_reference_creator` grants exist.

## Legacy Upgrade: Adopt Ownerless Objects Before Start

A database written by a release before the ownership invariant can contain
catalog objects that no active Owner grant reaches. Even after conversion,
readiness and `blockwart-start` keep failing with `owner_coverage_incomplete`,
so the online adoption command is unreachable. `blockwart-db adopt-owners` is the
supported protected repair for exactly that state. It works on the PostgreSQL
target with the app stopped and leaves readiness unchanged: there is no bypass flag, and
the application starts only once every object is owned.

Run the complete sequence with the new release's package or image:

1. Keep the service stopped. Complete the [offline migration](graph-migration.md)
   for a legacy catalog and verify the result before changing any grants.
2. Select the converted PostgreSQL target, take and verify a backup of it,
   then run `blockwart-db check`.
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
Readiness never repairs grants. Complete any necessary repair on the
verified PostgreSQL target before admitting traffic.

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
  takes the shared PostgreSQL Owner-coverage row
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
  The per-object inactive direct Owner count uses the same eligibility rules
  as `blockwart-db owners` and online coverage: for example, a legacy
  `responsibility` grant on a Runbook is not counted.
- Failures print `database_adopt_owners_error=<code>` and exit `1`. Database and
  schema errors are redacted as `failed`. The database must already be at the
  packaged Alembic head.

## Liveness And Readiness

The health endpoints have separate operational meanings:

- `GET /api/health` and `GET /api/health/live` return `200` when the application process can
  answer HTTP. They deliberately do not touch the database.
- `GET /api/health/ready` returns `200` only when `SELECT 1` succeeds, the current Alembic revision
  exactly matches the packaged head, the graph type registry passes validation, every object in
  a nonempty catalog has an active effective Owner, at least one active catalog owner exists, and a
  rolled-back write against the Alembic revision succeeds. The probe temporarily changes the revision
  inside its own transaction and rolls it back.

Readiness failures return `503` with a stable `error_code`, check statuses, package version, build
revision, and current schema revision where available. The public response never includes database
paths, SQL text, driver exceptions, or credentials. Expected codes are
`database_unavailable`, `schema_revision_mismatch`, `graph_migration_required`,
`database_not_writable`, `owner_catalog_empty`,
`owner_coverage_incomplete`, and `catalog_owner_missing`. Scoped Owner coverage is evaluated
before the catalog-owner gate, so a partially owned catalog still reports the precise
`owner_coverage_incomplete` cause.

The launcher reports readiness failures as `startup_error=<code>` and exits
before binding HTTP. Check the URL, connectivity and privileges first. An
empty database needs initialization **only for a deliberate new install**.
Revision `20261223_0034` alone is not proof of graph storage: a legacy database
or import staging target can have that marker and still fail the graph check.
Keep a mismatched or damaged database offline; confirm its origin before
choosing [migration](graph-migration.md) or [recovery](#backup-and-forward-recovery).

Example:

```bash
curl -fsS http://127.0.0.1:8000/api/health/live
curl -fsS http://127.0.0.1:8000/api/health/ready
```

These endpoints are Blockwart's own deployment probes, not catalog service
observations. The separate opt-in, allowlisted service-check contract is
documented in [Service monitoring](service-monitoring.md). Alerting, dashboards,
and external service registration remain deployment concerns.

The write probe sets a two-second PostgreSQL lock timeout. The image's
HTTP probe waits seven seconds and Docker allows eight seconds for the
complete healthcheck. The lock timeout does not bound the whole request.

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
2. Verify the converted candidate and inventory every disconnected catalog
   component privately. Preserve existing roles and grants. Only if needed,
   bootstrap the first owner with all required anchors and `--catalog-owner`,
   select a missing catalog owner with `bootstrap-catalog-owner`, or repair
   ownerless objects with `blockwart-db adopt-owners` above. Require readiness to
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
5. Treat sustained `503` responses or PostgreSQL lock failures as an availability incident, not an
   authentication hint. Remove traffic, preserve evidence and check database integrity and lock
   ownership. Follow the [recovery procedure](#backup-and-forward-recovery) when needed.

## Offline cutover from 0.2

[Check the legacy source revision](graph-migration.md#check-the-legacy-source-revision)
first. The graph importer requires `20261223_0034`. For v0.2.0 (0030)
through 0033, run [prepare-legacy](graph-migration.md#prepare-a-0034-working-copy)
on a disposable restore first. Follow
[Preparing the 0.3 graph database](graph-migration.md) for URL variables, independent backup requirements, comparison
report and retry rules. Rehearse on isolated copies. Stop **all** writers,
including background jobs. Keep the original unchanged and the target offline.
Do not put connection strings on the command line.

**Before the freeze:** inventory [every MCP client](mcp.md#client-cutover-checklist)
and all backup, verification and retention jobs. Record their targets, schedules
and enabled states. Stage the PostgreSQL replacement **disabled**. At the freeze,
block traffic and automatic restarts, stop the application and workers, suspend
both old and new timers (including catch-up runs) and drain active jobs. Preserve
the final legacy backup, matching build, client pins, job definitions and
[external state](#backup-and-forward-recovery) together. Prove an isolated
recovery of that set with the old build before proceeding.

1. Start with the **frozen 0034 source**. If prepared above, make new
   backups and change all three migration URLs. For **SQLite**, verify
   an independent SQLite backup and run
   `blockwart-db prepare-import` once against a dedicated empty PostgreSQL
   target. It creates staging tables, not a runnable catalog. For **PostgreSQL**,
   restore the frozen source dump into *two* separate databases: the backup
   for comparison and the working target. Skip `prepare-import`.
2. Run `blockwart-db migrate-graph` with the three migration URLs. Stop on
   any discrepancy. Review the report before `blockwart-db migrate-graph --apply`.
   Never use `blockwart-db upgrade` to prepare or convert a legacy catalog.
3. If the transfer is interrupted, repeat the read-only check with the same frozen
   inputs **before any application writes**. A matching `already_migrated`
   result means the commit succeeded. Retry apply only for a verified pending
   transfer. Do not repeat `prepare-import` on a staged target. Never
   reinitialize a partial or unexpected target.
4. Verify the completed target against the migration backup. Retire SQLite
   backup jobs and file checks. Point the replacement job at the **converted
   PostgreSQL target**, not the frozen source or comparison database. Check its
   service identity, protected connection, destination, retention, failure alerts
   and restore procedure. Exclude the legacy set from pruning. With timers still
   off, run the new job manually and [validate its output](#backup-and-forward-recovery)
   on an isolated restore, including all client checks.
5. Keep traffic, clients and background writers blocked. Start and verify the
   [Safe](credential-safe-operations.md#coordinated-backup-and-restore) first if
   enabled, then start the matching application with `BLOCKWART_DATABASE_URL`
   pointing at the verified target. Check the actual database, build and
   [readiness](#liveness-and-readiness). Do not run authenticated smoke tests
   on the live target before acceptance: even a read can persist token use.
6. **After acceptance**, resume only the approved PostgreSQL schedule. Confirm
   its target and next run; leave SQLite jobs disabled. Repeat the [per-client
   reads](mcp.md#client-cutover-checklist) before releasing traffic and workers.
   Verify the first scheduled backup and alerts when due. If any gate fails,
   follow [recovery](#recovery-decision) instead.

## Backup and forward recovery

1. **Capture one recovery point.** Record the application revision, image
   identity, database revision and time. Pause writes for a coordinated snapshot.
   Take a consistent PostgreSQL backup with `pg_dump` or a managed snapshot,
   including the full schema, constraints, triggers, sequences, graph, revision
   clocks, grants, histories and audit data. Preserve required roles and privileges
   separately if omitted. Back up configuration, mounted files, schema overrides,
   keys, protected credentials and any [external Safe state](credential-safe-operations.md#coordinated-backup-and-restore)
   separately with their ownership and permissions. Protect copies independently
   of the host. Record a protected inventory and checksums; re-read and verify
   the stored artifacts independently of the job's exit status.
2. **Prove a like-for-like restore.** Restore into an isolated empty database.
   Before starting any clients, compare the complete set of schema-qualified
   application sequences and each exact pair `(last_value, is_called)` with
   readings taken on the frozen PostgreSQL database at backup time. Read
   `SELECT last_value, is_called FROM schema_name.sequence_name;` on each side,
   including unused sequences: `(1, false)` issues 1 next, unlike `(1, true)`.
   Never call `nextval` or reset a sequence to test it. A maximum ID or the
   [importer's collision check](graph-migration.md#postgresql-source) cannot
   prove equality. Stop on missing, unreadable, extra or mismatched state.
3. **Validate the restored installation.** Compare counts, object identities,
   revisions, graph paths, grants, Project versions, research links, comments
   and audit history against the frozen evidence. Point all checks only at
   the restore; keep polling, integrations and outside traffic off. Restore
   and verify external files. Run `blockwart-db check`, `blockwart-db integrity`
   and `blockwart-db owners`. Verify the isolated Safe if enabled, then start
   the matching application. Require readiness including `graph=ok` and
   `authorization=ok`. Test permitted and denied reads via UI, API and
   [MCP](mcp.md#client-cutover-checklist) on this copy only.

### Recovery decision

Stop traffic, writers and both schedules. Preserve the failed database, external
state, logs and last good backups. Never re-enable a timer in unconditional
cleanup: it could back up the wrong database or prune the only good copy.

- **Before any new live writes**, if reverting, recover the verified legacy
  set, including the matching build, client pins and external state. Verify
  Safe first if enabled, then the old application, its database and readiness.
  Only after successful recovery and confirmation of the old job's target
  restore its previous enabled state. Keep the replacement disabled.
- **After any new live writes, or if unsure**, recover **forward on PostgreSQL**
  from the last verified backup and available recovery logs. Reconcile gaps,
  outstanding external operations and [stale client revisions](object-concurrency.md).
  Repeat restore validation and the Safe, application and schedule gates above.
  Never downgrade Alembic, restore over the source or switch back to SQLite.
- **If recovery or rollback fails**, keep traffic blocked, the application and
  writers stopped, any unverified Safe isolated and **both schedules disabled**.
  Verify containment, retain evidence and escalate.

For host release tooling and its operational limits, use the separate
[release workflow](release-workflow.md). A release is not a database conversion.

### Historical schema notes (before 0.3)

These are preservation expectations for older sources, **not** instructions
to deploy intermediate revisions or downgrade a graph database.

Revision `0013` deliberately keeps legacy Network rows without `data.network.category` readable
while rejecting every write to them. It does not classify or mutate those rows.
Review the Network classification plan separately.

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
and MCP workers need no OpenClaw workspace mount. The historic downgrade
removed only the three source-coverage tables. The entry and mapping integer
keys retain native sequence behavior, while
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
PostgreSQL adds the column and seven-value check constraint directly.
Downgrade refuses when typed chronology exists. Prove a restored candidate by
checking migration parity, direct update/delete rejection, legacy comment text,
and the focused Project API before rollout; normal recovery remains the paired
pre-upgrade backup and image.

## Data normalization on PostgreSQL

For a fresh Markdown import, prepare `reviewed-network-mapping.yaml` for the
Network IDs in **your** workspace. The IDs in the
[pilot mapping](../seeds/pilot_network_mapping.yaml) are fictional. The
importer rejects missing categories, unknown IDs or conflicting evidence
before schema or catalog writes. Omit `--network-mapping` if there are no
Network rows. See the [mapping format](markdown-import.md#dry-run).
Preview first:

```bash
blockwart-import-markdown \
  --tools /path/to/workspace/TOOLS.md \
  --references-root /path/to/workspace \
  --network-mapping reviewed-network-mapping.yaml
```

Review the plan, verify a backup and follow the
[Markdown apply procedure](markdown-import.md#apply) with the same inputs,
`--apply` and `--owner-login` for the existing active principal who will
receive the Owner grants.

Run the classification gate with `BLOCKWART_DATABASE_URL` set to the
restored candidate database:

```bash
blockwart-db \
  --mapping reviewed-network-mapping.yaml networks
```

The mapping is evidence, not an apply instruction. Review every JSON line and
require `blocked=0 diagnostics=0`. The command never writes; `--apply networks`
fails closed until the later reviewed import/apply slice implements the paired
transaction, owner-coverage proof, backup, and rollback evidence.

On a restored candidate, review and repair migrated records in this order:

1. Classify uncategorized networks through a reviewed catalog edit (the
   `networks` report is read-only). Normalize affected projects, decisions
   and runbooks with their respective reviewed plans.
2. Run `blockwart-db interfaces` and review every diagnostic. A
   `canonical_record_required` location identifies a record that still
   needs step 1. Both modes return 1 with `database_interfaces_attention`
   while records are blocked. **An explicit `blockwart-db --apply interfaces`
   still commits all eligible changes together**, leaving blocked records
   untouched. Review the [normalization result](service-interfaces.md)
   and rerun the dry run. Require exit 0 and zero changes before cutover.
3. Regenerate the `placements` plan. For `interface_normalization_required`,
   repair the service's stale endpoint alias in step 2 before assigning a
   parent. Placement never silently edits an access method.

Startup does not perform these repairs. Regenerate plans after concurrent edits.

## Runtime Configuration

Use the [server configuration reference](config.md#server-settings) for all
supported environment variables, defaults and validation bounds. Explicitly
set `BLOCKWART_DATABASE_URL` for the intended PostgreSQL instance. The process
environment overrides `.env` in the current working directory; there is no
default database. For containers, check
[Compose variable forwarding](config.md#compose-overrides). Keep runtime
secrets in protected files, not catalog documents or committed environment
files. Do not give the running service migration credentials for the source
or backup.

Use a writable PostgreSQL connection. Authentication can use a write
transaction even for a GET request (for example, bearer token accounting).

For both monitoring features, `lease_seconds * 1000 >= total_timeout_ms + 1000`
(the mandatory acquisition safety margin); connect timeout cannot exceed total
timeout. Invalid combinations fail configuration validation. Review the
target plan, backup and recovery procedure before enabling polling. For
[service checks](service-monitoring.md#outbound-security-boundary), allow
only the necessary CIDRs and ports. Alternatively, `builtin_http` accepts
an exact `hostname:port` without CIDR or port-list entries when all answers
are public unicast. Gatus requires CIDRs and ports. A broad public CIDR
still does not allow special-purpose networks.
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
To keep a time limit, specify `--expires-in-seconds` on rotation.
[Omitting it creates a token without expiration](auth-rbac.md#service-account-credentials),
even if the old token was time-limited. To enable comment writes, rotate
the exact named runtime token with `blockwart-auth rotate-token --audience mcp`
to a new protected output file, atomically replace the runtime secret file, and
verify `blockwart.list_comments`. Run an explicitly approved idempotent
`blockwart.add_comment` smoke only **after** live acceptance. Token rotation
and runtime injection remain separate deployment approvals; migration does
not rotate live credentials.

Follow the [MCP client cutover checklist](mcp.md#client-cutover-checklist)
for inventory, compatibility and per-agent permission checks. The verifier
does not alter OpenClaw configuration, perform a deployment, or restart
Blockwart, Gateway, or another agent.
