# Authorized relationships in 0.3

The internal service `services.graph.authorized_graph(engine, principal)` is
a reference projection for the [graph contract](graph-contract.md). It requires
the installed PostgreSQL graph schema. The caller supplies the authenticated
principal, never a set of IDs from a request. One read-only repeatable-read
transaction resolves fresh permissions, current instances, relationships and
project records together. Do not retain the result across requests or writes.
A discovery stub cannot be an endpoint, even for placement. Revoking a grant
removes both directions on the next read. Inheritance still comes only from
existing policy rules, never from walking this projection.

- A catalog node identifies an instance and its current catalog revision.
  A record node identifies the owning project instance, record UUID and record
  version. The public reference is a lookup hint, not identity. Old project
  records remain stored but do not participate after project replacement.
- Edges have one forward direction. Incoming lookup returns the same edge with
  the inverse name available to the caller. A relationship originates at its
  source. For embedded links, the owner and concrete indexed field path are
  provenance, not additional grants. The path is internal: it can include
  positions before visibility filtering and must not be sent to a client.
  Only declared reference fields are interpreted. A legacy read pin is a
  minimal validation contract; use the corresponding catalog version's paths
  for links. For legacy projects, decisions and runbooks, a top-level
  reference field can contain a single typed link or a nested structure.
  Keep each link's actual path, including list indices and quoted object
  keys. Ignore free text and do not search undeclared fields. A canonical dependency wins
  over its obsolete upstream/downstream form.
- A membership or route edge identifies the **whole** ordered relationship,
  not individual interfaces or prefixes. This view does not resolve network
  destinations. Use the existing [network path service](network-paths.md).
- Project records belong to one instance. Parentage and item relations resolve
  inside it. A citation retains its target version, even if the current record
  has changed. A documentation link is not evidence; an evidence binding carries
  its own requirement revision and criterion IDs. Neither the binding nor an
  explicit evidence link is an acceptance decision. The project service still
  evaluates validity and reuse. [Cross-project research citations](project-research-links.md)
  pin both record versions in `project_research_links`, outside the operational
  graph. They grant no access and do not imply operational dependencies.
- No generic graph writes, protected locator fields, document bodies or
  relationship payloads are returned. Existing commands own authorization,
  validation, conflicts, revision checks and audit.

This full snapshot is an internal correctness reference, **not** an endpoint
or a per-hop search implementation. The [bounded graph query](graph-queries.md#rest-agent-and-mcp-reads)
uses the same visibility rules for REST, agent and MCP reads. Check
`truncated` before treating an absent path as a negative result.

## History

On the installed graph, private audit columns bind the object and its peers
to instance IDs. They are not fields of the public event. Before history
pagination and activity counts, require matching live instances and readable
peers. For a change containing before/after snapshots, even an unchanged
reference in either snapshot is a participant. Losing access to it or deleting
it hides the whole event, including for a rename. The low-level catalog writer
binds references before shortening display values. A missing participant is not an empty peer list. During installation
network and project record events require matching instance evidence.
Comment and credential operation events require matching receipts from
the same live object instance. The migration report uses these same rules. Unattributed events stay in the audit table, not
in the activity of a later owner of the same public ID. No change to the
[supported 0034 source schema](graph-migration.md#check-the-legacy-source-revision) is required.
