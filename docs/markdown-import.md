# Markdown Import

Blockwart can import workspace infrastructure tables from TOOLS.md.

[Kurzüberblick auf Deutsch](#markdown-import-auf-deutsch)

Without `--apply` or `--record-coverage` the command only previews the input.
It does not connect to a catalog. Apply creates or updates eligible catalog
objects; recording coverage writes only the sanitized source snapshot.
Each Network row requires reviewed category evidence.

## What the plan contains

The default `general` mode uses label slugs without pilot aliases. It imports
operational infrastructure rows as hosts, systems, services or networks.
A compound container or VM row describes both a runtime and its service;
the importer creates both and the `system → service` hosts edge within that row.
Runtime markers must be whole words in the type cell (case-insensitive):
`CT 120`, `VM 121`, `LXC 122` or `Container`, for example. `Object Storage Service`
is just a service. The text status `healthy` must stand on its own. Neither
`unhealthy` nor `not healthy` specifies a severity; both yield `unknown`.
The importer never chooses a parent **across rows** by host name, address or platform.

In `IP:Port`, write each IPv4 address with its own ports. For example,
`192.0.2.10:22 · 192.0.2.20:8080` puts SSH on the first address and the Web
service on the second, regardless of order. With just one address,
`192.0.2.10:22 · :8080` uses that address for both. With several addresses,
a bare port cannot identify a target. For SSH, explicitly mark the target
address with `:22`; the importer will not guess which host to use.
A documented Web URL still takes precedence over an inferred Web access URL.

Review the host IDs, `parent=… child=…` edges and `unassigned=…` entries in the
preview. Supply a reviewed parent and child from that plan with, for example,
`--hosts host:box system:ct-123`. Repeat for other children. A host may also
host a service; a system may host a service. Missing or ambiguous endpoints,
invalid pairs and multiple mappings for one child stop planning with
`markdown_import_error=invalid_placement`. For example, `Box (East)` and
`Box (West)` both produce the slug `box`. Neither `host:box` nor the generated
`host:box-2` reliably identifies a row. If the inventory also includes `Box 2`
and `Box 3`, both numbered IDs are ambiguous in **every** row order: a
duplicate can skip an occupied suffix. Use distinct names such as `Box East`
and `Box West`, or correct conflicting runtime numbers, then preview again.

Unmapped systems and services appear as `unassigned` in the input plan.
Omitting an existing parent on re-import does not detach the child. If an
update would reuse an ambiguous ID at either end of an existing `hosts`
edge **not reproduced by the plan**, apply rolls back with
`markdown_import_error=invalid_placement` even without `--hosts`. Only apply
can check existing placements. You can repeat or append service rows for the
same container if existing runtime–service pairs still identify the same rows.
Do not reorder them or reuse a manually placed runtime's ambiguous ID.

For example, `App.API` and `App-API` on `CT 120` both produce the service slug
`app-api`. Swapping them preserves the generated pairs but would exchange the
services under their existing grants. The importer keeps the normalized source
row's fingerprint in each hosted service's `import_notes`. When the runtime
and service slug both collide, changing or swapping an existing row fails
with `invalid_placement`. For older imports without a fingerprint, the stored
service label, summary, state and data must match before the first binding.
The runtime data must also match, apart from independently managed placement.
When a group shrinks, even from three rows to two, apply stops if an
omitted pair could also match a surviving legacy row. Different hostname
and port strings may not have been preserved, and a manual edit to either
member of an omitted legacy pair can hide the original differences.
For unedited pairs, replay the complete original inventory in its original
order before omitting rows. This establishes fingerprints only for writable
services. Manually verified services remain protected, and older manual
edits may have replaced the provenance while retaining the import notes.
A replay cannot repair a changed projection or fingerprint a protected row.
In those cases, reconcile the original rows with the catalog IDs, grants
and placements before retrying. Do not remove protection or use replacement
to force a match.
Ordinary apply checks existing pairs from the same source even if the new
plan contains just one row for that runtime and slug. For example, removing
`App (East)` before `App (West)` would move West into East's IDs, so apply
fails without changing the catalog. Omitting the last row leaves its pair
in place. Keep colliding rows unchanged and append new rows at the end.

The `unresolved_placements` count after apply covers systems and services
in the plan that still have no parent; it excludes preserved placements.

Only `--pilot` selects the legacy conversion: it aliases `fabrik-proxmox` to
`fabrik` and `ollama-fabrik` to `ollama` and places generated runtimes under
`host:fabrik` if that host exists in the plan. Do not combine it with
`--hosts`. Keep the same mode for preview, coverage and apply. Switching
modes can create different IDs; it is not a catalog migration.

Neither mode creates credential-reference objects or attaches credential
pointers to access methods (`credential_references=0`). The importer stores
`Ref` links as source metadata without reading the linked files. It does not
look up credentials. Use only sanitized documentation: access and auth
descriptions can be copied into ordinary catalog notes. A value beginning
with `credential_reference:` in the resulting data, including a note or
link, stops planning with `markdown_import_error=invalid_payload`. Replace
the pointer with a sanitized description.

## Dry Run

Use blockwart-import-markdown with the workspace TOOLS.md path, references root,
and the reviewed Network mapping. Classification is part of plan construction,
so missing, unknown, or conflicting evidence fails before schema or catalog
writes.

~~~bash
blockwart-import-markdown \
  --tools /path/to/workspace/TOOLS.md \
  --references-root /path/to/workspace \
  --network-mapping seeds/pilot_network_mapping.yaml
~~~

Example output (excerpt):

~~~text
markdown_import_plan source_rows=39 objects=70 credential_references=0 mode=general
markdown_import_host ref=host:box
markdown_import_placement unassigned=system:ct-123
...
source_coverage_snapshot digest=<sha256> entries=39 mappings=0 states={...}
markdown_import_dry_run apply=false
~~~

Use outer pipes on table rows and write `\|` for a literal pipe in a cell.
Empty edge cells count as columns. Inventory headings must be unique after
trimming spaces. A duplicate stops planning at the header line with
`markdown_import_error=malformed_table_row line=… duplicate_heading`.
Follow a `System` or `Name` header
immediately with a separator such as `|---|---|`, one cell per column.
Even without a blank line, a header followed by a separator starts a new
table. Unfamiliar headings do not inherit inventory columns.

A nonempty name or type (`System`/`Name`, `Typ`/`Type`) cannot consist solely
of dashes and colons. A damaged separator such as `|---|---|oops|bad|`
therefore stops the import regardless of table width. Use empty cells or
a single `-` for missing details, including on activity rows and drafts
with a blank type. A row containing only markers and blanks is not data.
With both a name and a type, one detail may consist of two or more
dashes (for example `|Box|Host|---|-|`). Two such cells or a dash marker
with a colon (such as `:---:`) make the row ambiguous. The import stops
before replacement, even if other columns are blank.

Repeated headers and bare heading pairs such as `Typ | System` still require
a separator. Under `Name | Type | Usage`, `Type | System | Font management`
is data unless followed by a separator. Separate tables with a blank line
for clarity.
An inventory header followed by a separator needs both outer pipes, even
after a blank line. Ordinary prose between tables can still contain pipes.
An invalid or missing separator, a column count mismatch or a missing
outer pipe on a header or data row stops the import with
`markdown_import_error=malformed_table_row` and a one-based line number,
without echoing the row or replacing the last recorded snapshot.

The dry run classifies each `System`/`Name` row without reading linked reference
prose. Infrastructure rows default to `operational`; an explicit
`Classification` or `Source Classification` cell may be `operational`,
`retired`, `historical`, `research`, `migration`, `generated`, or `ignored`.
The optional `Catalog Intent`/`Mapping Intent` and `Decision Reason` cells use
the closed vocabulary printed by the command. A new operational row is
`unmapped_operational`; a historical or research row defaults to
`intentionally_unmapped` with its controlled, auditable reason. Classification
is never guessed from free-form usage, auth, or reference text.

`--record-coverage` records this dry-run snapshot in the database without
creating, updating, or deleting any catalog object. It is intentionally
incompatible with `--apply`. Set `BLOCKWART_DATABASE_URL` for an
[initialized PostgreSQL catalog](deployment.md#local-package-run) before
recording or applying:

~~~bash
blockwart-import-markdown \
  --tools /path/to/workspace/TOOLS.md \
  --references-root /path/to/workspace \
  --source-uri workspace://TOOLS.md \
  --record-coverage
~~~

Keep the same `--tools` path for subsequent applies and collections, including
custom names such as `inventory.md`. New coverage mappings, ordinary updates
and cleanup use the recorded import path, not a filename match. The legacy
`workspace_markdown_import` marker remains an explicit exception for older
imports without a path. Manually overridden objects are not candidates.
Give each inventory its own stable `--source-uri`: this URI and the entry ID
identify historical coverage evidence independently of the local path.

If a row is unmapped, apply the reviewed inventory and record it again.
A new mapping requires the imported content of every object in the row to
match the inventory. Placement can be assigned separately. If you edit a row
between applying it and recording its first mapping, apply the edited row
before recording again. Recording retains existing import fingerprints, so
recording alone cannot clear source drift.

Only the stable source URI and entry ID, classification/intent/reason,
fingerprints, timestamps, presence, and explicit object mappings are recorded.
Markdown rows, source excerpts, credentials, arbitrary reference content, and
absolute collector paths are not stored in the coverage tables. Repeating the
same normalized inventory produces the same digest even at a later collection
time. A later snapshot carries deleted or renamed prior entries as
`missing_source`; changed fingerprints and deleted targets remain visible as
drift until the collector records a newer reviewed state.

The row fingerprint includes link destinations in `Ref` and the selected
network cell (`IP:Port` or `Ort`), in order within each cell, not
just their display text. Changing `[Details](a.md)` to `[Details](b.md)`
therefore reports `source_changed_since_import` for a mapped entry with
a stable ID. A snapshot collected before destinations were included may
also show drift on the first new collection. For colliding hosted services,
replay with an older label-only fingerprint requires matching stored source
references and network details on the service and its runtime before the
importer can refresh that fingerprint. An unchanged row can also match the
older first-address rendering of a multi-address service. Reimport repairs
that rendering on writable objects. Manual overrides remain protected; their
edited fields do not invalidate an otherwise unchanged fingerprint.

## Apply

**Replacement is destructive.** Preview with `--replace` alone, without
`--apply` or `--record-coverage`. Only `--apply --replace` deletes **all**
prior catalog objects (including manually maintained ones), relationships,
object grants and audit events before importing. New events do not restore
that history. Do not use replacement to resolve a placement conflict.
Both replacement preview and apply reject a plan with no importable objects
(`markdown_import_error=empty_replacement`) before database work. Check the
input tables and classifications instead of retrying an empty replacement.

Use the reviewed PostgreSQL target and the exact mapping accepted in the
dry run. Verify a [backup](deployment.md#backup-and-forward-recovery) first.
For a legacy database follow the [offline migration](graph-migration.md);
Markdown import is not a database conversion.

~~~bash
blockwart-import-markdown \
  --tools /path/to/workspace/TOOLS.md \
  --references-root /path/to/workspace \
  --network-mapping seeds/pilot_network_mapping.yaml \
  --owner-login example-owner \
  --apply
~~~

`--owner-login` names the existing active principal that receives a direct
`Owner/self` grant on every object the apply creates, in the same transaction.
Apply without it, or with an unknown or inactive login, fails with
`markdown_import_error=owner_principal_required` or
`markdown_import_error=owner_principal_inactive` before any write. Objects that
already exist keep their grants on ordinary updates. Manually managed objects
are protected from these updates. Explicit mappings involving protected
objects or conflicting with an existing parent fail rather than reparenting.
If a protected object prevents a generated placement (including a pilot
placement), apply rolls back with `markdown_import_error=invalid_placement`
unless that exact edge already exists.
To split a service, change its type (for example, from `Service` to `CT 120`)
in the same file and apply with the same owner. No replacement is needed.
The importer retires the old service and its sole direct `Owner/self` grant
only for a newly created hosted service and only if both replacement objects
retain that owner. An existing sibling with the same label is not a conversion.
A different owner,
additional grants or unrelated references to the old service stop the
conversion and roll back the import. Reconcile those conflicts first.

The parsed plan and every object schema are validated before database work
begins. Each apply uses the exact plan printed by that invocation, without
rereading the Markdown. A separate dry run does not freeze the input for a
later command. Apply, including `--replace`, uses one transaction for old-row
cleanup, all imported objects and relationships, and audit data. Any constraint,
lock, or unexpected import failure rolls the entire operation back; `--replace`
cannot leave an empty or partially replaced catalog.

## Notes

Coverage means that an inventory entry is mapped or intentionally excluded. It
does not mean Blockwart stores the referenced runbook or its full source
content. HTTP and MCP never invoke this collector and never crawl the OpenClaw
workspace; they project only the latest already-recorded sanitized snapshot.

## Markdown-Import auf Deutsch

Ohne `--apply` oder `--record-coverage` zeigt der Befehl nur den Plan und
öffnet keine Datenbank. `--record-coverage` speichert nur den bereinigten
Abdeckungsnachweis. Für Netzwerke ist eine geprüfte Zuordnung erforderlich.

Im Standardmodus `general` entstehen aus einer Container- oder VM-Zeile
ein System und sein Dienst samt Beziehung. Für Beziehungen zwischen Zeilen
die angezeigten IDs verwenden, etwa `--hosts host:box system:ct-123`.
Für weitere Kinder die Option wiederholen. Fehlende oder mehrdeutige Ziele,
ungültige Paare und Mehrfachzuordnungen stoppen den Import. Bei Namenskollisionen
eindeutige Namen oder Laufzeit-IDs verwenden, keine automatisch vergebenen
Endungen wie `-2`. Auch IDs wie `box-3` sind unabhängig von der Zeilenfolge
mehrdeutig, wenn ein doppeltes `box` die belegte ID `box-2` überspringen kann.

Offene Zuordnungen erscheinen als `unassigned`. Bestehende Eltern bleiben
erhalten und zählen nach dem Import nicht zu `unresolved_placements`.
Verwendet der Import eine mehrdeutige ID in einer bestehenden `hosts`-Beziehung,
die der Plan nicht exakt wiederherstellt, bricht `--apply` auch ohne `--hosts`
mit `invalid_placement` ab und rollt den Import zurück. Die Vorschau kennt
diese Beziehungen nicht. Verhindert ein geschütztes Objekt eine geplante
automatische Zuordnung, wird der Import zurückgerollt. Eine bereits vorhandene
identische automatische Zuordnung darf bestehen bleiben.

Dienstzeilen für denselben Container dürfen erneut importiert oder am Ende
ergänzt werden. Bei gleichem Namenskürzel (etwa `App.API` und `App-API` auf
`CT 120`) müssen die bisherigen Zeilen unverändert bleiben. Der Import
speichert dafür in den `import_notes` jedes erzeugten Containerdienstes den
Fingerabdruck der normalisierten Quellzeile. Vertauschte oder geänderte
Zeilen führen bei dieser Kollision zu `invalid_placement`, auch wenn die
erzeugten Paare gleich bleiben. Fehlt bei Altbeständen der Fingerabdruck,
müssen Name, Zusammenfassung, Zustand und Daten des Dienstes übereinstimmen.
Auch wenn im neuen Plan nur eine Zeile übrig ist, prüft der reguläre Import
die vorhandenen Paare derselben Quelle. Würde etwa `App (West)` nach dem
Entfernen von `App (East)` dessen IDs übernehmen, bleibt der Katalog unverändert.
Fehlt nur die letzte Zeile, bleibt ihr Paar bestehen.
Mehrdeutige IDs mit manueller Zuordnung dürfen nicht neu vergeben werden.

Nur `--pilot` verwendet die alten Namenszuordnungen und ordnet erzeugte
Laufzeitumgebungen dem im Plan vorhandenen `host:fabrik` zu. Nicht mit
`--hosts` kombinieren. Bei Vorschau, Abdeckung und Import denselben Modus
verwenden: Ein Wechsel kann andere IDs erzeugen.

Beide Modi übernehmen Verweise auf Quelldokumente, lesen die verlinkten
Dateien aber nicht. Sie erzeugen und verknüpfen keine Zugangsdatenreferenzen
(`credential_references=0`) und rufen keine Zugangsdaten ab. Nur bereinigte
Tabellen verwenden, da Zugriffs- und Anmeldehinweise in Notizen stehen können.
Werte mit dem Präfix `credential_reference:` in den erzeugten Daten stoppen
die Planung mit `invalid_payload`, auch in Notizen und Links.

**Achtung:** `--replace` allein zeigt die Folgen an. `--apply --replace`
löscht vor dem Import alle bisherigen Katalogobjekte, Beziehungen,
Objektberechtigungen und Audit-Ereignisse. Zuerst eine Sicherung prüfen.
Auf eine Kopfzeile mit `System` oder `Name` muss direkt die Trennzeile folgen.
Auch nach einer Leerzeile braucht die Kopfzeile beide äußeren Trennstriche
(`|`). Fließtext zwischen Tabellen darf weiterhin solche Zeichen enthalten.
Eine Kopfzeile mit Trennzeile beginnt auch ohne Leerzeile eine neue Tabelle,
selbst bei vollständig unbekannten Spalten. Ein ausgefüllter Name oder Typ
darf nicht nur aus Bindestrichen und Doppelpunkten bestehen. So stoppen auch
beschädigte Trennzeilen wie `|---|---|oops|bad|` den Import. Für fehlende
Details sind leere Zellen und einzelne `-` erlaubt, auch bei Aktivitäten
und Entwürfen ohne Typ. Zeilen nur aus Markierungen und Leerfeldern sind
keine Daten. Bei ausgefülltem Namen und Typ darf ein Detailfeld aus zwei oder mehr
Bindestrichen bestehen (etwa `|Box|Host|---|-|`). Zwei solche Felder oder
eine Strichmarkierung mit Doppelpunkt (etwa `:---:`) machen die Zeile
mehrdeutig. Der Import stoppt vor dem Ersetzen, auch bei weiteren leeren Feldern.

Wiederholte Kopfzeilen und reine
Spaltenpaare wie `Typ | System` benötigen eine Trennzeile. Unter
`Name | Type | Usage` ist dagegen `Type | System | Schriftverwaltung` ohne
folgende Trennzeile ein Datensatz. Tabellen am besten mit einer Leerzeile trennen.
Fehlerhafte Tabellen und Ersetzungen ohne importierbare Objekte werden vor
dem Datenbankzugriff abgewiesen. Der Import verwendet den im selben Aufruf
angezeigten Plan, ohne die Markdown-Datei erneut zu lesen. Bei einem Fehler
wird die gesamte Ersetzung zurückgerollt.
