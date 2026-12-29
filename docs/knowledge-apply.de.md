# Geprüftes Knowledge-Apply und Rollback

`blockwart-knowledge-apply` ist der offline ausgeführte, ausdrücklich
schreibende Begleiter des schreibfreien Befehls
[`blockwart-knowledge-plan`](knowledge-planning.md). Der Planner erhält keinen
Apply-Schalter; HTTP, UI, MCP und der laufende Dienst stellen diese Funktion
nicht bereit. Beide Befehle verlangen einen bereits migrierten PostgreSQL-Katalog.
Vor dem [Umstieg](graph-migration.md) alte Wiederherstellungen abschließen.
Alle Schreiber einschließlich Login und Hintergrunddiensten bis zur Abnahme
anhalten. Der Datenbankbenutzer benötigt Eigentümerrechte an den Tabellen
und das Recht, temporäre Tabellen anzulegen. Passwörter nicht in die
Kommandozeile schreiben.

Der Aufrufer muss die drei unabhängig aufbewahrten Digests eines
`apply_ready=true`-Plans angeben: Klassifikation, Ziel-Snapshot und Plan. Apply
lädt Manifest und bereinigten Snapshot neu, prüft das geschlossene
Quellen-Bundle, Implementierungs-Commit und -Tree sowie alle Schema- und
Planner-Versionen und baut exakt den Phase-A-Plan erneut. Jede Abweichung endet
vor Backup und Transaktion.

Apply prüft zusätzlich die [Batch-Grenzen](knowledge-apply.md#apply-contract):
höchstens 1.000 Manifest-Einträge einschließlich übersprungener Einträge,
500 verschiedene geplante Ziele und 1.000 verschiedene geplante Beziehungen.
Auch bei `apply_ready=true` kann `apply_batch_too_large` auftreten. Größere
Bestände aufteilen und jeden Batch mit aktuellem Ziel-Snapshot neu planen.

Die schreibfreie Vorprüfung vergleicht IDs, Arten, Revisionen, kanonischen
Zustand und alle Relationship-Nachweise mit der aktuellen Datenbank. Sie weist
veraltete Revisionen, Manual-Override-Drift, fehlende Provenienz oder
Relationship-Evidenz, Konflikte, unsichere beziehungsweise ACL-förmige Inhalte
und wiederverwendete Quell-Einträge ab. Berechtigungen werden aus dem aktuellen
Principal- und Grant-Zustand berechnet. Alle bestehenden Objekte im Snapshot
benötigen `discover` und `write`, auch Beziehungsendpunkte und Objekte, die
nur in `data` referenziert sind. Neue Runbooks, Decisions oder Projects
erfordern zusätzlich einen aktiven globalen Catalog Owner. Alle Ablehnungen
verwenden denselben verdeckenden Fehler.

Nur Runbook, Decision und Project dürfen neu angelegt werden. Bei bestehenden
Assets dürfen ausschließlich ausdrücklich zugeordnete `data.*`-Felder bei
unveränderter Provenienz aktualisiert werden. Geheimnisse, ACL-Daten, Autoren,
Quell-Zeitstempel und Kommentare werden niemals importiert. Die normalen
kanonischen Objekt-, Provenienz-, Referenz- und Relationship-Prüfungen bleiben
vollständig aktiv. Apply prüft die geplanten Ersetzungen zusammen mit den
gespeicherten Verweisen, auch für unveränderte Decisions und Runbooks.
Selbstverweise und Zyklen über ein geprüftes Ziel stoppen Apply vor dem Backup.

Das Backup-Verzeichnis muss bereits existieren, dem ausführenden Benutzer
gehören und darf für Gruppe und andere nicht schreibbar sein (empfohlen:
`0700`). Das Dateisystem muss Hardlinks und fsync unterstützen.

Apply sperrt die Tabellen vor der Änderung und schreibt ein geschütztes
COPY-Archiv. Es liest das Archiv in temporäre Tabellen zurück und vergleicht
den logischen Zustand. Das Archiv enthält sensible Daten. Es sichert weder
DDL noch Sequenzstände, externe Dateien oder Geheimnisspeicher und ersetzt
kein PostgreSQL-Backup. Archiv und Receipt erhalten Modus `0400`. Unter der
Schreibsperre werden Zustand und Berechtigung erneut validiert. Eine einzige
Transaktion führt optimistische Änderungen aus, prüft die erwarteten Deltas,
Owner-Abdeckung, Kommentar-Neutralität und Integrität
und schreibt genau einen begrenzten Audit-Eintrag. Dieser enthält nur Digests,
Anzahlen, IDs und typisierte Relationship-Identitäten. Eine Identität enthält
Endpunkt-Referenzen und Relationship-Typ sowie einen domänengetrennten Digest
der kanonischen Metadaten; Metadaten, Feldwerte und Dokumenttexte selbst
werden nie aufgenommen.

Ein identischer zweiter Apply prüft den dauerhaften Batch-Nachweis und den
aktuellen Post-State-Digest und liefert ohne neues Backup oder neuen Audit-Eintrag
`changed=false` und `replayed=true`. Klassifizierung, Zielstand, Quellpaket,
Quellenzahl und Änderungsbilanz müssen mit dem geprüften Plan übereinstimmen.
Unabhängige Aktivitäten wie eine Anmeldung verhindern die Wiederholung nicht.
Ein anderer Plan darf dasselbe Paar aus `source_id` und `entry_id` nicht
wiederverwenden. Neue Audits trennen die IDs mit `|`, das in keiner ID
zulässig ist. So bleiben `ops/net|check` und `ops|net/check` auch über mehrere
Batches hinweg unterscheidbar. Ältere Audits mit `/` als Trennzeichen bleiben
lesbar. Bei mehreren Schrägstrichen lässt sich die ursprüngliche Trennstelle
nicht bestimmen. Der alte Schlüssel sperrt deshalb weiterhin jedes Paar, das
unter einem anderen Plan denselben alten Schlüssel ergeben würde.

**Fehlt das Apply-Ergebnis**, die Schreiber gestoppt lassen. Bei `apply`
schließt `database_replaced=false` einen Commit nicht aus: `apply_evidence_drift`
kann auch bei der Prüfung nach dem Commit auftreten. In der Datenbank prüfen,
ob genau ein `knowledge_apply`-Audit zum `plan_digest` vorliegt und die
betroffenen Objekte und Beziehungen dem erwarteten Endzustand entsprechen.
Backup-Dateien allein belegen keinen Commit.

Bei passendem Audit und unverändertem Endzustand denselben Apply-Befehl mit
identischen Eingaben und demselben Backup-Pfad wiederholen. Bei `changed=false`
und `replayed=true` die zurückgegebenen Werte für `backup_receipt_digest`,
`post_state_digest` und `database_state_digest` mit dem Plan-Digest für den
Rollback sichern. Das bestätigt nicht den Zustand der gesamten Datenbank.
Unklarheiten oder Abweichungen vor weiteren Schreibzugriffen klären.

Rollback ist ein eigener Unterbefehl. Er verlangt Receipt-Digest, Plan-Digest,
Post-State-Digest und den von Apply gelieferten vollständigen
Datenbank-Digest. Receipt, schreibgeschütztes Backup, Backup-Integrität,
aktueller Catalog Owner, Apply-Nachweis und Live-Zustand werden erneut geprüft.
Jede zwischenzeitliche Katalog- oder Audit-Änderung blockiert den Rollback.
Die Wiederherstellung prüft das Archiv in temporären Tabellen, entfernt
die Ergänzungen des Batches und stellt betroffene Katalogfelder und
Revisionszähler in einer gesperrten Transaktion wieder her. Nur der Trigger
`catalog_revision_advance` wird dabei vorübergehend ausgesetzt und wieder
aktiviert. Sequenzen laufen weiter. Erst wenn der logische Zustand vor dem
Import bestätigt ist, werden Rollback-Audit und Wiederherstellung gemeinsam
festgeschrieben. Eine neue Verbindung prüft das Ergebnis. Ein erneuter
Rollback scheitert, weil der Apply-Nachweis nicht mehr vorhanden ist.

Nur bei `rollback` kennzeichnet `database_replaced=false` einen Fehler vor
dem Commit. Bei `true` oder unklarem Ausgang die Schreiber gestoppt lassen
und Datenbank und Audit vor einem erneuten Versuch prüfen. Es findet kein
Dateitausch statt.

Die vollständigen Befehlsbeispiele und maschinenlesbaren Schema-Aufrufe stehen
in der [englischen Vertragsdokumentation](knowledge-apply.md). Automatisches
Data-Routing, Quelldatei-Löschung, Deployment, Runtime-Zugriff,
Credential-Auflösung und Remote-Schreibzugriffe bleiben ausdrücklich außerhalb
dieses Workflows.
