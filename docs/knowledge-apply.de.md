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

Die schreibfreie Vorprüfung vergleicht IDs, Arten, Revisionen, kanonischen
Zustand und alle Relationship-Nachweise mit der aktuellen Datenbank. Sie weist
veraltete Revisionen, Manual-Override-Drift, fehlende Provenienz oder
Relationship-Evidenz, Konflikte, unsichere beziehungsweise ACL-förmige Inhalte
und wiederverwendete Quell-Einträge ab. Berechtigungen werden aus dem aktuellen
Principal- und Grant-Zustand berechnet. Bestehende Objekte und beide Endpunkte
einer neuen Relationship benötigen `discover` und `write`; neue Runbooks,
Decisions oder Projects erfordern zusätzlich einen aktiven globalen Catalog
Owner. Alle Ablehnungen verwenden denselben verdeckenden Fehler.

Nur Runbook, Decision und Project dürfen neu angelegt werden. Bei bestehenden
Assets dürfen ausschließlich ausdrücklich zugeordnete `data.*`-Felder bei
unveränderter Provenienz aktualisiert werden. Geheimnisse, ACL-Daten, Autoren,
Quell-Zeitstempel und Kommentare werden niemals importiert. Die normalen
kanonischen Objekt-, Provenienz-, Referenz- und Relationship-Prüfungen bleiben
vollständig aktiv. Apply prüft die geplanten Ersetzungen zusammen mit den
gespeicherten Verweisen, auch für unveränderte Decisions und Runbooks.
Selbstverweise und Zyklen über ein geprüftes Ziel stoppen Apply vor dem Backup.

Apply sperrt die Tabellen vor der Änderung und schreibt ein geschütztes
COPY-Archiv. Es liest das Archiv in temporäre Tabellen zurück und vergleicht
den logischen Zustand. Das Archiv enthält sensible Daten. Es sichert weder
DDL noch Sequenzstände, externe Dateien oder Geheimnisspeicher und ersetzt
kein PostgreSQL-Backup. Archiv und Receipt erhalten Modus `0400`. Unter der Schreibsperre werden Zustand und Berechtigung erneut
validiert. Eine einzige Transaktion führt optimistische Änderungen aus, prüft
die erwarteten Deltas, Owner-Abdeckung, Kommentar-Neutralität und Integrität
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

Das bestehende CLI-Feld `database_replaced=false` kennzeichnet einen Fehler
vor dem Commit. Bei `true` oder unklarem Ausgang die Schreiber gestoppt lassen
und Datenbank und Audit vor einem erneuten Versuch prüfen. Es findet kein
Dateitausch statt.

Die vollständigen Befehlsbeispiele und maschinenlesbaren Schema-Aufrufe stehen
in der [englischen Vertragsdokumentation](knowledge-apply.md). Automatisches
Data-Routing, Quelldatei-Löschung, Deployment, Runtime-Zugriff,
Credential-Auflösung und Remote-Schreibzugriffe bleiben ausdrücklich außerhalb
dieses Workflows.
