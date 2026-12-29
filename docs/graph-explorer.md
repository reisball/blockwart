# Exploring a visible neighborhood

From **Maintenance planning** on an object, or the project workspace header,
choose **Explore connections**. Nothing loads until you follow the link.
The catalog, project workspace and [maintenance and prerequisite lists](graph-queries.md)
remain available independently.

1. Start with one hop in both directions. Choose incoming or outgoing and,
   optionally, one relationship that must hold at **each** hop. Apply the
   filters or expand the radius. Use **Visible destinations** to skip the controls.
2. Follow a diagram row from left to right, or top to bottom on small screens.
   Arrows point from the canonical source to the target, even on a **Reverse**
   step. For example, walking from a provider to an incoming consumer follows
   the reverse of the recorded dependency: the consumer requires the provider.
   Hosting is placement. A project pointing to the consumer provides context;
   it does not depend operationally on the consumer merely by citing it.
3. Choose **Explain paths** to highlight a destination and read the ordered
   steps, canonical edges, origin revisions and any linked target versions.
   Equal shortest paths appear together; a cycle does not repeat the start.
   These are shortest explanations, not every edge between the displayed nodes.
   They show neither observed failures nor acceptance of cited evidence.
4. **Text list** gives the same destinations, all explanations and the same
   controls without relying on arrows or color. Use Tab and Enter, native
   selects and the submit button. **Open details** takes you to the original
   object or record. **Start here** begins at one hop from that destination,
   retaining filters and layout. Use **Previous selection** or browser Back
   to retrace navigation. No dragging, canvas or external libraries are required.

## Authorization and limits

Each navigation requests new server-rendered HTML with current permissions.
The browser receives no catalog export, candidate list or hidden totals.
Focus links bind to the object instance; selection is resolved only among
the new visible destinations, not by position. A missing, replaced or
unreadable focus does not reopen an old result. A concealed start and an
unknown start both return 404.

Responses are private and marked no-store. Only navigation parameters go
in URLs, not path data. The local script clears the view when leaving or
hiding it and reloads a restored view. It stores no graph in browser storage
or history state. There is no live grant push or polling: use **Refresh access
and paths** after a permission change in an open view. Without JavaScript,
use the ordinary links, browser Back and manual refresh.

Each step to a new view costs one HTML GET and one bounded graph traversal,
not one request per node. A cold view also links two local stylesheets and
three local scripts: `theme.js`, `navigation.js` and `graph.js`. There are
no background graph requests while browsing a visible page. The default
filters correspond to the following REST request or the same arguments to
`blockwart.query_graph`:

```text
GET /api/v1/graph?start_ref=service:provider&direction=both&depth=1&max_nodes=13&max_paths=20&timeout_ms=2000
```

For a record include `record_id`; for a filter pass one key in `relations`.
Depth is 1–3, so at most 12 destinations, 20 diagram rows and 60 steps are
rendered. The [reader's work and time limits](graph-queries.md) also apply.
An incomplete answer names the limit. Increase depth for an unexplored
successor, narrow a dense query or start from one visible destination.
A timeout or work limit is not an empty neighborhood. Even a complete
empty answer concerns only visible paths with the chosen filters.

## Synthetic checks

Run `python -m pytest -q tests/test_graph_explorer.py` with the
[disposable PostgreSQL 17 prerequisite](ci.md) and Node.js. The English
one-hop fixtures measured the following uncompressed HTML bytes and element
counts (including controls, excluding external assets):

| Fixture | Destinations | Diagram bytes / elements | Text bytes / elements |
| --- | ---: | ---: | ---: |
| Isolated host | 0 | 7,216 / 74 | 7,036 / 73 |
| Service with 1,000 incoming dependencies | 12, partial | 27,666 / 244 | 26,466 / 243 |

The diagram regression budgets are under 12,000 and 45,000 bytes for those
fixtures, respectively, with one graph start and no global catalog-ID scan.
These are fixture budgets, not universal byte bounds. The restricted provider
example also compares visible results across UI, REST and MCP. To check a
browser, open that example at 320 and 1280 CSS pixels in both layouts,
expand and select the consumer using Enter, then focus it. Revoke its read
grant in the fixture and go Back: the consumer, its explanation and the
project reachable only through it must disappear.
