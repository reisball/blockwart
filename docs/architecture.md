# Architecture

[Documentation](README.md) · [Development](development.md) · [Access model](security.md)

```text
Svelte browser ───── POST /api/… ──┐
JSON client ──────── POST /api/… ──┼── Axum → authenticated actor → catalog
MCP client ───────── POST /mcp ────┘                               │
stdio client → Python adapter → /mcp                     embedded SurrealKV
```

One Rust process hosts HTTP, the compiled web client and scheduled work. The server derives an actor from a browser session or token and evaluates current account state and access. Tool discovery filters the catalog. Requests still need authorization when executed.

## Visibility and history

Visible item records and links feed snapshots, context cards, reports and paths. A service's publication scope describes documented access. Grants decide which items can appear. A conditional snapshot hashes the authorized projection. Hidden global changes should not increment a visible counter.

The web client caches its visible inventory and revalidates it on navigation, focus, visibility changes and periodically while active. Named search in the browser is local. Server-side find ranks results and pages them. Retest both clients when changing normalization.

Updates use object revisions and per-operation retry keys where supported. Link changes use a source-specific base. Validation, event creation and persistence happen inside the catalog write path. An in-process lock serializes changes. The implementation saves the catalog as a single state in embedded SurrealDB with SurrealKV. Search runs in memory. Whole-state commits and visibility projection limit scale.

## Boundaries

| Area | Responsibility |
| --- | --- |
| Rust server | Catalog, permissions, validation, history, jobs, safe and persistence |
| Svelte | Views, drafts, field-driven forms, graph and browser preferences |
| MCP | 4–21 discoverable tools in [tools.json](../agents/tools.json) with permission checks |
| Helpers | Local discovery, command previews and optional private memory synchronization |
| Integrations | Explicitly configured outbound sources, optional OpenBao and service checks |

The Plattenblick mark is a local SVG. The English UI uses source text with a German translation table. Browser preferences are independent of catalog permissions.
