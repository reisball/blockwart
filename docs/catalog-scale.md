# Catalog scale baseline / Messung der Katalogkosten

[English](#english) · [Deutsch](#deutsch) · [Data / Messwerte](#data--messwerte)

## English

This is an exploratory service-level measurement for #498, not a production
benchmark, latency target or CI gate. Use the [locked development environment and
disposable PostgreSQL 17 server](ci.md#disposable-postgresql-prerequisite) with
`BLOCKWART_TEST_PG_URL` set. Never point it at a live instance. The regular test
suite does not collect [this module](../tests/benchmarks/catalog.py); run explicitly:

```sh
python -m pytest -q -s tests/benchmarks/catalog.py
```

Each size gets an isolated clone of the migrated test database, seeded in bulk
and analyzed. Each group of ten has a host, one system, six services and two
devices: seven placement edges, five dependencies and one device attachment.
One service has N audit events with timestamp ties; each other object has one.
Every fifth event on the service involves a peer hidden from the restricted
reader. **B** is a catalog owner, **R** an editor on only the two services used
for the new edge (no access to their parents). Every size checks exact browse
order and counts, visible parent paths, peer filtering and newest-first event
order including ties, plus the new edge, changed flag, revision and ETag.

- **browse**: unfiltered `query_catalog_browse` and the English index context and HTML.
- **detail**: `get_catalog_object` for one service and its compatibility JSON.
- **history**: read-authorized `list_audit_events_for_object` alone. Its full JSON
  array is a size reference, **not** a public unpaged endpoint.
- **page**: first 50 events via `get_v1_audit_events`, cursor and JSON,
  without a total. Only the baseline (`af1f9c0`) included a full detail query.
- **add**: `create_object_relationship` for a new `supports` edge and the v1 JSON
  result. Each trial rolls back outside timing, so this is not a replay or a
  durability measurement.

Each call uses a fresh session. Total wall time spans initial policy construction
(**auth**), the operation including visibility checks and any command-side policy
refresh (**work**), and rendering (**render**). No HTTP transport, authentication,
session teardown or assertions are timed. One warm-up, then 20 samples per case
at 100 and 1,000 objects; five at 10,000 to bound runtime. Each p95 is a separate
nearest rank (19th of 20, **maximum of five**); do not add percentiles or infer
stable tail latency from these small samples.

A separate run measures driver execution time for all statements (**SQL**, not
server CPU), SELECT/WITH rows returned including repeated and scalar reads
(**rows**, not rows scanned), and ORM loads (**C/R/A**: objects, relationships,
audit events). The JSON output also lists other ORM loads and SELECT counts.
SQL time overlaps the relevant phase; it is not a component to add to p95.
Another run measures peak Python allocations with `tracemalloc`, not process
RSS or PostgreSQL memory. Body size is uncompressed UTF-8 bytes without headers.

### Decisions

These decisions reflect the baseline at `af1f9c0`. The [follow-up](#bounded-reads-follow-up-to-498)
shows the changes to detail and audit reads.

- Prioritize a targeted detail read with the same placement and visibility
  semantics. At N = 10,000, broad detail returned 23,000 rows after authorization
  for a 1,389-byte body. The initial broad policy alone returned 10,001 rows;
  narrowing the detail query would not remove that work.
- Page **before** materializing history. The v1 response was already paged but
  the query loaded every visible event plus the catalog detail model: 10,000
  events for B and 8,000 for R for just 50 returned at N = 10,000. Preserve
  instance and peer authorization before limiting, and the timestamp/ID order.
- Profile browse model construction before optimizing templates or SQL alone.
  At N = 10,000, broad browse took 53.85 s for the operation versus 1.02 s for
  rendering at p95. The separate operation SQL sample took 141 ms. Narrowing
  candidates is most relevant to restricted visibility; broad browse
  delivered 17.26 MB of HTML. The fixture scales both catalog and hot history,
  so it cannot isolate their individual effects on combined requests.
- Adding one edge at N = 10,000 loaded 10,000 objects and 20,000 relationship
  instances per scope (including repeat loads). Investigate that cost, but do
  not replace whole-graph validation with an endpoint-only check. A separate
  100-object control confirms idempotent replay, database rejection of duplicate
  edges and a second parent, and service rejection of a reverse attachment that
  closes a cycle. Direct SQL **can** insert that reverse edge with constraints
  enabled. In the same transaction the hidden, disconnected cycle then blocks an
  otherwise successful `supports` command with `relationship_cycle`; rollback
  leaves the source revision and edge set unchanged. This is a controlled
  storage inconsistency, not evidence that normal writes or legacy migration
  admit it: [source validation](../src/blockwart/db/graph_storage.py) checks the
  collection too. Any incremental approach needs equivalent cycle, uniqueness
  and placement guarantees and an explicit policy for existing inconsistencies.

### Bounded reads: follow-up to #498

The same explicit benchmark above passed all sizes and graph controls on
PostgreSQL 17.11, Python 3.12.3, SQLAlchemy 2.0.51 and psycopg2 2.9.12
(2026-12-28, `fsync=on`). Compare **rows returned after authorization**, not
timings: the host was shared and the database settings differ. The original
measurements below remain the baseline. Each pair is **before → after**.

| Objects | Detail B | Detail R | First 50 audit events B | First 50 audit events R |
|---:|---:|---:|---:|---:|
| 100 | 230 → 5 | 230 → 5 | 463 → 53 | 314 → 53 |
| 1,000 | 2,300 → 5 | 2,300 → 5 | 4,603 → 53 | 3,104 → 53 |
| 10,000 | 23,000 → 5 | 23,000 → 5 | 46,003 → 53 | 31,004 → 53 |

- The single-object read loads the service, two ancestors and two placements,
  then applies the same visibility rules as the catalog. The initial caller
  policy is separate: B still reads N + 1 rows and R reads three.
- The v1 audit page loads one kind, the graph-installation flag and 51 events
  including lookahead. SQL checks the current instance, peer readability and
  network path bindings before the keyset limit. A requested total or ambiguous
  historical reference can require an additional scalar query. Ordinary
  command updates skip the historical lookup when redaction would change
  neither details nor summary. Relationship pages select only visible incident
  edges and never decode audit history.
- The [read-cost tests](../tests/test_read_cost.py) also cover disconnected
  root creation with unrelated grants and placements. The server still locks
  the same rows; fewer rows cross the connection. For a credential reference,
  the database narrows responsibility candidates to potential links; the
  application still verifies the actual grants. Whole-graph validation on
  relationship writes (including placement of new children) is not removed.
  These bounds do not apply to a full HTML detail view with a catalog sidebar
  or to an explicit unpaged history read.

The remaining regression checks count work rather than elapsed time: one
visibility-scoped network index per explorer, one override document per
rendered catalog or object detail request, one shared grant traversal for an object's access list,
and one ordered event bucket per project task. None is a cross-request cache.

## Deutsch

Diese Messung für #498 untersucht die Anwendungsschicht. Sie ist weder ein
Produktivtest noch eine Latenzzusage oder eine CI-Schranke. Die [Testumgebung mit
festen Abhängigkeiten und separatem PostgreSQL 17](ci.md#disposable-postgresql-prerequisite)
einrichten und `BLOCKWART_TEST_PG_URL` nur auf den lokalen Wegwerfserver setzen.
Den [Benchmark](../tests/benchmarks/catalog.py) ausdrücklich mit
`python -m pytest -q -s tests/benchmarks/catalog.py` starten. Im normalen
Testlauf bleibt er außen vor.

Für jede Größe wird eine eigene Kopie der migrierten Testdatenbank in
Sammeloperationen befüllt und mit `ANALYZE` vorbereitet. Jede Zehnergruppe
enthält einen Host, ein System, sechs Dienste und zwei Geräte. Sieben
Platzierungen, fünf Abhängigkeiten und eine Geräteverbindung bilden die Kanten.
Ein Dienst hat N Auditereignisse mit teilweise gleichen Zeitstempeln, jedes
andere Objekt eines. Jedes fünfte Ereignis des Dienstes betrifft eine für **R**
verborgene Gegenstelle. **B** besitzt den gesamten Katalog, **R** hat nur lokale
Editorrechte für die beiden Dienste der neuen Verbindung, nicht für ihre
Eltern. Bei jeder Größe prüft der Test Anzahl und Reihenfolge der Objekte,
sichtbare Elternpfade, die Filterung der Gegenstellen, die absteigende
Ereignisfolge einschließlich gleicher Zeitstempel sowie die neue Kante,
Änderungskennzeichen, Revision und ETag.

- **browse**: ungefilterte Katalogabfrage, Vorlagenkontext und englische HTML-Ansicht.
- **detail**: einzelner Dienst als JSON der unversionierten API.
- **history**: vollständige autorisierte Historie allein. Das JSON-Array dient
  als Größenvergleich und ist kein öffentlicher Endpunkt ohne Seitenlimit.
- **page**: erste 50 Ereignisse über die v1-Route samt Cursor und JSON,
  ohne Gesamtzahl. Nur die Ausgangsmessung (`af1f9c0`) umfasste auch die
  vollständige Detailabfrage.
- **add**: neue `supports`-Kante über den regulären Befehl und v1-JSON.
  Außerhalb der Zeitmessung wird jede Transaktion zurückgerollt. Gemessen
  werden weder Wiederholungen einer bestehenden Kante noch dauerhafte Commits.

Jeder Aufruf verwendet eine neue Sitzung. Die Gesamtzeit umfasst Aufbau der
Berechtigungen (**auth**), Verarbeitung mit Sichtbarkeitsprüfung und ggf.
erneuter Berechtigungsprüfung im Schreibbefehl (**work**) sowie Ausgabe
(**render**). HTTP-Transport, Anmeldung, Sitzungsabbau und Testprüfungen zählen
nicht mit. Nach einem Aufwärmlauf folgen je Fall 20 Messungen bei 100 und
1.000 Objekten, zur Laufzeitbegrenzung fünf bei 10.000. Das p95 ist jeweils
der 19. von 20 sortierten Werten bzw. das **Maximum von fünf**. Die Perzentile
sind nicht addierbar und erlauben keine belastbare Aussage über seltene Ausreißer.

Ein separater Lauf erfasst die Ausführungszeit aller Anweisungen im Treiber
(**SQL**, keine Server-CPU-Zeit), zurückgegebene SELECT/WITH-Zeilen einschließlich
Mehrfachabrufen und Einzelwerten (**rows**, keine intern untersuchten Zeilen)
und vom ORM geladene Objekte, Beziehungen und Auditereignisse (**C/R/A**).
Weitere ORM-Ladevorgänge und SELECT-Anzahl stehen in der JSON-Ausgabe. Die
SQL-Zeit überschneidet sich mit der jeweiligen Phase. Ein weiterer Lauf misst
die Spitze der Python-Allokationen mit `tracemalloc`, nicht Prozess- oder
Datenbankspeicher. **Body** zählt unkomprimierte UTF-8-Bytes ohne Kopfzeilen.

### Entscheidungen

Stand der Ausgangsmessung: `af1f9c0`. Der [Nachtrag](#begrenzte-abfragen-nachtrag-zu-498)
zeigt die Änderungen an Detail- und Auditabfragen.

- Die gezielte Detailabfrage hat Vorrang. Platzierungs- und Sichtbarkeitsregeln
  müssen erhalten bleiben. Bei N = 10.000 lieferte die Detailabfrage mit voller
  Sicht nach der Autorisierung 23.000 Zeilen für 1.389 Byte Ausgabe. Die
  10.001 Zeilen des anfänglichen Berechtigungsaufbaus bleiben auch bei einer
  engeren Detailabfrage ein eigener Kostenpunkt.
- Die Historie bereits beim Lesen begrenzen. Die v1-Antwort war zwar paginiert,
  die Abfrage lud aber alle sichtbaren Ereignisse und das Detailmodell des Katalogs.
  Für 50 Ergebnisse bei N = 10.000 waren das 10.000 Ereignisse für B und 8.000
  für R. Objektinstanz und Gegenstellen vor dem Seitenlimit prüfen; bei gleichem
  Zeitstempel entscheidet weiterhin die ID.
- Bei der Übersicht zuerst den Modellaufbau untersuchen, nicht allein SQL oder
  Vorlagen optimieren. Bei N = 10.000 und voller Sicht betrug das p95 für die
  Verarbeitung 53,85 s, für die Ausgabe 1,02 s; die separate SQL-Stichprobe
  der Verarbeitung ergab 141 ms. Eine engere Vorauswahl ist besonders bei
  eingeschränkter Sicht sinnvoll. Bei voller Sicht waren es 17,26 MB HTML.
  Da Katalog und lange Historie gemeinsam wachsen, lassen sich ihre Anteile
  an kombinierten Abfragen hier nicht einzeln bestimmen.
- Für eine neue Kante lud das ORM bei N = 10.000 mit jeder Rolle 10.000 Objekte
  und 20.000 Beziehungen (mit Mehrfachabrufen). Diese Kosten untersuchen, aber
  die Gesamtprüfung nicht durch eine reine Prüfung der Endpunkte ersetzen.
  Eine Gegenprobe mit 100 Objekten bestätigt die idempotente Wiederholung.
  PostgreSQL verweigert doppelte Kanten und einen zweiten Elternknoten. Der
  Dienst lehnt die Rückkante eines Gerätezyklus ab, direktes SQL lässt sie bei
  aktiven Constraints zu. Danach blockiert der verborgene Zyklus in einer
  anderen Komponente in derselben Transaktion den zuvor erfolgreichen
  `supports`-Befehl mit `relationship_cycle`. Nach dem Rollback bleiben Revision
  und Kanten unverändert. Das belegt eine künstlich erzeugte Inkonsistenz,
  keinen regulären Schreib- oder Migrationsweg: Auch die [Quellprüfung](../src/blockwart/db/graph_storage.py)
  validiert die Gesamtheit der Kanten. Eine inkrementelle Prüfung muss Zyklen,
  Eindeutigkeit und Platzierungen ebenso absichern und den Umgang mit
  vorhandenen Inkonsistenzen klären.

### Begrenzte Abfragen: Nachtrag zu #498

Am 28.12.2026 bestand derselbe Benchmark mit PostgreSQL 17.11, Python 3.12.3,
SQLAlchemy 2.0.51 und psycopg2 2.9.12 (`fsync=on`) bei allen Größen auch die
Graphprüfungen. Die [Vorher-nachher-Tabelle](#bounded-reads-follow-up-to-498)
vergleicht **zurückgegebene Zeilen nach der Autorisierung**, nicht Laufzeiten:
Der Rechner war geteilt und die Datenbankeinstellungen unterschieden sich.
Die ursprünglichen Messwerte unten bleiben die Vergleichsbasis.

- Die Einzelabfrage lädt den Dienst, zwei Vorfahren und zwei Platzierungen
  und wendet dieselben Sichtbarkeitsregeln an wie der Katalog. Bei 10.000
  Objekten sank die Zahl der Zeilen für beide Rollen von 23.000 auf fünf.
  Der vorherige Berechtigungsaufbau liest für B weiterhin N + 1 Zeilen,
  für R drei.
- Für die ersten 50 Auditereignisse liest v1 die Objektart, den
  Installationsstatus des Graphen und 51 Ereignisse einschließlich eines
  weiteren für die Seitenerkennung. Das sind 53 Zeilen statt 46.003 für B
  und 31.004 für R bei 10.000 Objekten. SQL prüft die aktuelle Instanz,
  Leserechte auf Gegenstellen und Netzwerkpfadbindungen vor dem Seitenlimit.
  Eine angeforderte Gesamtzahl oder ein mehrdeutiger historischer Verweis
  kann eine zusätzliche Einzelwertabfrage erfordern. Bei regulären Änderungen
  entfällt die Historienabfrage, wenn die Schwärzung weder Details noch
  Zusammenfassung ändern würde. Beziehungsseiten laden nur sichtbare Kanten
  am Objekt und dekodieren keine Audithistorie.
- Die [Tests zum Leseaufwand](../tests/test_read_cost.py) prüfen auch das
  Anlegen eines Wurzelobjekts bei vorhandenen, unabhängigen Freigaben und
  Platzierungen. Der Server sperrt dieselben Zeilen, überträgt aber weniger.
  Für einen Zugangsdatenverweis grenzt die Datenbank mögliche Verknüpfungen
  für die Zuständigkeit ein; die Anwendung prüft weiterhin die Freigaben.
  Bei Beziehungsänderungen einschließlich der Platzierung neuer Kinder bleibt
  die Prüfung des gesamten Graphen erhalten. Die Grenzen gelten nicht für
  die HTML-Detailansicht mit Katalogseitenleiste oder den ausdrücklichen
  Abruf der vollständigen Historie.

Die übrigen Regressionstests zählen Arbeit statt Laufzeit: einen nach
Sichtbarkeit gefilterten Netzwerkindex pro Explorer, ein Dokument mit
Überschreibungen pro gerenderter Katalog- oder Objektdetailansicht, einen
gemeinsamen Durchlauf der Freigaben pro Objektzugriffsliste und eine
sortierte Ereignisliste je Projektaufgabe. Nichts davon wird über Anfragen
hinweg zwischengespeichert.

## Data / Messwerte

2026-12-28 · Blockwart `af1f9c0` · Linux x86-64, Ryzen 5 5500U (12 logical CPUs)
· Python 3.12.3 · SQLAlchemy 2.0.51 · psycopg2 2.9.12 · PostgreSQL 17.11,
Unix socket, `fsync=off`. Concurrent host activity / parallele Hostlast:
one-minute load sampled after each case / Einminutenlast nach jedem Fall:
4.54–13.74. No isolated CPU / keine CPU-Isolierung.
Full run / Gesamtlauf: 20 min 11 s. Compare work counts before timings on a
shared host. / Bei geteilter CPU zuerst die Zahl der gelesenen Zeilen vergleichen, dann die Zeiten.

Times / Zeiten: ms. Sizes / Größen: bytes. N = objects / Objekte.
B = broad / katalogweit, R = restricted / eingeschränkt.

| N | Scope | Case | p95 total | p95 auth / work / render | SQL auth / work | rows auth / work | ORM C/R/A | Peak | Body |
|---:|:---:|:---|---:|---:|---:|---:|---:|---:|---:|
| 100 | B | browse | 417.407 | 12.589 / 384.683 / 26.086 | 4.890 / 2.460 | 101 / 361 | 100/260/0 | 2881070 | 340951 |
| 100 | B | detail | 46.603 | 10.159 / 37.396 / 0.060 | 5.573 / 0.919 | 101 / 230 | 100/130/0 | 1016199 | 1387 |
| 100 | B | history | 12.290 | 9.249 / 3.055 / 0.229 | 4.246 / 1.064 | 101 / 101 | 0/0/100 | 456022 | 21299 |
| 100 | B | page | 92.958 | 11.847 / 81.263 / 0.109 | 6.581 / 5.816 | 101 / 463 | 102/260/100 | 1096014 | 10914 |
| 100 | B | add | 57.136 | 13.655 / 43.420 / 0.081 | 6.069 / 13.603 | 101 / 409 | 100/200/0 | 868747 | 171 |
| 100 | R | browse | 99.869 | 13.705 / 67.879 / 23.298 | 6.275 / 2.859 | 3 / 232 | 100/131/0 | 1234795 | 173368 |
| 100 | R | detail | 53.320 | 9.892 / 43.667 / 0.054 | 4.763 / 0.961 | 3 / 230 | 100/130/0 | 779814 | 708 |
| 100 | R | history | 12.864 | 8.784 / 3.822 / 0.252 | 5.168 / 1.480 | 3 / 81 | 0/0/80 | 189415 | 14859 |
| 100 | R | page | 88.643 | 12.215 / 76.345 / 0.104 | 6.967 / 5.687 | 3 / 314 | 102/131/80 | 778701 | 9551 |
| 100 | R | add | 57.555 | 13.516 / 46.262 / 0.102 | 4.984 / 13.944 | 3 / 313 | 100/200/0 | 413072 | 171 |
| 1000 | B | browse | 5622.065 | 25.999 / 5363.987 / 105.790 | 5.813 / 17.243 | 1001 / 3601 | 1000/2600/0 | 18089049 | 1879066 |
| 1000 | B | detail | 705.274 | 19.404 / 691.839 / 0.092 | 6.182 / 5.453 | 1001 / 2300 | 1000/1300/0 | 8579631 | 1388 |
| 1000 | B | history | 164.185 | 18.865 / 93.174 / 4.962 | 7.149 / 53.592 | 1001 / 1001 | 0/0/1000 | 3046238 | 215883 |
| 1000 | B | page | 847.796 | 16.638 / 833.859 / 0.212 | 5.247 / 46.201 | 1001 / 4603 | 1002/2600/1000 | 9453282 | 11064 |
| 1000 | B | add | 189.319 | 16.174 / 178.491 / 0.098 | 7.894 / 20.224 | 1001 / 4009 | 1000/2000/0 | 5938021 | 173 |
| 1000 | R | browse | 562.073 | 12.748 / 532.510 / 22.021 | 6.033 / 8.337 | 3 / 2302 | 1000/1301/0 | 7942282 | 173368 |
| 1000 | R | detail | 578.182 | 12.335 / 565.801 / 0.091 | 7.131 / 6.934 | 3 / 2300 | 1000/1300/0 | 8049815 | 709 |
| 1000 | R | history | 142.451 | 12.053 / 131.610 / 3.147 | 4.277 / 24.728 | 3 / 801 | 0/0/800 | 1729744 | 150940 |
| 1000 | R | page | 708.111 | 12.434 / 698.603 / 0.114 | 5.349 / 68.236 | 3 / 3104 | 1002/1301/800 | 7779248 | 9701 |
| 1000 | R | add | 351.020 | 13.758 / 338.686 / 0.100 | 8.311 / 22.543 | 3 / 3013 | 1000/2000/0 | 3725634 | 173 |
| 10000 | B | browse | 54991.217 | 556.309 / 53854.924 / 1018.170 | 9.975 / 141.124 | 10001 / 36001 | 10000/26000/0 | 169829787 | 17260081 |
| 10000 | B | detail | 5241.709 | 51.874 / 5189.695 / 0.140 | 7.020 / 70.762 | 10001 / 23000 | 10000/13000/0 | 88114132 | 1389 |
| 10000 | B | history | 615.774 | 142.087 / 542.297 / 38.147 | 9.692 / 25.686 | 10001 / 10001 | 0/0/10000 | 31719935 | 2188687 |
| 10000 | B | page | 8998.140 | 77.316 / 8952.112 / 0.528 | 8.522 / 236.224 | 10001 / 46003 | 10002/26000/10000 | 94037760 | 11214 |
| 10000 | B | add | 4655.702 | 554.747 / 4100.723 / 0.270 | 10.317 / 170.252 | 10001 / 40009 | 10000/20000/0 | 55633057 | 175 |
| 10000 | R | browse | 10303.286 | 22.647 / 10249.653 / 38.349 | 6.436 / 61.305 | 3 / 23002 | 10000/13001/0 | 80049923 | 173368 |
| 10000 | R | detail | 6141.768 | 14.132 / 6130.574 / 0.108 | 6.725 / 72.320 | 3 / 23000 | 10000/13000/0 | 80050876 | 710 |
| 10000 | R | history | 311.737 | 10.954 / 283.635 / 27.601 | 6.635 / 17.984 | 3 / 8001 | 0/0/8000 | 18027385 | 1533341 |
| 10000 | R | page | 6321.082 | 12.421 / 6308.555 / 0.107 | 4.618 / 74.703 | 3 / 31004 | 10002/13001/8000 | 80269421 | 9851 |
| 10000 | R | add | 1336.660 | 12.681 / 1326.336 / 0.098 | 4.982 / 70.004 | 3 / 30013 | 10000/20000/0 | 40078540 | 175 |
