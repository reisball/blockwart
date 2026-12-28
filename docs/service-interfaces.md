# Service Interfaces

Blockwart keeps three related concepts separate:

- An **endpoint** is a usable service capability such as Web, REST API, MCP,
  HEC, SSH, SMB, a database listener, S2S, metrics, a webhook, or generic
  HTTP/TCP/UDP.
- A **port** is only a technical listener that cannot yet be represented as a
  complete endpoint. A port already present on an endpoint is not stored a
  second time in the normalized view.
- An **access method** describes administrative access. It references an
  endpoint by stable `endpoint_id` and may carry authentication mode,
  credential-reference IDs, and operating notes. Credential values never
  belong in Blockwart.

A principal with `write` on a service maintains its access methods through the
ordinary full-object update. Recording where the credential of one access
method is kept does not need that authority: the service-scoped
`create_credential_reference` capability creates one new `credential_reference`
object and appends it to `access_methods[<index>].credential_references` in one
atomic, ETag-bound call, changing nothing else. The index names the entry of
the stored `data.access_methods` list at the ETag's revision, so access methods
without a stored `id` stay addressable. See
[Service-bound credential-reference creation](auth-rbac.md#service-bound-credential-reference-creation).

## Canonical endpoint

Each normalized endpoint has:

| Field | Meaning |
|---|---|
| `id` | Stable object-local identifier |
| `type` | Capability from the built-in vocabulary or an `x-...` extension |
| `label` | Optional human label |
| `url` or `host` | Reachable address |
| `port` | Optional integer from 1 through 65535 |
| `protocol` | Application protocol such as `https`, `ssh`, or `smb` |
| `transport` | Exactly `tcp` or `udp` |
| `path` | Optional application path |
| `exposure` | `loopback`, `lan`, `vpn`, `internal`, `public`, or `unknown` |
| `health_url` | Optional health target |

When an absolute URL and separate fields disagree, the normalized view
uses the URL's scheme, hostname, path and embedded port. If no hostname
can be parsed (for example, in a JDBC URL), an explicit host is retained.
An empty or root
path clears a previous application path. If the URL omits a port, a
separate port takes precedence over the protocol default. A
host-only endpoint retains its separate fields. The network form displays
its host in the URL field. Submitting that row unchanged preserves the
protocol, port, path and bound access aliases without adding a URL.
For a host or scheme-less URL, editing just the port preserves the explicit
protocol and path, even when the form displays a type derived from the
name or label. Existing host-based access aliases follow the new port.

Editing a normalized URL in the network form refreshes the stored parts
and the aliases of access methods bound to that ID. A submitted port that
still matches the old URL's embedded or default port is treated as inherited
on URL changes. For a scheme-less URL the old type and protocol determine
the previous default. A different separate port is retained if the new URL omits
a port. IDs, labels, exposure and explicit health URLs are preserved.

For an opted-in service, exactly one explicit canonical `health_url` takes
precedence. Without one, monitoring derives `/health` only from exactly one
complete canonical HTTP(S) endpoint origin and port. Ambiguous or incomplete
records remain visible diagnostics and never trigger discovery. See
[Service monitoring](service-monitoring.md).

The built-in endpoint types are Web, REST API, MCP, HEC, SSH, SMB, Database,
S2S, Metrics, Webhook, HTTP, TCP, and UDP. Missing legacy types are derived
only when the protocol proves the capability. An HTTP URL without a declared
business capability becomes generic `HTTP`; it is never guessed to be Web,
REST, metrics, or a webhook.

In the network editor each existing row also offers its stored capability
when it falls outside the five standard choices (Web, REST API, MCP, HEC,
SSH). For example, changing a host's IP does not require reclassifying its
Database or SMB endpoint. New rows still require a type and an address.
The editor keeps an imported address's subnet separate from its scope.
Replacing an IP drops the old subnet and updates the address family if the
row already has one.

A service with endpoints has `interface.state=available`. A known internal
worker with `endpoint_required=false` becomes `not_applicable`. Every other
service without an endpoint is explicitly `incomplete`.
The network editor applies these rules when adding the first or removing
the last endpoint of a service with an explicit interface. Other edits keep
the existing classification. An endpoint bound by ID cannot be removed
while its access method still references it.

## Read and write compatibility

The domain normalizer is pure and deterministic. Agent API and MCP always use
its normalized view, including endpoints promoted from legacy access methods.
The network form keeps sparse UI rows sparse; backend validation still
runs the same contract before each write. The compatibility alias
`access_methods[].endpoint` may remain beside the canonical `endpoint_id`
so existing UI reads do not break.
A bound method resolves by ID first. Its optional alias must match the
referenced URL (or the generated `protocol://host:port` for a host/port
endpoint) on new writes. Generated aliases bracket IPv6 literals once, with
or without a port (for example `ssh://[2001:db8::1]:22`). For upgrades, the
exact former alias (`ssh://2001:db8::1:22`) is also accepted for the same
host-based binding. Reads and full writes use brackets; renaming or linking
a credential reference does not rewrite the stored alias. A different port
still fails validation, and an explicit URL takes precedence.
Only declared endpoints can satisfy explicit bindings;
a URL promoted from another method cannot supply a missing ID. If an
older network edit left a stale alias in storage, reads use the referenced
endpoint without changing the row. Interface normalization reports
`stale_access_endpoint`; applying the interface migration repairs the alias.

Changing a URL in the access form clears that method's previous binding
without editing the listener. The unbound URL resolves to an existing
matching endpoint or is promoted to a new one during normalization.
Promotion derives the capability from the normalized access type: `SSH` and
` ssh ` both yield `ssh` access and an `SSH` endpoint. The aliases `web` and
`api` yield `Web` and `REST API`; `other` yields `TCP`.
The form displays the resolved endpoint even for an ID-only method.
Editing only the authentication mode keeps the original binding without
adding an optional alias. An omitted method type displays as `other` and
remains omitted unless the operator changes the type.

Select **Remove on save** on a saved access method, then save the form.
Clearing a saved row is not a removal; blank new rows are ignored.
Methods with credential references cannot be removed here. Review and
unlink those references in a full-object update first. Removing a method
does not delete a declared endpoint or change other methods' bindings.

## Controlled data normalization

The default command is a read-only dry run:

```bash
blockwart-db interfaces
```

It reports every stable diagnostic and a summary with scanned objects, changed
objects, and diagnostic count. Apply only after reviewing that exact plan and
creating a verified database backup:

```bash
blockwart-db --apply interfaces
```

Dry run and apply build the same plan. If a migrated object still needs a
category or other required metadata after interface normalization, the plan
reports `canonical_record_required` at that object's location. It excludes
that object from `changed` and includes it in `blocked`. Both modes report
`database_interfaces_attention` and exit 1 while any such objects remain,
even with `changed=0`. No metadata is guessed.

**An attention result does not mean rollback.** With `--apply`, eligible
changes and their audit events commit together; blocked rows stay unchanged.
Apply rechecks each planned object's identity, revision and original JSON.
A stale plan or failed write rolls back the entire set of eligible changes.

Classify affected networks and normalize legacy knowledge records first,
then rerun `interfaces` before `placements`. After applying, require a clean
dry run (exit 0 and `changed=0`). See the [operator steps](deployment.md).

The live-data apply is a deployment operation and is deliberately not
automatic during application startup.

## Discovering type constraints and rejected writes

`blockwart.describe_schema` (projection version 10) publishes a `type_contract`
next to each `endpoints[].type` and `access_methods[].type` field. It includes
canonical values, supported aliases, normalization and the omission-only default.
Public writes reject explicit `null` type values; only the domain normalizer
also accepts null for legacy/internal callers.
Endpoint types additionally publish the case-sensitive `x-` extension pattern;
they are not a closed enum. Custom types still require a protocol, either from
the URL or explicitly supplied.

Invalid type strings return `value_not_allowed` with a canonical indexed path
(`data.endpoints[0].type` or `data.access_methods[0].type`) and the published
`interface_endpoint_type` / `interface_access_type` rule. Preview and update use
the same validator. Public details contain no rejected values, object identifiers
or raw exception text. Other interface failures without structured metadata
retain the generic redacted rejection. Rejections do not advance revisions.
