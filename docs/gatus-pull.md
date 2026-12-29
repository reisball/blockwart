# Gatus pull adapter (`provider="gatus"`)

The Gatus adapter reads current endpoint evidence from a deployment-bound
Gatus status API. It uses the same provider-neutral observation, freshness,
maintenance, REST, Agent, MCP, UI, attention, revision, and audit contracts as
the built-in HTTP provider.

## Service identity

Catalog data contains only a closed, bounded identity:

```json
{
  "monitoring": {
    "enabled": true,
    "provider": "gatus",
    "interval_seconds": 300,
    "gatus": {
      "source": "prod",
      "group": "core",
      "endpoint": "api-gateway"
    }
  }
}
```

`source` is a stable lowercase deployment identity, not a URL. `group` is
required and may be empty to select an ungrouped Gatus endpoint. `endpoint` is
the exact Gatus endpoint name. Extra, partial, URL-shaped, credential-shaped,
or over-bound fields are rejected. The service UI edits and round-trips all
three fields, including while another provider is selected.

## Runtime source registration

Enable the service poller, allow the **Gatus API** address and port, and bind
the source identity to its status URL. For the service above, suppose the
Gatus host resolves only to `192.0.2.10`. Replace the example hostname, CIDR
and token path with the approved values for your deployment:

```dotenv
BLOCKWART_MONITORING_POLLER_ENABLED=true
BLOCKWART_MONITORING_ALLOWED_TARGET_NETWORKS=192.0.2.10/32
BLOCKWART_MONITORING_ALLOWED_TARGET_PORTS=443
BLOCKWART_MONITORING_GATUS_SOURCES=prod=https://gatus.example.invalid/api/v1/endpoints/statuses
BLOCKWART_MONITORING_GATUS_CREDENTIAL_FILES=prod=/run/secrets/gatus-prod-token
```

Gatus ignores hostname rules. The port and **every** resolved address must
pass the CIDR and port policy or the check reports `policy_denied`. For
containers, use the [Compose override and read-only mount](config.md#compose-overrides).

The registry accepts at most eight exact `name=value` bindings. Source names
must be unique; credential-file names must match a declared source; paths must
be absolute; and every URL must pass the bounded HTTP(S) admission rule.
Malformed, duplicate, or cross-source declarations stop startup. A catalog
service cannot provide or override a URL, and there is no default or fallback
source.

The credential-file setting contains a path, never a credential. Its bounded
value is read at acquisition time, attached only to that source's request, and
never stored, projected, logged, placed in an exception, or included in
OpenAPI. A declared but missing, unreadable, empty, oversized, or invalid
credential file fails closed without sending an anonymous request. Omit the
credential-file binding only for a deliberately unauthenticated source.

## Selection and time semantics

On each ordinary due check the adapter reads the bound status API and selects
exactly one entry by `group` plus endpoint `name`. Gatus can omit an empty
group, so a missing field or `""` matches an ungrouped endpoint. An explicit
non-string group never matches. Zero matches are missing; multiple matches
are ambiguous. Inside that entry it chooses the latest valid
result by its aware RFC 3339 `timestamp`, independent of list order. Results
that disagree at the same latest timestamp are ambiguous. Numeric offsets
require hours 00–23 and minutes 00–59. An invalid offset such as `+00:60`
is discarded before comparison, not rounded into another hour. If no usable
timestamp remains, the check reports `check_error` with `invalid_observation_time`.

A matched `success=true` maps to `healthy`; `success=false` maps to `down`.
Only canonical bounded HTTP status and latency values are retained. Upstream
payload fields never enter a public projection.

The result timestamp is `last_checked_at`: the instant the evidence is about.
`last_received_at` records when Blockwart finished the latest collection
attempt. A repeated or older snapshot advances the schedule but does not
replace a newer measurement or change its age, latency, HTTP status or last
success. Invalid, naive or materially future-skewed timestamps are rejected.

### Choosing intervals

Choose a Gatus check interval short enough to produce new measurements
between Blockwart pulls. For example, check every 10 seconds in Gatus and
pull every 60 seconds in Blockwart when a minute between pulls is acceptable.
Allow for transport delay and jitter. The Blockwart interval determines both
the evidence lifetime and the collection cadence, but they start at different
instants. A shorter source interval reduces the likely gap; a longer polling
interval alone cannot guarantee continuous freshness.

With a 60-second interval and zero jitter, a result measured at 11:59:10 UTC
and received at 12:00:00 is already 50 seconds old. It is current through
12:00:10, but the next pull is due at 12:01:00. The service detail shows
both deadlines and highlights this gap. At 12:00:11 the effective state is
`unknown`, not `down`. Reading the same result at 12:01:00 moves the next
pull to 12:02:00 without making that measurement current again.

## Failure and network semantics

DNS, connect, TLS, timeout, HTTP, framing, size, parse, and mapping failures are
source-acquisition `check_error` results. They project effective `unknown` and
never claim that the monitored service is down. Only a valid matched Gatus
result can produce `healthy` or `down`.

For Gatus, `error_code` describes the latest collection, independently of
`observed_state`, `last_checked_at` and `freshness`. A timeout retains the
last measurement; if none exists, its timestamp stays empty. A current
collection error appears in attention at the failed attempt's time. A
subsequent successful collection clears that error even if it returns an
older measurement. Expired evidence then remains `unknown` until a current
measurement arrives. A pre-existing failure timestamp is not treated as an
upstream measurement; previously overwritten evidence cannot be reconstructed.

The deployment allowlist is still deny-by-default. Every DNS answer is policy
checked, one permitted address is pinned for the socket, and the original host
remains the HTTP Host and TLS SNI/certificate identity. The client follows no
redirect, uses no proxy, closes every connection, and bounds DNS, connect,
total time, response headers, body bytes, endpoint results, and credential
bytes. Errors are stable redacted codes.

Only the final HTTP response supplies the status payload. If a fixed-length
body ends before its declared `Content-Length`, the pull records a collection
error even if the bytes already form valid JSON. The previous measurement and
its last success time stay unchanged.

See [Service monitoring](service-monitoring.md) for the shared observation and
scheduling contract.
