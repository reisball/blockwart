# Update only a service's reported running version

Use this command when the only change is
`data.service_information.running_version`. It changes catalog metadata, **not**
the installed software. It never deploys anything, fetches a release, starts a
probe or changes the monitoring configuration. The [release comparison](release-monitoring.md)
can reflect the new value against an existing observation.

## Read, preview, apply, verify

The single MCP tool is `blockwart.service_version`. Its contract also appears
in `blockwart.describe_schema` with `kind="service"`, `sections=["object_fields"]`
under `kinds[].service_version_update`. MCP publishes a flat argument list
and validates the action before contacting the API. For `read`, pass only the
action and a bare object ID. For example:

```json
{"action":"read","object_id":"billing"}
```

The response contains only the ID, revision, strong object ETag, write
capability and the bounded current value. For example:

```json
{"object_id":"billing","revision":7,"etag":"\"rev-7\"","can_write":true,"running_version":{"state":"value","type":"string","text":"v1.0.0"}}
```

With write permission, copy the returned ETag **including the quotes**.
Preview the change and check the diff. If it is the intended change, submit
the same arguments with only the action changed:

```json
{"action":"preview","object_id":"billing","if_match":"\"rev-7\"","running_version":"v1.1.0"}
```

```json
{"action":"apply","object_id":"billing","if_match":"\"rev-7\"","running_version":"v1.1.0"}
```

Apply returns the bounded read shape plus `changed`. Repeat `read` to verify
the actual revision and value. The preview does not reserve anything. If the
object changes, **stop and re-read**; do not retry automatically or use the
predicted result ETag as a precondition.

### Equivalent [v1 API](api-v1.md)

- `GET /api/v1/objects/{object_id}/service-version` requires object `read`.
- `POST /api/v1/objects/{object_id}/service-version-preview` requires object
  `write` even though the operation is read-only.
- `POST /api/v1/objects/{object_id}/service-version` applies with object `write`.

Both POSTs require the current `If-Match` header and exactly one JSON field,
e.g. `{"running_version":"v1.1.0"}` or `{"running_version":null}`.
Every successful response includes the object `ETag` header (the **base**
ETag for preview). Missing preconditions return 428, stale or weak tags 412.
A concealed or missing object returns 404; insufficient permissions on a
discoverable object return 403. A non-service returns 409. Invalid bodies
and extra fields return 422.

## Semantics

- Set a nonblank string of 1–64 characters, stored as supplied. No catalog
  references or secrets. No path, health, grant, relationship, credential or
  other document fields are accepted.
- Explicit JSON `null` removes only the version key. Omitting the argument is
  invalid. Setting creates a missing `service_information` object; clearing
  neither creates that object nor removes it when empty.
- The value uses the standard preview representation: `state` is `absent`,
  `value`, `redacted` or `truncated`; only `value` and `truncated` carry text.
  Legacy values can exceed the 120-character
  display bound. Never copy a clipped value as the new version.
- Preview uses the ordinary full-update planner and redacted diff, including
  `/data/service_information/running_version` and any provenance changes.
  The server carries forward the existing provenance header: a material edit
  sets manual override and clears prior verification. It preserves manual
  health (not observed health), other data, references and links. Apply
  revalidates the object and ETag, advances the revision once and records
  the ordinary update audit. Setting the same value or clearing an absent
  key is a no-op (`changed=false`, no revision or update audit). This also
  leaves older, sparse provenance headers untouched. A real change can add
  the missing optional fields with their default values in the preview and write.
- An invalid information container, a structured or reference-valued
  legacy version, or an edit that would normalize unrelated fields needs
  explicit review via the full workflow. Older clients can continue using
  `update_object` and `PUT /api/v1/objects/{object_id}`; those still require
  a complete replacement, **not** a partial object.

[The synthetic comparison](../tests/test_service_version_update.py) adds
58,000 bytes of unrelated history. It measures serialized request and
response bodies, checks the narrow payload sizes do not grow, and compares
the narrow and ordinary preview responses byte for byte.
