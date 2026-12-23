# Security Policy

The Blockwart catalog stores operational knowledge and credential references,
not credential values. The explicitly configured credential safe stores values
only in its internal OpenBao backend and transports them through dedicated
UI/REST/MCP operations; see [Credential safe](credential-safe.md). Values never
enter catalog JSON, object history, search, exports or audit details.

The global secret-shape validator runs before the fixed catalog object-schema
registry and cannot be disabled by a kind or field declaration. The registry
also refuses to declare raw secret/value paths; see `object-validation.md`.
Common database, cache, queue, and broker connection-string shapes are rejected
as secret-like values even when they do not visibly include a password.

Agents may read authorized canonical records through API/MCP. Generic catalog
operations do not resolve safe values. The explicit credential-safe operation
may accept or reveal values under the existing content-write/content-read
permissions, respectively; metadata rights alone do not authorize either.
Only use that operation when the receiving client, agent/model provider and
conversation are approved to handle the values. Client transcripts, provider
retention and host-side recording are outside Blockwart's control: catalog
nonpersistence and `no-store` do not prevent them. Never put real credentials in
issues, Markdown, exports, test fixtures, logs or screenshots, or inject them
into unrelated prompts.

Credential-reference catalog records retain these handling defaults:

- `secret_value_stored: false`
- `handling_rules.telegram_allowed: false`
- `handling_rules.markdown_secret_allowed: false`
- `handling_rules.agents_may_read_value: false`

These catalog handling hints are not safe authorization grants or an enforcement
mechanism for external clients. Safe operations use the existing effective
reference-content permissions; they do not silently rewrite handling metadata.

Creating credential-reference metadata for one service is delegable without
catalog-wide authority. The service-scoped `create_credential_reference`
capability, carried by the narrow `credential_reference_creator` grant role,
`owner`, and `catalog_owner`, authorizes exactly one atomic command: create one
disconnected reference and append it to one access method of that service. It
implies no service editing, placement-child or root creation, or access to a
secret store or target system, and no existing role gains it except the
all-permission `owner` and `catalog_owner`. The same secret-shaped key and value
rejection, credential-reference raw-value rule, reference readability, audit,
ETag, idempotency, and rollback guarantees apply; an existing or already
referenced ID is refused rather than reused. See
[Service-bound credential-reference creation](auth-rbac.md#service-bound-credential-reference-creation).

The authentication foundation uses Argon2id password hashes, hashed opaque
browser sessions and service tokens, one-time login challenges, session-bound
CSRF validation, revocation, expiry, and a separate security-event stream.
Plaintext credential material must never enter logs, audit details, catalog
database rows, command-line arguments, or generated documentation. Explicit safe
transport and protected backend/control storage are separate from that catalog
persistence prohibition. See
`auth-rbac.md`.

Human login under `/auth` is non-persistent by default: its server-side session
expires absolutely within one hour, and its identity and CSRF cookies contain
neither `Max-Age` nor `Expires`. The explicit localized **Keep me signed in**
choice uses one validated server-configured lifetime (30 days by default) for
the stored absolute expiry and both persistent cookies. It is bounded,
non-sliding, and never accepts a client TTL or expiry. Missing, extra,
duplicated, or manipulated form values cannot weaken `Secure`, `HttpOnly`,
`SameSite=Strict`, or `Path=/`, and cannot create an unbounded session. Both
modes retain the one-time login challenge, session-bound CSRF, rate limiting,
revocation, stale-cookie clearing, and `no-store` response behavior. Redacted
security events distinguish standard and remembered issuance and revocation
without storing any session, cookie, CSRF, password, or hash value.

Catalog reads are authenticated and object-authorized across UI, REST, Agent
API, and MCP. No-discover objects are concealed and discover-only objects use
a strict safe stub. Catalog and grant commands are also object-authorized.
The explicit global `catalog_viewer` role enters only this shared policy and
contributes exactly `discover` and `read` over current and future objects.
Object grants remain additive. It grants no mutation, access management,
platform administration, credential administration, or token administration;
platform admin, authentication, or token possession alone grants no catalog
visibility. Each request resolves current database role state, and cursor policy
fingerprints reject reuse after assignment or revocation. Existing field-level
secret redaction and no-discover concealment remain downstream of the same
policy.
For Project, Decision and Runbook replacements, submit the visible links
unchanged when editing other fields. Preview and update restore filtered links
from the ETag-matched record, preserving list order and scalar successors.
An empty visible list may also be omitted. Changes to a filtered field or a
kind change that would discard it are rejected. Explicitly submitted links
still require target read access, even if the target is discoverable. Required
input fields remain subject to schema validation before preservation.

The ETag-bound object-update preview requires effective `write` on the exact
object and applies the same concealment, validation, and strong-precondition
policy as the real update. Its bounded diff redacts secret-shaped values and
typed identities the caller cannot read from the published representation.
Canonical comparison happens before that lossy rendering: stored protected
values remain collapsed in digest material, while distinct caller-supplied
proposals bind distinct semantic digests without disclosing a stored target
identity. A valid or object-denied preview writes no catalog, authentication
timestamp, security-event, audit, idempotency, relationship, or sequence state
and creates no later-apply guarantee.
The known-ID batch context read (`POST /api/v1/object-contexts` and
`blockwart.get_object_contexts`) applies the same policy per requested ID:
readable objects return the full detail, discover-only objects return the
strict stub, and concealed or missing IDs return an indistinguishable
concealed placeholder carrying only the requested ID. The batch is bounded to
20 IDs, never becomes an existence oracle through status, text, counts, order,
or metadata, and performs no batch write or recursive graph expansion.
Production identity bootstrap, persistent services, and infrastructure exposure
require their dedicated rollout and approval. Browser identity, challenge, CSRF,
and clearing cookies are always `Secure`; deploy the browser surface only behind
an explicitly trusted HTTPS reverse proxy that adds HSTS.

The packaged host-side release controller has a separate non-secret evidence
boundary. Its immutable bundles and reports contain only source, image,
artifact, schema, gate, pointer, backup-digest, and rollback evidence. Runtime
paths, environment-file locations or values, database content, private
endpoints, credentials, and process output are excluded. Host state, backup,
data, and optional environment files must be owned and protected; layouts and
bundle artifacts reject symlinks and digest drift. Candidate containers mount
only a restored SQLite copy and have no network. Image builds use an extracted
exact-commit archive rather than the host checkout, excluding ignored private
files. Daemon inspection verifies the effective mounts, ports, restart/network
policy, and environment without emitting their values. A failed rollback gate
stops and removes the unverified restored service while retaining evidence.
Post-verification hooks use
explicit argv and allowlisted non-secret context and are not an authorization
to rewrite external client/agent configuration. See
[`release-workflow.md`](release-workflow.md).

Object comments use the same object policy and global secret detector. Their
Markdown source is stored exactly, but browser HTML is produced only through a
CommonMark parser with raw HTML disabled and an independent sanitizer. Images,
embedded media, scripts, styles, event handlers, and unsafe link schemes never
become active content. Audit and idempotency records contain comment IDs and
redacted technical metadata, never comment bodies. See `object-comments.md`.

Comment origin is authenticated provenance. A server-stored service-token
audience binds a token to `api` or `mcp` comment writes, so the client-controlled
channel header alone cannot claim MCP origin. Audience does not grant catalog
access; normal `read` and `write` policy remains mandatory.

Opt-in service monitoring is an outbound SSRF boundary. It is disabled by
default and uses empty destination allowlists. Every DNS answer must pass the
same authorization rule before an address is pinned for the connection. Broad
CIDRs do not unlock the policy's explicitly protected ranges, including
loopback and link-local addresses. Deployment-only exact hostname and port rules
are limited to the built-in HTTP(S) probe and cannot authorize nonpublic
addresses. The original hostname is used for HTTP Host and, for HTTPS, for SNI
and certificate validation. Both adapters reject
redirects, ignore environment proxies and expose only stable redacted errors.
The `builtin_http` probe sends no credential or cookie
and reads no body. The `gatus` pull adapter instead reads a bounded status body
and may send a Bearer token from a protected runtime file bound to that exact
deployment-configured Gatus source; catalog data cannot choose the URL, file
or credential. Raw bodies and token values are never stored or returned. See
[Service monitoring](service-monitoring.md) and [Gatus pull](gatus-pull.md).

For Project, Decision and Runbook replacements, use the full object read's
`links_tag` as `If-Links-Match` (MCP: `if_links_match`) alongside its strong
ETag on both preview and update. This additional condition covers the visible
declared links, not hidden targets. It is required to remove or replace visible
links; older clients can still preserve or add them. On HTTP 412 reload and
reconcile the edit rather than retrying the old payload with fresh conditions.

To repair a legacy reference list containing invalid text, include the
canonical list explicitly in the API or MCP replacement, even if it matches
the visible list (including `[]`). Sending both current conditions with this
list confirms removal of invalid text. A concealed typed target prevents
this repair. Structured forms cannot confirm removal of undisplayed text.
For invalid legacy text in a singular successor field, supply a valid
replacement link with both conditions. Omission does not authorize removal.
Preview marks the old field as redacted and the audit records an invalid-text
marker, even when the visible list is unchanged. Neither includes the old text.

## Repairing unreadable catalog data

An invalid JSON document or a non-object root is not evidence of a typed
reference. Deletion and kind changes still fail with HTTP 409 if the reference
scan cannot establish absence. The conflict reports an incomplete check
separately from any confirmed references. The scan covers catalog objects and
current records of live projects, including when binding a new credential
reference to exactly one location. It includes pending additions and edits
and excludes pending deletions in the same transaction without flushing them
during the check. Relationship writes also fail closed if a
required graph endpoint cannot be validated. These errors do not name the
unreadable rows.

Use the authorized needs-attention view (`record_corrupt`) to locate affected
catalog objects, or involve an operator with access to the affected records.
UI section edits return HTTP 409 when the read projection is empty due to
unreadable data, invalid provenance or a schema violation. Seed imports also
refuse to overwrite corrupt import-managed objects, even for same-kind updates.
For a full replacement:

1. Read `GET /api/v1/objects/{object_id}` for the current strong ETag. Obtain
   the complete replacement from a trusted source; the empty read projection
   is **not** a backup.
2. With object `write` permission, preview the validated same-kind replacement
   via `POST /api/v1/objects/{object_id}/update-preview`, then send the same
   body to `PUT /api/v1/objects/{object_id}`. Use the original ETag as
   `If-Match` on both requests. For an unreadable project, decision or runbook,
   also send the current read response's `links_tag` as `If-Links-Match` on
   both requests to explicitly confirm replacing the unreadable document.
   Normal schema, target access and relationship
   checks still apply. A stale revision requires a fresh read.
3. Check the new revision and retry the blocked operation. The `update`
   audit records the actor, revisions and `repaired_corrupt_data` marker,
   never the unreadable document.

For unreadable `credential_reference` data, repair also requires
`write_reference_content` and an explicit `data.reference` object. Omission
cannot safely preserve unknown content and is refused even for owners.
Use `{}` only to deliberately clear a locator. The repair audit omits the
replacement locator. Repair does not read or modify credential-safe values.
