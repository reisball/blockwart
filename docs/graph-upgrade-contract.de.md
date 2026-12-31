# Einen installierten PostgreSQL-Graphen aktualisieren

[English](graph-upgrade-contract.md) · [Aktuelle Migrationsanleitung](graph-migration.md)

Diese Anleitung gilt für [Entwicklungsstände von 0.3.0](../CHANGELOG.md#unreleased).
Die veröffentlichte Version v0.2.0 endet bei 0030. Für 0030 bis 0033 zuerst
[eine Arbeitskopie auf 0034 bringen](graph-migration.md#prepare-a-0034-working-copy).
Damit ist noch kein Graph installiert.

**Entscheidung:** Die Importgrenze für Altdaten bleibt bei `20261223_0034`
(0034). Heute ist das zugleich die einzige Alembic-Zielrevision des Pakets.
Beide Werte erfüllen unterschiedliche Aufgaben: Würde die Importgrenze mit
der Zielrevision steigen, könnten Migrationen auf einen noch nicht vorhandenen
Graphen zugreifen. Die Folgerevision unten ist ein **Vorschlag**, keine
ausgelieferte Migration und kein neuer Befehl.

## Ausgangszustand bestimmen

Bei einem installierten Graphen der Generation 1 zuerst die
[bisherigen Katalogentscheidungen klären](retiring-catalog-decisions.md).
Das explizite Upgrade stellt bekannte, bereinigte Register der Generationen
1 und 2 auf Generation 3 um. Es erkennt beide Varianten der Generation 2:
vor der Geräteerweiterung und bei einer Neuinstallation mit #778. Unbekannte
oder gemischte Definitionen brechen die Transaktion ab. Das gilt auch, wenn
eine gespeicherte Typzuordnung nicht mehr zu den Daten passt, etwa bei
`publications` als altem Zusatzfeld eines Projekts oder Runbooks. Solche
Konflikte vor dem Upgrade mit der bisherigen Anwendung klären. Die Alembic-Revision
bleibt 0034, mit und ohne Forschungslinks. Sie allein belegt keine
Kompatibilität. Auf der isolierten Kopie das Upgrade erproben und mit der
neuen Anwendung `/api/health/ready` prüfen.

Zuerst Identität, Suchpfad und Herkunft der Datenbank prüfen. Eine eigene
PostgreSQL-Zieldatenbank verwenden und als Eigentümer des Schemas arbeiten.
Für Installation, Upgrade und Prüfungen `BLOCKWART_DATABASE_URL` ausdrücklich
setzen. Beim Import ausschließlich die getrennten [URLs für Quelle, Sicherung
und Ziel](graph-migration.md#prepare-independent-copies) verwenden.

Ein **Graph** benötigt die Graphspeicherung mit dem erwarteten Typregister.
**Forschungsverweise** erfordern die Erweiterung `project_research_links`,
aber keine Einträge darin. Bei jedem vorhandenen Graphen Schreibzugriffe
anhalten, eine [Vollsicherung erstellen und separat wiederherstellen](deployment.md#backup-and-forward-recovery).
Die Wiederherstellung prüfen und das Upgrade dort erproben, bevor das
eigentliche Ziel geändert wird. Sicherung und passende Anwendung aufbewahren.
Ein reines Datenarchiv reicht nicht aus.

| Ausgangszustand | Heutiges Vorgehen | Erwartetes Ergebnis heute |
| --- | --- | --- |
| Neues, nachweislich leeres Ziel | `blockwart-db upgrade`; kein vorhandener Katalog zu sichern | 0034, Graph und Erweiterung in einer Transaktion |
| SQLite oder PostgreSQL ohne Graph auf 0030 (v0.2.0) bis 0033 | [Separate Arbeitskopie](graph-migration.md#prepare-a-0034-working-copy) mit `blockwart-db prepare-legacy` prüfen, danach mit `--apply` aktualisieren | Geprüfte Kopie auf 0034 ohne Graph. Original und Sicherung behalten; für den Import neue Sicherung und neues Ziel verwenden |
| Unveränderte SQLite-Quelle ohne Graph auf 0034 | Unabhängige SQLite-Sicherung prüfen. Auf einem leeren PostgreSQL-Ziel einmal `blockwart-db prepare-import` ausführen | Nur Importvorbereitung auf 0034, **kein Graph**; weiter mit dem Import |
| Vorbereiteter SQLite-Transfer oder unveränderte PostgreSQL-Quelle ohne Graph auf 0034 | Für PostgreSQL zwei getrennte vollständige Wiederherstellungen als Sicherung und Ziel nutzen. In beiden Fällen `blockwart-db migrate-graph` ausführen, Bericht prüfen, dann `blockwart-db migrate-graph --apply` | Bei Erstkonvertierung: 0034, Graph und leere Erweiterung. Vor weiteren Änderungen mit denselben unveränderten Eingaben nachprüfen |
| Installierter Graph auf 0034 ohne Erweiterung | `blockwart-db upgrade` | Weiterhin 0034; Typregister prüfen, leere Erweiterung mit Indizes und Triggern ergänzen |
| Installierter Graph auf 0034 mit Erweiterung | `blockwart-db upgrade` | Weiterhin 0034; Typregister und Tabellenstruktur prüfen, Verweise und Historie erhalten |
| Unerwartete, fehlende oder mehrere Revisionen in einem vorhandenen Katalog, unklare Herkunft oder ungültige Struktur | Anhalten. Befunde und Sicherungen aufbewahren; unterstütztes Vorgehen für die Quelle klären oder geprüfte Kopie wiederherstellen | Keine Reparatur, kein Überschreiben, kein Downgrade und keine Änderung der Revisionsmarkierung |

Eine Altquelle nie direkt konvertieren. Eine Wiederholung mit dem Ergebnis
`already_migrated` ergänzt keine fehlende Erweiterung. Die [Importprüfung](graph-migration.md#interrupted-or-repeated-execution)
auf 0034 abschließen. Danach gilt das Ziel als installierter Graph.

## Vorschlag für die erste Folgerevision

Erst ein künftiges Paket mit dieser Funktion würde über ein ausdrücklich
ausgeführtes **`blockwart-db upgrade`** auf seine einzige neue Zielrevision
wechseln. Den alten Dienst durchgehend offline lassen. Alembic nicht direkt
ausführen und die Revision weder per `stamp` noch von Hand setzen.

1. Bei Neuinstallation zuerst 0034 aufbauen und die Graphspeicherung samt
   Erweiterung installieren. Bei einem vorhandenen 0034-Graphen das Typregister
   prüfen und die Tabellenstruktur der Erweiterung prüfen oder die fehlende
   Erweiterung installieren. 0034 allein belegt keinen Graphen. Importvorbereitung
   und Konvertierung bleiben auf 0034.
2. Auf derselben PostgreSQL-Verbindung in derselben Transaktion die Folgerevision
   über Alembic anwenden. Vor dem Commit die genaue Zielrevision, Typregister,
   Erweiterung und neue Funktion prüfen. Auf der Zielrevision nur erneut prüfen.
   Bei anderen Revisionen oder fehlenden Pflichtfunktionen abbrechen. Keine
   unvollständigen Zustände auf Verdacht reparieren.
3. Bei Unterbrechung Zugriffe gesperrt lassen. Ist der Commit ungewiss, neu
   verbinden und Revision **und** Funktionen prüfen. Nur bei nachweislich
   unverändertem Ausgangszustand nach Klärung der Ursache erneut ausführen.
   Einen vollständigen neuen Zustand nur prüfen. Sonst anhalten. Vor erneuten
   Schreibzugriffen ist eine Rückkehr zur geprüften Sicherung mit passender
   Anwendung möglich, danach nur eine Vorwärtswiederherstellung.

## Kompatibilität und Nachweis

Heute vergleicht `blockwart-db check` die Revisionen. Die [Startbereitschaft](deployment.md#liveness-and-readiness)
prüft zusätzlich Typregister, Schreibzugriff und Eigentümer, **nicht** die
Erweiterung. Die [Zielprüfung beim Release](release-workflow.md#target-compatibility-and-explicit-upgrade)
prüft vor der Umschaltung Revision und Struktur der Erweiterung am tatsächlichen
Ziel. Ein erfolgreiches Upgrade einer Testkopie belegt kein Upgrade des Ziels.
Weder der Dienststart noch das Release migrieren dieses Ziel automatisch.

Vor Auslieferung einer Folgerevision müssen Installation, Zielrevision des
Pakets, `expected_schema_revision` des Releases, Kurztests für Wheel und
Container sowie Datenbankprüfungen übereinstimmen. Auf aktualisierter Kopie
und tatsächlichem Ziel dieselbe Revision und dieselben Funktionen verlangen;
die neue Funktion am Ziel ebenfalls schreibfrei prüfen. Die alte Anwendung
nicht mit der neuen Revision starten. Vor Freigabe des Zugriffs
`blockwart-db integrity` und `blockwart-db owners` ausführen, die Historie
abgleichen und die Startbereitschaft bestätigen.

Mit der [isolierten PostgreSQL-Testumgebung](ci.md#disposable-postgresql-prerequisite)
`python -m pytest -q tests/test_graph_upgrade_contract.py` ausführen. Nur in
einer temporären Alembic-Kopie ergänzt der Test einen Index für den
Erstellungszeitpunkt von Forschungsverweisen. Er prüft Neuinstallation,
Offline-Import, beide wiederhergestellten Graphvarianten, Abbruch vor dem
Commit, erneuten Versuch, Wiederholung, fehlenden Index und fremde Revision.
Er prüft weder eine produktive Folgerevision noch einen Serverabsturz oder
eine echte Umschaltung.
