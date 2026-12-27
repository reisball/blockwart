# Bounded graph queries in 0.3

The internal Python entry point is
`blockwart.services.graph_query.query_graph(engine, principal, start_ref, ...)`.
Use an authenticated principal and a typed catalog reference. Supply a record
UUID in `record_id` only with its current project. A hidden or unknown start
raises the same lookup error. Supply `expected_instance` and
`expected_revision` together to reject replacement or stale starts (record
version for a record). Never cache results across requests. This service is
not an API response schema.

Use depth 1 for neighbors. Directions are outgoing (default), incoming
(backlinks), both and impact. The optional tuple of canonical relation keys
filters every hop. Impact follows hosting forward, dependencies and catalog
or project references backward, and records back to their containing project.
It describes **possible documented impact**, not failure, reachability or
an accepted evidence assessment. For example, from a host, a four-hop proof
can show the hosted system, its service, a dependent service and the project
referencing that dependent. Only the last two steps are reversed. Use the
[network path resolver](network-paths.md) for addresses: membership and
route edges do not select a gateway or break a prefix tie.

The result contains unique nodes (excluding the start), shortest paths of
steps and explicit truncation reasons. Steps keep canonical source, relation,
target, traversal direction, origin and optional target version. Internal
field paths, stored keys and payloads are not returned. Equal shortest paths
survive, identical steps collapse. Each breadth-first level orders by
destination then predecessor (typed reference, instance, record identity and
revision), relation, direction, origin and pin. Cycles never revisit a node
at a greater depth. A final lookahead distinguishes a complete ring from an
unexplored successor.

- Depth defaults to 2 (1–4), node limit to 512 (2–512 including the start),
  path limit to 256 (1–256). Reasons: `depth`, `nodes`, `paths`.
- Time budget defaults to 2,000 ms (1–5,000). A monotonic deadline bounds
  expansion and PostgreSQL limits each statement. A blocking call can finish
  after the deadline; this is not a hard end-to-end response-time guarantee.
- `time` or `work` signals incomplete execution, never a definitive negative.
  Each SQL batch accepts up to 4,096 candidates. An overflow discards the
  partial read rather than ranking an arbitrary SQL prefix.

## Read plan

A read-only repeatable-read transaction resolves current policy without
enumerating all objects for a global reader. Scoped grants still incur their
normal policy cost. Each frontier batches explicit edges, potential reference
owners and project records, fetching additional endpoint identities only
where necessary. GIN expression indexes find candidate reference values;
the pinned schema and [authorized relationship rules](graph-relationships.md)
determine the edges, not string matches. The knowledge projection drops
partly concealed legacy entries before expansion. Only readable endpoints
participate. No generic mutation or additional relationship store is involved.

## Synthetic reference run

PostgreSQL 17, same runner, [workload 1](graph-contract.md), 21 catalog
objects per component. Each row uses 3 warm-ups and 30 timed reads; Python
allocation peak is a separate traced read, not database or process RSS.
SQL total includes policy and setup. Reproduce in a disposable PostgreSQL
test environment with
`BW_GRAPH_BENCH=1 pytest -s -q tests/test_graph_query_benchmark.py`.

| Components | Consumers visible | Depth | p95 ms | Peak bytes | SQL total | Graph SQL |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 9 | 1 | 13.663 | 210624 | 9 | 5 |
| 1 | 9 | 2 | 17.571 | 206394 | 12 | 8 |
| 1 | 8 | 1 | 16.073 | 209483 | 9 | 5 |
| 1 | 8 | 2 | 17.154 | 215952 | 12 | 8 |
| 1000 | 9 | 1 | 17.590 | 200927 | 9 | 5 |
| 1000 | 9 | 2 | 22.567 | 204161 | 12 | 8 |
| 1000 | 8 | 1 | 15.397 | 209498 | 9 | 5 |
| 1000 | 8 | 2 | 17.883 | 212955 | 12 | 8 |

Depth two returned exactly 18 or 16 paths to as many distinct nodes. The
hidden consumer's project remained readable but unreachable via that branch.
Growth was at most 1.29× in this run. EXPLAIN ANALYZE used sequential scans
on small tables; with 1,000 components the relationship lookup used
graph_forward and graph_reverse, and catalog candidates used the reference
and graph_catalog_backlinks indexes or the limited reader's primary-key
set. These are measurements, not guarantees on other datasets.
