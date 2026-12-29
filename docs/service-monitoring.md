# Service Monitoring

Blockwart supports opt-in per-service health observations. Monitoring is a
catalog read-model input, not a replacement for manual lifecycle management or
an infrastructure discovery system.

This health contract is separate from [public GitHub release
monitoring](release-monitoring.md). A release update is not availability, a
GitHub error is not a service outage, and the two features use different
configuration, observation, lease, status, and runtime-switch contracts.

## Configuration and compatibility

Each application resolves its service and release monitoring settings once at
creation. Catalog, agent and release overview reads use that snapshot, not
subsequent process environment changes. Recreate the application to apply new
deployment settings. Invalid configuration still fails startup.

A service may store this closed document below `data`:

```json
{
  "monitoring": {
    "enabled": true,
    "provider": "builtin_http",
    "interval_seconds": 300
  }
}
```

`enabled` is required once the document exists. `provider` defaults to
`builtin_http`; `interval_seconds` is optional and may be 60 through 86400.
When the override is absent, the current server-wide default applies (300
seconds by default). An absent document is exactly `enabled=false`. Migration
`20260818_0017` does not rewrite catalog JSON, so every existing service stays
byte-for-byte unchanged and disabled after upgrade.

The service detail distinguishes a service that is not monitored from a
configured service waiting for its first check and one whose application's
automatic checks are off. Enabling a service does not start the application
poller. When it is off, ask the operator to enable automatic checks. The
application shows any previous evidence and its timestamps as historical,
not as current health or a promised next check. Effective health is then
`unknown` unless manual maintenance applies. Enabling collection again
re-evaluates the same evidence at its original age. Standalone reads without
an application snapshot cannot infer the application's collection state.

A present malformed monitoring document is not treated like an absent one.
It projects the stable `invalid_monitoring_config` check-error diagnostic with
no provider, interval, target, or observation details. It cannot create or
claim a lease, invoke an adapter, or write an observation. The diagnostic never
includes the rejected value or validation exception; correcting it still uses
the ordinary authorized, conditional service write path.

All writes use the ordinary parent service command. UI writes require browser
CSRF, `write`, and the current ETag. REST and MCP use their existing `write`,
ETag/CAS, schema, secret-rejection, audit, and channel rules. Polling never
updates the catalog row, its revision, business `updated_at`, or object audit
timeline.

## Effective target

Target resolution is pure and deterministic; it never performs DNS, discovery,
port scanning, or path scanning.

1. Exactly one canonical endpoint `health_url` wins.
2. Otherwise `/health` is derived only when exactly one canonical HTTP(S)
   endpoint supplies a complete origin and port.
3. Invalid, incomplete, or ambiguous endpoints produce a stable visible
   configuration diagnostic and no acquisition adapter is called.

The service detail and the read-only `blockwart-db monitoring` plan show the
effective URL and source, or the diagnostic, before the service is enabled.
Only an unauthenticated HTTP(S) `GET` is supported. Redirects are not followed.

## Provider-neutral observations

The canonical observation is independent of acquisition. It contains the
provider identity, observed state, optional HTTP status and latency, stable
redacted error code, last check, last success, and next due time. Storage is
keyed by service object ID, immutable object-instance ID, and provider. A
deleted and recreated object ID cannot inherit an earlier instance's result;
out-of-order observations cannot replace a newer one.

`record_service_observation` is the internal ingestion seam for all adapters.
Its caller supplies both the catalog ID and the concrete immutable object-
instance ID; a delayed delivery for a deleted instance is rejected rather than
attached to a replacement row. The built-in HTTP probe and the Gatus pull
adapter both call that seam and never add vendor payloads to catalog or public
read models.

The Gatus adapter keeps upstream observation time (`last_checked_at`) separate
from the completion of the latest collection attempt (`last_received_at`).
Only newer measurements update the observed state and last success. The
collection outcome and next due time follow receipt. A failed pull keeps the
measurement, and a successful retry clears the collection error without
refreshing old evidence or causing a tight poll loop. See the
[Gatus interval example](gatus-pull.md#choosing-intervals).

For `builtin_http`, a declared `Content-Length` above the configured
[response limit](#outbound-security-boundary) produces `check_error` with
`response_too_large` before status classification, even for HTTP 200.
Otherwise the built-in probe normalizes results as follows:

- 2xx: `healthy`;
- 5xx, timeout, connection failure, DNS failure, or TLS validation failure:
  `down`;
- redirect, 4xx, invalid target, policy denial, or other bounded probe problem:
  `check_error`;
- before the first observation, or once evidence expires: effective `unknown`.

A full local DNS resolver queue yields `check_error` with `probe_failed`.
The probe did not reach the service, so this is not an observed outage.

Evidence expiry is calculated from `last_checked_at` plus the effective interval
and deterministic jitter. `next_due_at` is the acquisition schedule, calculated
from acquisition time; it is not an evidence-validity deadline. For Gatus, stale
upstream evidence may already be unknown before the next acquisition is due.

The last observed state stays available when stale. Manual catalog
`maintenance` always wins in the effective health display, without deleting or
hiding the observation. A diagnostic check error does not assert that the
service is down.

Readable services receive this same provider-neutral projection in the catalog
state/detail UI, REST v1, Agent context, and MCP. Discover-only stubs never
receive the configuration, target, observation, freshness, timestamps, count,
or an indication that a row exists. Concealed and absent objects retain the
existing indistinguishable behavior.

The catalog-wide attention view consumes exactly this projection; it adds no
provider-, instance-, or vendor-specific rule of its own. A disabled service is
"not monitored" there rather than an incident, declared maintenance stays
authoritative, and a pending or stale observation stays `unknown` or `stale`
instead of becoming a healthy claim. See `attention.md`.

## Reading service health

Use `POST /api/v1/object-contexts` or `blockwart.get_object_contexts` with
`{"object_ids":["svc-a"],"projection":"context","fields":["monitoring"]}`.
The same fields appear in full reads. The browser's monitoring panel and
[relevant attention rows](attention.md#compare-service-health-in-one-read)
show the comparison without running another check.

- `monitoring.manual_health` is the recorded assessment. Its time and author
  are not recorded separately; neither the last edit nor documentation
  verification dates the assessment.
- `monitoring.collection` distinguishes a service configured for checks
  (`active`), a service not enabled (`disabled`), application collection off
  (`paused`) and a malformed configuration (`invalid`). Active is not proof
  that a check ran. Inspect diagnostics, `state` and `freshness`.
- `observed_state` and `last_checked_at` describe the last matching result.
  `state` is the usable check state now. Even a fresh retained Gatus result
  can coexist with a failed acquisition (`state="check_error"`).
- `effective_health` is the service read's top-level `health`.
  `effective_health_source="manual"` means declared maintenance or a known
  manual assessment with monitoring off. **Healthy** then does not indicate
  a successful check. `observation` means a current measured verdict;
  `unknown` means there is no effective verdict. With monitoring enabled,
  paused, stale, pending or failed checks yield unknown unless maintenance
  takes precedence.
- `health_disagreement` is true only for opposites: manual `down` versus a
  fresh current `healthy` check, or manual `healthy` versus a fresh current
  `down` check. False does not imply agreement: unknown, degraded, maintenance
  and unavailable verdicts are not compared. No value is copied or corrected.

Top-level `status` is for legacy clients. It combines **lifecycle and manual
health**: retired maps to deleted; planned or active with manual down or
maintenance maps to inactive; other active services map to active. Thus an
active, manually down service with a fresh HTTP 200 remains absent under
`operational_only=true`. Omit that filter when reconciling health. The
`health` filter still uses effective health. Release monitoring is independent.

## Outbound security boundary

No target is allowed by default. Set `BLOCKWART_MONITORING_POLLER_ENABLED=true`
and permit the destination. With Compose,
[pass the settings explicitly](config.md#compose-overrides). HTTP and HTTPS
are the only schemes.

Use `BLOCKWART_MONITORING_ALLOWED_TARGET_NETWORKS` with
`BLOCKWART_MONITORING_ALLOWED_TARGET_PORTS` for CIDR-based authorization. For
built-in HTTP(S) checks to a public service with a changing IP, configure a
comma-separated list of exact DNS names and ports instead of maintaining a
CIDR for each address. For example:

```dotenv
BLOCKWART_MONITORING_ALLOWED_TARGET_HOSTS=status.example.invalid:443
```

The hostname rule matches a fully qualified ASCII DNS name (case-insensitive,
with an optional final dot) and that one port, even when the port is not in the
CIDR port list. Use ASCII Punycode labels for internationalized names. Wildcards,
IP literals, URLs, and implicit ports are not accepted. A rule covers both HTTP
and HTTPS on its specified port; only HTTPS uses TLS certificate validation.
The probe resolves that name anew for every check, without a resolver search
suffix. An address change needs no Blockwart restart or configuration edit.
The rule authorizes only answers consisting entirely of public unicast
addresses. An unrelated name on the same IP, another port, or a nonpublic DNS
answer must independently pass the CIDR and port policy. The two rules cannot
be combined to permit different addresses in the same DNS answer. Catalog data
cannot grant either permission, and Gatus pull still uses only the CIDR policy.
Redirects are never followed.

Every DNS answer is checked. If any returned address is denied, the complete
target is denied. One validated address is selected deterministically and used
directly for the socket; the original hostname remains the HTTP `Host` value
and HTTPS SNI/certificate-validation identity. The client never resolves the
hostname again between validation and connection.

Loopback, link-local, private, reserved, multicast, unspecified, documentation,
benchmark, carrier-grade, unique-local, and metadata ranges stay blocked under
a broad allow such as `0.0.0.0/0`. An operator must explicitly name the
special-purpose range or a narrower subnet. Use the smallest required CIDR and
port set.

The built-in adapter attaches no authorization, credential, cookie, or caller
header and reads no response body. It still checks the final response's
`Content-Length` against `BLOCKWART_MONITORING_MAX_RESPONSE_BYTES` (default
65536 bytes). The Gatus boundary may attach only the credential file bound
to its exact runtime source identity and reads only a bounded status body.
Both use no environment proxy, send `Connection: close`,
enforce bounded connect and total deadlines plus response-header limits, and
store no header, body, resolver text, socket text, TLS text, exception text, or
upstream error string. Public and operator results use only controlled codes.

The HTTP readers wait for a final status after informational responses such as
`103 Early Hints`. All response header blocks share the same 32 KiB and 64-field
limits. Each read uses the time left on the original deadline, even when the
peer keeps sending bytes. A protocol switch (`101`) or EOF before the final
headers fails the check. The built-in probe stops at the final header terminator.

## Scheduling and operations

When `BLOCKWART_MONITORING_POLLER_ENABLED=true`, each web process runs a small
due-check loop. A database lease keyed by service instance permits one effective
check even with multiple web processes. Lease acquisition uses a conditional
write on PostgreSQL. A process performs at most the configured
checks per pass and uses bounded local worker concurrency. It commits the
catalog/lease read before network I/O. A process never claims more checks than
its worker slots, and renews each still-live lease immediately before
acquisition, so local queueing cannot let a claim expire behind another check.

New or newly selected polling configurations receive a jittered first due time.
The schedule and observations survive process restarts, so startup does not make
every enabled service immediately due. Expired leases are recoverable after a
worker failure. Observation due times use deterministic bounded jitter. Every
pass reconciles both the observation and lease from the current effective
interval, including a changed server default for services without an override;
shorter and longer intervals therefore take effect before the next claim.
Configuration and the reconciled due time are checked again after claim to
close a multi-process stale-row race. A disabled service, changed provider,
deleted instance, malformed configuration, invalid target, or not-yet-due
observation cannot use a stale claim to discover another target.

Inspect without writes or network traffic:

```bash
blockwart-db monitoring
```

The plan shows `due_at` only when the stored lease matches the current service
instance, provider and effective target. After a target change or recreation
under the same service ID, `due_at` is `null` until the scheduler reconciles
the lease. The dry run does not reschedule checks.

Run one bounded due pass under the same opt-in configuration:

```bash
blockwart-db --apply monitoring
```

The apply command does not enable the poller, widen the allowlist, change a
service configuration, or force a not-yet-due check. Use it only as an
operations diagnostic while normal web polling is stopped or understood.

For an incident affecting one service, disable its monitoring through the
ordinary conditional service write. **For `blockwart-release`, do not edit
the environment file in place**: follow the
[managed environment procedure](release-workflow.md#changing-a-managed-environment).
On other deployments, pause all automatic service checks by setting
`BLOCKWART_MONITORING_POLLER_ENABLED=false` and recreating the affected
application processes with that setting.
Preserve the database and stable logs, inspect `blockwart-db monitoring`,
then correct the exact service target or deployment allowlist. Do not widen
networks to silence `policy_denied`.
Expired leases recover automatically; deleting lease or observation rows is not
a normal recovery step.

Revision `0017` adds only `service_observations` and
`service_check_leases`. Revision `20260824_0020` widens their provider/error
constraints for Gatus and adds nullable `last_received_at`. These historical
changes precede the [0.3 migration](graph-migration.md). Preserve monitoring
data during [forward recovery](deployment.md#backup-and-forward-recovery).

## Target-bound evidence (Refs #269)

Observations and poll leases carry a SHA-256 fingerprint of the effective probe
URL, or the Gatus source/group/endpoint and deployment-bound status URL. Intervals,
labels and credential rotation are excluded. The digest and private source URL
are never added to public projections. Migration `20261022_0029` adds nullable
columns without rewriting old evidence; unbound old evidence remains pending until
a matching check is acquired, and its schedule is reconciled with initial jitter.

A projection uses only evidence matching the current effective target. A target
change resets an idle lease to the initial schedule; an already running old check
keeps its lease until completion/expiry, but cannot publish success for the new
target. Every scheduler request captures its fingerprint before network I/O and
passes that same value to ingestion. Ingestion refreshes/locks the catalog row and
rejects a different current target. Different targets do not share their evidence
or success timestamps even if upstream timestamps run backwards between them.

`record_service_observation(..., target_fingerprint=...)` is required for delayed
or asynchronous adapters. Omitting it is a trusted synchronous injection seam
that binds to the current configuration, not a safe way to submit queued results.
Polling and invalidation update only monitoring tables, never catalog revisions,
business timestamps or audit events. Deploying this additive schema requires the
usual separate rollout decision; this change does not modify live configuration.

### Atomic target validation and reconciliation

Observation ingestion revalidates the catalog instance and revision inside its
`INSERT ... SELECT` statement so late target-A ingestion cannot replace
already committed target-B evidence. If the validated catalog snapshot changed,
the statement writes nothing and ingestion returns `None`. A concurrent label or
interval edit may conservatively discard one in-flight result; the next check
recovers normally without changing the catalog revision or audit trail.

Lease rebinding is a conditional database update, guarded by the previously read
provider/target and an expiry check evaluated at write time. A stale reconciler
cannot clear a live claim committed by another worker after candidate selection.
Both health and release schedulers also check expiry in the cleanup
`DELETE`: if a service is re-enabled and claimed during reconciliation,
cleanup preserves the new owner's lease. See `test_monitoring_target_races.py`
and `test_monitoring_leases.py` for the PostgreSQL concurrency cases.
