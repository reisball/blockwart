# Browser surfaces and acceptance matrix

The primary navigation changes **area**. A row changes **selection**. An
explicit link changes **document**. A section changes the content in that
document. A user should be able to predict the result before clicking.

## Change plan

1. Trace the route, rendered state, permissions, entry and exit, including
   nested editors and failed requests. Classify by what the user is doing,
   not by which data model supplied the content.
2. Start with the shared surface below. Keep the existing visual language,
   typed URLs, localization, authorization and form handlers. Put common
   controls in the shared template, not copies in the individual areas.
3. Exercise the same end-to-end journey in every affected area. Compare
   populated, empty, restricted and rejected states, not only the happy path.
4. Review the rendered result as a set. Record any untested or failed cases
   separately from required CI. A shared page wrapper is not acceptance.

## Shared interaction contract

- `_layout.html` owns the document and theme. `_navigation.html` owns the
  skip link, primary areas, contextual search, utilities and authorized
  creation. Only a canvas or an isolated flow needs its own surface.
- `_collection.html` owns the filter strip, heading and actions, scrolling
  results and, for selectable objects, the table, count, and one inspector.
  `_workspace_list.html` supplies the common knowledge filters and columns.
  Lists do not silently open the first match, even for one result. Explicit
  URL selection, restoring a previous selection and a map's starting node
  are intentional exceptions. Never invent previews for events or actions.
- Click a row, press Enter/Space on it, or use its preview control to inspect
  without leaving. A linked name and **Open details** lead to the same
  authorized workspace. Plain inventory labels select the row. Preserve
  explicit catalog, editor, evidence and audit targets. A preview is an
  authorized fragment, never an editor snapshot embedded in a list.
- `_document.html` and embedded inventory details use the same heading:
  return, identity, contextual actions. `_workspace.html` adds a collapsed
  switcher, section links and content. Selecting another document is optional;
  previewing a candidate here must not replace an unsaved draft. Use the
  common reading width, gutters, heading scale, tabs and supporting column.
  Tables and maps can use the available width; short forms can be narrower.
- A direct link needs a safe server-provided parent. Prefer the actual
  originating collection on return where supported. Keep the inventory's
  opaque per-tab restoration for tree, map, scroll, selection and focus.
  Resetting the active area must not carry a previous filter's selection.
  Reports keep the inner scroll offset on their history entry. Even when
  the browser conceals the source URL (principals), use the marked GET
  entry, not a copied address. Between unrelated documents the ordinary
  parent stays available; browser Back still follows the immediate journey.
  Never traverse a submission, trust a return URL from a form, or serialize
  editor contents, private data or proofs into navigation state.
- Keep errors next to the affected action. Use native dialogs for modal
  interaction, with keyboard focus, close and Escape. Ask before discarding
  an edited or rejected root/child creation form. Keep confirmations,
  deletion, discard and conflict checks intact. Never display an action
  that the current projection does not authorize.

## Route and state inventory

Paths below are relative to the application. In the template column the
`.html` suffix is omitted. Each line is a regression check, not a claim that
every permutation has been automated.

| Entry and template | Acceptance journey |
| --- | --- |
| Inventory `/` · `index` | Search, type/health, hierarchy, site rows, sort and counts; deliberate selection, inspector, open, return to the same occurrence. |
| [Equipment and endpoints](home-inventory.md) · `inventory` | Role, room, site, folded filters, public and local listeners of one service, proxy rules, endpoint-specific preview, back and narrow rows. |
| Topology · `_topology`, `_sites` and `graph_explorer` | Switch placement/network, map/list, direction, site, route, zoom or service overlays; preserve selection and return; do not make a map into a table-only page. |
| `/objects/{id}` · `_object_detail_content`, `_inspector`, `_inspection` | Same heading from either lens, section jumps, overview, hardware/software, network, endpoints, connections, permissions, operations, impact, documentation, audit, inline and full editors; recheck visibility, stale writes and drafts. |
| Object comments · `object_comments` | Empty or paged discussion, append, rejected draft, return to object. |
| Creation · `index`, `_guided_creation` | Authorized root, child and attachment choices; focus, cancel, Escape, redisplayed errors and server-only fallback. |
| `/projects` · `projects` | Search visible fields before paging, combine status and category, reset, follow next page; retain activity and next action. Label page counts as such and sort the activity column by time, not type. |
| `/runbooks` · `runbooks` | Search, status and related object; zero or one result still shows the list. Never render a procedure on list entry. |
| `/projects/{id}` · `project_workspace` | Switcher preview, overview, tasks, documentation, decisions, chronology, linked objects, advanced tools, section and full editors including references, UTC offsets and adding/removing sources. Return after changing sections. |
| `/runbooks/{id}` · `runbook_workspace` | Switcher preview, instructions, checks, fallback, related objects, step edit and metadata. Preserve filters, commands as text, revisions and rejected drafts. |
| Project workspace · `project_records`, `project_record_detail` | Items, pages, access and repositories; filter, hierarchy, review, edit, discussion, history and assessments. Keep record and project revision checks distinct. |
| Project evidence · `project_context`, `project_citation`, `research_links`, `workspace_chronology_entry` | Focused context, pinned version, pending/incoming/outgoing links and chronology entry. Keep parent links, provenance and permissions. |
| `/workspace/search`, `/attention`, `/activity`, `/release-updates` · `workspace_search`, `attention`, `activity`, `release_updates` | Same collection frame; scoped filters, summary, empty, links, pagination and return. Open the specific result or evidence, not an arbitrary first entry. |
| `/settings` · `settings`, `change_password`, `schema_settings` | Theme, language, eligible account, password errors, schema choices, direct parent when history is unavailable. |
| `/admin/principals` · `principals`, `principal_detail` | Authorized list, filter and create; identity, roles, direct/effective grants, reset and tokens. No admin controls for other users. |
| Isolated account and errors · `auth`, `form_error` | Identity, login/logout, rejected input; no application navigation, form echo or return to a write endpoint. |
| Isolated previews · `placement_preview`, `principal_grant_preview`, `research_link_preview` | Explicit confirmation or cancellation only; keep proof and revision binding, do not replay POSTs. |
| Isolated results · `token_rotation`, `credential_safe_result` | One-time token and Safe flows (read/history/change/restore/delete), confirmations, no-store, concealment, no values in shared chrome or history. |

## Shared controls

Inventory variants inherit the whole filter strip from `index.html`. Use
`refinements` and the existing `filter_menu` for additional fields. Put a
change of row model in the view switcher, not among the filters. An open
menu overlays the results without moving them. Use collection tools for
inline forms, not a second filter strip. Maps reuse the inspector without a
table. See the [required browser check](ci.md#shared-controls-in-ci).

## Comparing a change

Use synthetic data and the [browser setup](ci.md). Put Inventory, Projects
and Runbooks side by side **before selecting anything**, then compare their
inspectors, opened documents and restored filters. Repeat with a narrow
viewport and keyboard. Compare report lists, secondary pages and restricted
screens as separate groups. Check German and English, light and dark,
contrast mode, long names, real focus, overflow, one active area and browser
errors. Exercise permission loss, submission errors and cancellation using
the appropriate role. Keep isolated confirmations isolated; visual
consistency is not a reason to add navigation to a sensitive result.
