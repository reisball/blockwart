# Config

Blockwart's server settings use the `BLOCKWART_` prefix. They also load
`.env` from the process's **current working directory**, if present. Process
environment variables take precedence over `.env`, then defaults apply.
Check the working directory and the effective database target before running
a command, even when you have not exported `BLOCKWART_DATABASE_URL`.

## Application database lifetime

Blockwart requires a named PostgreSQL database. Set `BLOCKWART_DATABASE_URL`
for the server and database-backed commands. For example, use
`postgresql+psycopg2://blockwart@localhost/blockwart` for a local server with
authentication configured separately. `postgresql://` is also accepted.
There is no default catalog. Keep any credentials in protected runtime
configuration; never put credential-bearing URLs in examples, logs or argv.

Remove `BLOCKWART_SQLITE_BUSY_TIMEOUT_MS` and `BLOCKWART_SQLITE_WAL_ENABLED`
entirely, even if set to false or empty. SQLite application URLs and these
settings are rejected. Only the [offline migration](graph-migration.md)
accepts SQLite sources and backups. Its `BLOCKWART_MIGRATION_SOURCE_URL`,
`BLOCKWART_MIGRATION_BACKUP_URL` and `BLOCKWART_MIGRATION_TARGET_URL` are
separate from the application URL. Do not pass migration inputs to the server.

Each `create_app(settings=...)` call binds its own request session factory to
the supplied database URL. Without explicit settings the factory resolves the
environment at app creation. Readiness uses the same configuration. Requests
close their own sessions and application shutdown disposes the app's connection
pool. CLI commands and migrations retain their own explicit engines.

## Server settings

This is the environment-variable reference for `blockwart.config.Settings`.
Defaults apply when unset; numeric bounds are inclusive (`ge`/`le`), and
`min_length`/`max_length` bound string length. Set the database URL explicitly
for a deployment. For units, use the variable suffix (`_MS`, `_SECONDS`, `_BYTES`).
The MCP wrapper has separate [client settings](mcp.md#configuration).

| Environment variable | Default | Bounds | Purpose |
| --- | --- | --- | --- |
| `BLOCKWART_ENV` | `"dev"` | — | Environment label. |
| `BLOCKWART_BUILD_REVISION` | `"unknown"` | min_length=1, max_length=128 | Build or Git revision exposed by health endpoints. |
| `BLOCKWART_MCP_HTTP_HOST` | `""` | max_length=259 | Exact Host header (hostname and optional port, no scheme or path) for [Streamable HTTP](mcp.md#streamable-http). Empty disables `/mcp`. |
| `BLOCKWART_DATABASE_URL` | `""` | Required for the server | Named PostgreSQL database; no automatic initialization. |
| `BLOCKWART_SECRET_REFERENCE` | `"local-dev-placeholder"` | — | Reference label only; never a secret value. |
| `BLOCKWART_SAFE_URL` | `""` | — | Operator-approved internal OpenBao URL; see [credential-safe setup](credential-safe.md). |
| `BLOCKWART_SAFE_AUTH_FILE` | `""` | — | Protected broker JSON file for the optional safe; empty defaults disable safe operations. |
| `BLOCKWART_SCHEMA_OVERRIDES_PATH` | `""` | — | Optional JSON file for UI schema metadata overrides. |
| `BLOCKWART_AUTH_SESSION_TTL_SECONDS` | `3600` | ge=300, le=3600 | Absolute lifetime of an authenticated browser session. |
| `BLOCKWART_AUTH_REMEMBER_SESSION_TTL_SECONDS` | `2592000` | ge=86400, le=7776000 | Absolute lifetime of a browser session issued with the opt-in 'keep me signed in' choice. Server-selected and never sliding. |
| `BLOCKWART_AUTH_LOGIN_CHALLENGE_TTL_SECONDS` | `600` | ge=60, le=3600 | Lifetime of a one-time pre-authentication CSRF challenge. |
| `BLOCKWART_AUTH_LOGIN_RATE_WINDOW_SECONDS` | `60` | ge=10, le=3600 | Fixed window for per-process login and challenge throttles. |
| `BLOCKWART_AUTH_LOGIN_SOURCE_ATTEMPT_LIMIT` | `10` | ge=1, le=1000 | Password attempts accepted per source and rate window. |
| `BLOCKWART_AUTH_LOGIN_ACCOUNT_ATTEMPT_LIMIT` | `5` | ge=1, le=1000 | Password attempts accepted per account fingerprint and rate window. |
| `BLOCKWART_AUTH_LOGIN_GLOBAL_ATTEMPT_LIMIT` | `60` | ge=1, le=10000 | Password attempts accepted by one app process and rate window. |
| `BLOCKWART_AUTH_LOGIN_SOURCE_CHALLENGE_LIMIT` | `30` | ge=1, le=10000 | Login challenges issued per source and rate window. |
| `BLOCKWART_AUTH_LOGIN_GLOBAL_CHALLENGE_LIMIT` | `120` | ge=1, le=100000 | Login challenges issued by one app process and rate window. |
| `BLOCKWART_AUTH_PASSWORD_MAX_CONCURRENCY` | `2` | ge=1, le=16 | Maximum concurrent Argon2 password checks per app process. |
| `BLOCKWART_AUTH_SECURITY_EVENT_RETENTION_DAYS` | `90` | ge=1, le=3650 | Maximum age of retained security events. |
| `BLOCKWART_AUTH_SECURITY_EVENT_MAX_ROWS` | `100000` | ge=1000, le=10000000 | Maximum retained security-event rows after periodic pruning. |
| `BLOCKWART_AUTH_SERVICE_TOKEN_RATE_WINDOW_SECONDS` | `60` | ge=10, le=3600 | Shared fixed window for failed service-token authentication. |
| `BLOCKWART_AUTH_SERVICE_TOKEN_GLOBAL_FAILURE_LIMIT` | `300` | ge=1, le=100000 | Failed service-token attempts accepted globally per window. |
| `BLOCKWART_AUTH_SERVICE_TOKEN_SOURCE_FAILURE_LIMIT` | `30` | ge=1, le=10000 | Failed service-token attempts accepted per source per window. |
| `BLOCKWART_AUTH_SERVICE_TOKEN_FINGERPRINT_FAILURE_LIMIT` | `10` | ge=1, le=1000 | Failed attempts accepted per opaque-token fingerprint per window. |
| `BLOCKWART_AUTH_SERVICE_TOKEN_FAILURE_BUCKET_MAX_ROWS` | `10000` | ge=100, le=1000000 | Maximum retained shared service-token failure buckets. |
| `BLOCKWART_AUTH_SERVICE_TOKEN_FAILURE_BUCKET_PRUNE_INTERVAL_SECONDS` | `60` | ge=10, le=3600 | Amortized request-path interval for pruning failure buckets. |
| `BLOCKWART_AUTH_TRUSTED_PROXY_CIDRS` | `""` | max_length=4096 | Comma-separated proxy IP networks trusted to supply one forwarded source. |
| `BLOCKWART_IDEMPOTENCY_TTL_SECONDS` | `86400` | ge=300, le=604800 | Retention and replay window for create-command idempotency keys. |
| `BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED` | `false` | — | Allow explicit opt-in GET-only project GitHub observations. |
| `BLOCKWART_PROJECT_GITHUB_CREDENTIAL_FILES` | `{}` | — | Operator-approved project-instance/repository-record/GitHub-id/credential-reference to protected token-file mapping. |
| `BLOCKWART_MONITORING_POLLER_ENABLED` | `false` | — | Whether this deployment may run built-in service health checks. |
| `BLOCKWART_MONITORING_DEFAULT_INTERVAL_SECONDS` | `300` | ge=60, le=86400 | Server-wide check interval for services without an override. |
| `BLOCKWART_MONITORING_ALLOWED_TARGET_NETWORKS` | `""` | max_length=4096 | Comma-separated IP networks allowed by the monitoring CIDR policy. |
| `BLOCKWART_MONITORING_ALLOWED_TARGET_PORTS` | `"80,443"` | max_length=1024 | Comma-separated ports allowed by the monitoring CIDR policy. |
| `BLOCKWART_MONITORING_ALLOWED_TARGET_HOSTS` | `""` | max_length=4096 | Comma-separated exact ASCII DNS `hostname:port` pairs for built-in HTTP(S) checks to public addresses only. |
| `BLOCKWART_MONITORING_CONNECT_TIMEOUT_MS` | `2000` | ge=100, le=15000 | Maximum time one health check may spend connecting. |
| `BLOCKWART_MONITORING_TOTAL_TIMEOUT_MS` | `5000` | ge=200, le=30000 | Maximum total time one health check may take. |
| `BLOCKWART_MONITORING_MAX_RESPONSE_BYTES` | `65536` | ge=1024, le=1048576 | `builtin_http` rejects a declared `Content-Length` above this limit (`response_too_large`) without reading the body. Gatus may parse a bounded body but never stores the raw response. |
| `BLOCKWART_MONITORING_MAX_CHECKS_PER_RUN` | `20` | ge=1, le=1000 | Maximum due checks one scheduler run may claim. |
| `BLOCKWART_MONITORING_MAX_CONCURRENT_CHECKS` | `4` | ge=1, le=32 | Maximum health checks executed in parallel by one process. |
| `BLOCKWART_MONITORING_LEASE_SECONDS` | `60` | ge=10, le=3600 | Lifetime of one database-backed check lease. |
| `BLOCKWART_MONITORING_JITTER_SECONDS` | `30` | ge=0, le=3600 | Maximum deterministic scheduling jitter. |
| `BLOCKWART_MONITORING_POLL_INTERVAL_SECONDS` | `5` | ge=1, le=60 | How often each web process looks for due database leases. |
| `BLOCKWART_MONITORING_GATUS_SOURCES` | `""` | max_length=4096 | Comma-separated name=status-url bindings for Gatus pull sources. Catalog data may only name one of these identities; it can never choose a URL. Empty denies every Gatus check. |
| `BLOCKWART_MONITORING_GATUS_CREDENTIAL_FILES` | `""` | max_length=4096 | Comma-separated name=file bindings. The file holds one API token for exactly that Gatus source and is read at check time; the value is never stored, projected, or logged. Never a token value. |
| `BLOCKWART_RELEASE_MONITORING_ENABLED` | `false` | — | Master switch for outbound public GitHub release checks, including authorized manual checks. Disabled by default. |
| `BLOCKWART_RELEASE_MONITORING_POLLER_ENABLED` | `false` | — | Schedule periodic checks. Requires `BLOCKWART_RELEASE_MONITORING_ENABLED=true` when enabled. |
| `BLOCKWART_RELEASE_MONITORING_DEFAULT_INTERVAL_SECONDS` | `86400` | ge=3600, le=604800 | Daily-by-default release check interval without a service override. |
| `BLOCKWART_RELEASE_MONITORING_CONNECT_TIMEOUT_MS` | `2000` | ge=100, le=15000 | Maximum connection time for a release request. |
| `BLOCKWART_RELEASE_MONITORING_TOTAL_TIMEOUT_MS` | `5000` | ge=200, le=30000 | Maximum total release-request deadline. |
| `BLOCKWART_RELEASE_MONITORING_MAX_RESPONSE_BYTES` | `524288` | ge=1024, le=524288 | Maximum GitHub latest-release response body accepted. |
| `BLOCKWART_RELEASE_MONITORING_MAX_CHECKS_PER_RUN` | `10` | ge=1, le=100 | Maximum release checks claimed in one run. |
| `BLOCKWART_RELEASE_MONITORING_LEASE_SECONDS` | `60` | ge=10, le=3600 | Database-backed release lease; includes the timeout safety margin below. |
| `BLOCKWART_RELEASE_MONITORING_JITTER_SECONDS` | `3600` | ge=0, le=21600 | Maximum deterministic release scheduling jitter. |
| `BLOCKWART_RELEASE_MONITORING_POLL_INTERVAL_SECONDS` | `30` | ge=5, le=300 | Interval between due-release scheduling passes. |

`BLOCKWART_SECRET_REFERENCE` is a reference label only. It must never contain a raw secret value.

Browser-session settings apply only to interactive human login under `/auth`.
The standard setting controls only the server-side absolute expiry; its
identity and CSRF cookies remain browser-session cookies. The remembered
setting controls the server-side absolute expiry and the matching persistent
`Max-Age` of both cookies. Neither mode slides or accepts lifetime, expiry, or
cookie-security input from the login form. Values outside the declared bounds
fail settings validation and stop startup rather than falling back.

Service monitoring requires the poller and explicit target authorization.
Allow the port and every resolved address via the port and CIDR lists, or,
for `builtin_http` only, allow the exact `hostname:port` when **all** answers
are public unicast. The hostname rule needs no CIDR or separate port entry.
[Gatus](gatus-pull.md#runtime-source-registration) requires the CIDR and port
lists and an exact runtime source binding; a missing, duplicate, malformed,
or unmatched binding fails closed. Keep credential values out of `.env`;
configure only the file bindings. A service's optional interval overrides
only the server default; it never changes timeout, concurrency, or target
policy. See
[Service monitoring](service-monitoring.md).

Release monitoring has separate disabled-by-default runtime switches and a
fixed public GitHub target; it does not reuse the health target allowlist or
health observations. Enabling the release poller without the master switch
prevents application startup. Set **both** switches to `false` to disable
release monitoring, or only the poller to `false` to keep manual checks
available. See [Public GitHub release monitoring](release-monitoring.md).

Service-token audience is credential metadata, not environment configuration.
`blockwart-auth issue-token --audience api|mcp` and the equivalent protected
admin operations select it server-side. Existing tokens migrate as `api`; a
writer using channel-sensitive MCP commands needs an `mcp`-audience token;
see the [audience contract](auth-rbac.md). The MCP
wrapper still receives only that opaque value through its protected token file.

## Compose overrides

Neither [compose.yaml](../compose.yaml) nor [compose.example.yaml](../compose.example.yaml)
passes `BLOCKWART_MONITORING_*`, `BLOCKWART_RELEASE_MONITORING_*` or
`BLOCKWART_PROJECT_GITHUB_*` to the container. A host `.env` can supply
Compose interpolation values but does not by itself set the container's
environment. Add each required variable under `services.blockwart.environment`
and mount each protected credential file read-only at its **container** path.

For example, save this override as `compose.monitoring.yaml` alongside the
base file for the [authenticated Gatus example](gatus-pull.md#runtime-source-registration):

```yaml
services:
  blockwart:
    environment:
      BLOCKWART_MONITORING_POLLER_ENABLED: "${BLOCKWART_MONITORING_POLLER_ENABLED:-false}"
      BLOCKWART_MONITORING_ALLOWED_TARGET_NETWORKS: "${BLOCKWART_MONITORING_ALLOWED_TARGET_NETWORKS:?Set Gatus CIDRs}"
      BLOCKWART_MONITORING_ALLOWED_TARGET_PORTS: "${BLOCKWART_MONITORING_ALLOWED_TARGET_PORTS:?Set Gatus ports}"
      BLOCKWART_MONITORING_GATUS_SOURCES: "${BLOCKWART_MONITORING_GATUS_SOURCES:?Set Gatus sources}"
      BLOCKWART_MONITORING_GATUS_CREDENTIAL_FILES: "${BLOCKWART_MONITORING_GATUS_CREDENTIAL_FILES:?Set Gatus token paths}"
    volumes:
      - /etc/blockwart/gatus-prod-token:/run/secrets/gatus-prod-token:ro
```

Provision the host token file first. The path in the credential binding must
match the readable mount destination, not the host path. Use the same base
and override together for the [container commands](deployment.md#container-example),
for example `docker compose -f compose.example.yaml -f compose.monitoring.yaml up`.
Recreate the container to apply environment changes; a restart alone keeps
the old environment. For `blockwart-release`, see the separate
[managed layout restrictions](release-workflow.md#changing-a-managed-environment).

## Timeouts and leases

For both service and release monitoring, connect timeout must not exceed total
timeout. The exact lease rule is `lease_seconds * 1000 >= total_timeout_ms + 1000`:
a one-second acquisition safety margin is mandatory. For example, a 20-second
lease does not cover a 19,500 ms total timeout. Invalid combinations fail startup.

## Project GitHub observations

`BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED` defaults to `false`. Explicit manual
`sync_github` also requires the repository record's `sync_enabled=true` and stable
numeric GitHub repository ID. This is separate from public service-release
monitoring; it is neither a scheduler nor permission to write to GitHub.

`BLOCKWART_PROJECT_GITHUB_CREDENTIAL_FILES` is a JSON object, not a
comma-separated list. Each key binds an immutable Project instance, repository
record UUID, numeric upstream repository ID and exact credential reference to
one protected runtime token file. Example shape (replace all identifiers and
paths with approved bindings):

```json
{
  "11111111-1111-4111-8111-111111111111/22222222-2222-4222-8222-222222222222/12345/credential_reference:github-read": "/run/secrets/project-github-token"
}
```

Store that JSON mapping in the environment setting, not the token contents.
There is no global-reference fallback. Recreated Projects, another repository
record, retargeted GitHub ID or changed reference require a new exact binding.
Catalog reference readability is necessary but not authority to read a secret;
the operator binding provides that separate boundary. A required missing or
unreadable token file fails closed. With no credential reference, access is
explicitly anonymous/public-only. See [Project management](project-management.md).

## Example Seed Import

The example catalog seed lives at `seeds/pilot_objects.yaml`. Its hostnames,
addresses, identities, and credential references are fictional. Use only a
**separate, empty, disposable demo database**, never your real catalog.
Set the demo PostgreSQL URL explicitly and verify the target. Follow the
[local bootstrap](deployment.md#local-package-run) only through owner creation
on that database, then import the pilot **instead of** the single host:

```bash
blockwart-seed --seed seeds/pilot_objects.yaml --owner-login example-owner
```

On replay, a seed preserves manually maintained objects. It locks existing
batch objects in ID order before checking preservation and kind changes.
A waiting seed therefore sees references committed by a concurrent
normalization. References must match
the kinds that will actually remain in the catalog. Decisions and Runbooks
may refer forward within the seed, but self-links and supersession cycles
through imported records reject the batch, including cycles via existing peers.

Replaying a `hosts` relationship clears an explicit unassigned marker on the
child. An existing relationship with equivalent normalized metadata is not
counted as new. Conflicting metadata rejects the whole batch without replacing
the existing relationship.

The CLI uses `BLOCKWART_DATABASE_URL` unless `--database-url` is supplied.
It can also print a database summary without importing:

```bash
blockwart-seed --summary-only
```

Use `blockwart-db upgrade` to initialize a **new, empty** PostgreSQL database
before bootstrap. The optional seed flag `--create-schema` uses that same
initializer; it does not create an owner or convert a legacy installation.
Neither the server nor a health probe initializes the schema.

`blockwart-db check` checks the packaged Alembic revision. That marker alone
does not establish graph or [application readiness](deployment.md#liveness-and-readiness).
Run `blockwart-db integrity` for relationship diagnostics and review any
owner warnings. The default `interfaces` and `placements` previews are read-only;
use `--apply` only for reviewed changes after a
[verified backup](deployment.md#backup-and-forward-recovery).

The seed stores credential references only; it must not contain raw passwords, tokens, private keys,
cookies, or `.env` file bodies.
