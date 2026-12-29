# Relationship Integrity

Blockwart stores every cross-object graph edge as one directed relationship. The registry in
`blockwart.domain.relationships` is the canonical vocabulary:

| Type | Direction |
|---|---|
| `hosts` | `host → system`, `host → service`, `system → service` |
| `operations_runbook_for` | runbook → host, system or service; one responsible target at most |
| `depends_on` | asset → asset; the source depends on the target |
| `supports` | service → service |
| `feeds` | service → service |
| `exposes` | service → service |
| `documents` | runbook, decision, or project → any catalog kind |
| `uses` | any catalog kind → any catalog kind |
| `related_to` | any catalog kind → any catalog kind |
| `attached_to` | host or system → network-device; device → host, system, network-device or device |
| `uplinks_to` | network-device → network-device |
| `member_of` | host, system, device or service → network segment |
| `routes_via` | host, system, device or service → network gateway, router or service |

`provides` is obsolete placement storage and is not an allowed type.

## Machine-readable contract

`blockwart.domain.relationship_projection` projects this registry as a
JSON-safe contract. It is generated from the same rules that validate every
write, so no boundary keeps a second relationship list. The projection
publishes:

- the closed `relation_types` vocabulary, exactly the registry;
- per type the accepted `directed_pairs` of endpoint kinds — for `hosts` those
  are narrower than the endpoint kind sets, so the pairs are the contract;
- the endpoint predicate by name and description, with
  `decidable_from_request: false` and the published network-device category
  vocabulary where a predicate additionally reads stored endpoint data;
- the type-dependent metadata fields, their JSON types, bounds, enums, and the
  JSON Schema of each type's metadata document;
- the declared graph rules of each type;
- the revision, replacement, and no-op semantics of the commands; and
- the rejection catalog with the stage that decides each code.

It never contains a stored object, edge, metadata value, or category of a
concrete record. `blockwart.describe_schema` publishes it under
`relationships`, `/api/v1` publishes the same generated shape in its OpenAPI
document for `V1RelationshipCommandIn` and `V1AttachedDeviceCreateIn`, and
`docs/mcp.md` and `docs/api-v1.md` describe the boundary behavior.

## Catalog detail forms

Choose **Relationships → Add** on a writable object. Each action lists only
readable, valid peers that match the registered direction, kinds and endpoint
predicate. For example, a project can document an asset; a network segment
cannot host one. Select the child on a host or system, or the parent on an
unplaced service. Placement requires ownership of the child and permission
to create children on the parent. An Operations Runbook assignment needs
ownership of both endpoints and can extend inherited responsibility.

Already recorded simple links are omitted. Attachment and uplink forms can
also replace link metadata; network paths have separate whole-list editors.
If no target is eligible, the form explains this without naming hidden objects.
The write command rechecks permissions, revision and graph constraints,
including cycles through objects outside the visible graph.

### Correcting a catalog link

On the source object's **Relationships** panel, expand **Remove relationship**
and check the direction, both typed references and the effect before confirming.
**Cancel** returns to the detail view without writing. Removing a dependency
changes the paths used by impact analysis, not a service's component links.
Other paths between the objects may still exist. You can also detach an
attachment from its parent. Removing a membership or route link removes the
entire list for that pair. These are catalog changes, not device commands.

The form submits the exact triplet and the displayed object's revision.
A successful removal records the change and advances both endpoint revisions.
After a conflict, reload and inspect the current link before retrying.
Placement has no standalone removal: the child would be left without its
parent and could lose inherited access.

The relationship delete command matches only the directed triplet. If legacy
metadata cannot be read or validated, deletion returns empty metadata and the
audit event marks `metadata_invalid: true` without copying the invalid content.
The normal permission, revision and Owner-coverage checks still apply.

### Changing a recorded placement

Assigning a previously unassigned child removes its explicit placement marker
in the same revision as the new `hosts` edge. The relationship audit records
the transition from unassigned to assigned. Creating a child with a parent
stores it as assigned from its first revision.

On the **system or service** that has already moved, open **Relationships →
Change placement** under its incoming `hosts` link. Choose a new host (or, for
a service, a system) and select **Preview placement change**. This changes
nothing. Check both typed parent references and the inherited grants that
would be removed or added. Counts are by role and scope, once per grant on
the moved object, only for sources where you can manage access. No visible
changes does not guarantee unchanged access. Other grants can overlap, and
direct grants are not edited. Placement descendants and linked Operations
Runbooks may also gain or lose inherited access.

**Cancel** leaves the placement untouched. **Confirm placement change**
rechecks authority on the original graph and verifies the preview against
the current child, both parents and grant reach. If the preview is stale,
reload and preview again. You need effective Owner on the child or global
Catalog Owner, write on the old parent and permission to create children
on the new one. See [placement authorization](auth-rbac.md#existing-object-placement-is-an-access-boundary-mutation).

The catalog replaces only the incoming placement in one transaction. Each
endpoint's revision advances once. The child's `placement_move` audit event
records the old and new edges and binds both parents to the history check.
If the move removes your own read access, the UI returns to the old parent.
No machine is moved and no hypervisor is contacted.

## Dependency storage

`depends_on` is the only storage for the generic upstream/downstream dependency graph. If
`service:a depends_on service:b`, `service:b` is upstream of `service:a`. The Agent API derives
the reciprocal downstream view from the same relationship.

Alembic revision `20260724_0004` converts legacy `data.dependencies.upstream` and
`data.dependencies.downstream` values into directed `depends_on` relationships, deduplicates the
same logical edge across the two legacy views, and removes only the obsolete `dependencies`
member. New object payloads containing `data.dependencies` are rejected. The seed importer accepts
that legacy input shape only as an import adapter and stores the normalized relationships.

## Enforcement

Every supported writer resolves both typed references against the catalog and verifies the asserted
kind before adding a relationship. It also rejects unsupported types or directions, self-references,
duplicate triplets, and a second placement parent. Endpoint descriptors carry the endpoint kind and
validated object data, so category-sensitive rules reject services, Network segments, and Networks
without a device category fail-closed.

Each relationship stores canonical JSON metadata in `metadata_json`; the database default is `{}`.
Types without metadata fields accept only `{}`. For [documented network paths](network-paths.md),
`member_of` requires `memberships` and `routes_via` requires `routes`: each is a complete list
of 1–128 distinct entries. Create, replace and delete require write on the source
and read on the target. Deletion identifies the triplet without requiring its list.

`attached_to` and `uplinks_to` accept optional,
trimmed `source_interface` and `target_interface_or_port` values (maximum 128 characters),
`link_kind`, boolean `primary`, and a maximum-512-character `note`. `uplinks_to` alone also accepts
`mode`. Unknown fields, empty or excessive strings, invalid enum values, non-boolean primary values,
and secret-shaped content are rejected by the same validator used for writes, import, and diagnosis.
The closed link-kind vocabulary is
`ethernet|wifi|mesh|zigbee|bluetooth|usb|serial|gpio|power|virtual|other`; uplink mode is
`access|trunk|routed|bridged|mesh|other`.

The device-to-device `attached_to` graph and network-device `uplinks_to` graph are acyclic. Multiple
parents or uplinks are valid, but only one edge per source and relationship type may carry
`primary=true`. Missing `primary` is false and stays absent from canonical JSON.

The physical topology resolver consumes only the policy-projected `hosts`,
`attached_to`, and `uplinks_to` snapshot. Placement edges may expose their
existing discover-safe stubs, while every Network edge requires `read` on both
endpoints. Alternative uplinks remain visible; `primary` changes deterministic
ordering but never discards a route.

## Rejection stages

If the peer is missing, concealed or not of the asserted kind, the command
returns `404 not_found` without distinguishing these cases. This lookup
failure is separate from the three relationship validation stages:

| Stage | Decided by | Boundary result |
|---|---|---|
| `request` | the command payload alone | `422 validation_error` with `code` and `path` |
| `catalog` | resolved endpoints fail the stored-data predicate | `409 conflict` without a field |
| `graph` | the surrounding edge set | `409 conflict` without a field |

Request-stage rejections are `unsupported_relation_type`,
`invalid_typed_reference`, `self_reference`, `invalid_relationship_direction`,
`invalid_relationship_metadata`, and `secret_relationship_metadata`. Their
canonical paths are `relation_type`, `from_ref`, `to_ref`, `metadata`, and
`metadata.<field>`, so a client can bind a rejection to the exact request
field. Direction is decided from the kinds the typed references assert, which
is why it is a request-stage rule; whether an endpoint is a network device is
decided from stored data and stays a conflict.

Catalog- and graph-stage rejections deliberately publish no field and no
detail. They depend on state the caller may not be able to read, so they are
never turned into a probe for concealed objects or edges.

## Database and service checks

In the [PostgreSQL graph](graph-contract.md#postgresql-storage-step-427),
the database independently enforces:

- unique `from_ref + relation_type + to_ref` triplets and `from_ref != to_ref`;
- at most one `hosts` parent per child and one `operations_runbook_for`
  target per Runbook, each through a partial unique index;
- at most one `primary=true` edge per source instance **per type** for
  `attached_to` and `uplinks_to` (partial unique index `graph_one_primary`);
- registered types and ordered endpoint kind pairs. The `graph_bind_edge`
  trigger resolves both typed references and rejects stale instance IDs.
  Composite foreign keys bind each reference to that instance, so reusing
  a public ID cannot redirect an existing edge.

The service still validates category predicates, metadata and cycles. The
[offline migration](graph-migration.md) checks the source before installation.
Database constraints alone do not replace these checks.

Object data may contain typed references in documented fields such as credential references,
runbook targets, or related projects. All writers validate those references against the same
catalog identity map. In free text, only a complete `kind:id` string with a valid catalog ID
is treated as a reference. For example, `host:missing` must resolve, while
`service: maintenance window` and multiline YAML starting with `network:` remain text.
Declared reference fields reject malformed IDs instead of treating them as prose.

## Kind changes and deletion

A kind change changes the object's typed reference. Blockwart therefore blocks the change while
any relationship or JSON typed reference still uses the old reference. Callers must update those
references explicitly in a separate reviewed operation before retrying the kind change.

In the catalog overview, **Delete…** opens a confirmation with the label,
kind and ID. Check all three: deleting the object is different from removing
one relationship. Cancel without submitting, or confirm the specific object
and revision. With JavaScript, Escape also cancels and returns focus. If a
concurrent edit is reported, review the new state before trying again.

Deletion follows the same fail-closed contract. Blockwart blocks deletion while any incoming,
outgoing, or JSON typed reference exists; it does not silently cascade or orphan data. After the
caller explicitly removes the references, deleting the now-unreferenced object retains its audit
history.

## Diagnosis

Run the read-only integrity check after migration and before deployment:

```bash
blockwart-db integrity
```

Success reports the current revision and zero diagnostics. Failures use stable codes such as
`dangling_typed_reference`, `typed_reference_kind_mismatch`,
`invalid_relationship_direction`, `duplicate_relationship`,
`multiple_placement_parents`, `invalid_relationship_metadata`,
`multiple_primary_relationships`, `relationship_cycle`, and `obsolete_data_dependencies`.

The check reports unreadable object documents individually at `catalog_objects[id]`
and continues checking independent relationships. References to an unreadable
row are not reported as missing; recheck dependent edges after repairing that row.

Historical Alembic revision `20260801_0013` validates the complete existing
catalog and relationship set and gives existing edges `{}` metadata. The
[0.3 migration](graph-migration.md) preserves the edges and their current
metadata. Use [forward recovery](deployment.md#backup-and-forward-recovery)
rather than downgrading.

## Operations Runbook authority

`operations_runbook_for` is the only non-placement edge that carries Owner
responsibility, and only for a valid `owner/responsibility` grant. It points from
the Runbook to one responsible infrastructure object, never the reverse.
`documents`, `applies_to`, arbitrary associations and linked credentials do not
carry ownership. Both endpoints must already be owned by the actor (or the actor
must be Global Catalog Owner); endpoint write alone does not authorize changes.
A second target is rejected with `multiple_responsibility_targets`, including
concurrent writes through the partial unique database index. Detachment preserves
Owner coverage and administrative self-access. See [RBAC](auth-rbac.md#explicit-operational-responsibility-revision-0032).
