# Blockwart · privater Pilot

**Entscheidung** Für einen betreuten Pilotbetrieb auf einem einzelnen Linux-x86-64-Rechner oder Windows mit WSL Ubuntu geeignet. Standard ist IPv4-Loopback. Für optionale private HTTPS-Freigaben gilt die [Installationsanleitung](linux.md). Produktionsdaten wurden nicht übernommen. Es wurde kein externes System umgestellt.

## Start

1. ZIP lokal in einen neuen, benutzereigenen Ordner entpacken. Keine bestehende Installation überschreiben. Kontrolliere die SHA-256-Prüfsumme der Verteilung vor dem Weitergeben. Verwende einen Ordner, dessen Inhalt nur den zuständigen Personen zugänglich ist.
2. Im entpackten Ordner Blockwart die Datei Start.cmd ausführen. Standardport 39741 muss frei sein. Bei belegtem Port die [Installationsanleitung](../README.de.md) für einen zweiten Ordner mit eigener Portnummer verwenden. Kein fremdes System beenden.
3. Einmaligen Einrichtungsschlüssel aus dem lokalen Editor verwenden. Passwort im Browser setzen. Zuerst ein Testobjekt anlegen und einen persönlichen Agentenzugang erstellen. Leserechte genügen für die erste Suche.
4. Über **MCP einrichten** den Skill herunterladen oder den Auftrag kopieren. Der Auftrag enthält keinen Tokenwert. Das Testen des Tokens prüft Blockwart lokal. Ein tatsächlicher Abruf zeigt sich im separaten Clientstatus. Pro Agent ein separates Konto, individuelle Rechte und ein eigener Token. Vollzugriff nur bewusst erteilen. Tresor und Datenquellen erst separat aktivieren.
5. Mit einer neuen Sitzung suchen. Ein eingeschränktes Testkonto darf weder versteckte Knoten noch Pfade oder Zähler daraus erhalten. Für einen freigegebenen Dienst müssen öffentliche und interne Adressen im Vollstand erscheinen. Erst danach die benötigten Objekte importieren. Jede Vorschau vor Übernahme prüfen.

## Betrieb und Grenzen

- Läuft OpenClaw auf einem anderen Rechner, ist dessen 127.0.0.1 ein anderes Ziel. Für einen ersten Test eignet sich auch ein bereits eingerichteter, vertrauenswürdiger privater Tunnel zu Blockwarts Loopback-Port mit derselben lokalen Portnummer. Ein HTTPS-Gateway darf ausschließlich den vorgesehenen Pfad /mcp weiterleiten. Den Ziel-Host auf 127.0.0.1 mit dem lokalen Port setzen, Authorization und MCP-Header weiterreichen. Die lokale Origin-Prüfung beibehalten. Keine allgemeine Freigabe der Oberfläche oder REST-API. Einrichtung und Test eines solchen Zugangs auf konkreter Hardware stehen aus.
- Der Assistent liefert Skill, Vorschau und Anleitung. Er schreibt nichts in OpenClaw. Die [optionale Schnellreferenz](agents-de.md) erfordert ausdrückliche Auswahl und einen bestätigten lokalen Zeitplan. Private Workspaces und den nächsten erfolgreichen Lauf kontrollieren.
- Nach Start.cmd läuft das Programm im Hintergrund. Nach Neustart ist der lokale Tresor gesperrt. Kein automatischer Systemdienst. Keine Hochverfügbarkeit. Für vorhandene Jobs die letzte erfolgreiche Ausführung kontrollieren. Für den Pilotbetrieb den Katalog klein halten und Wiederherstellungen üben. Fehlerbericht mit Zeitpunkt, Rolle und Arbeitsschritt dokumentieren, keine Geheimnisse oder vollständigen Datenantworten beifügen.
- Vor wichtigen Änderungen **Einstellungen → Sicherung erstellen**. Sicherungsdatei aus runtime separat geschützt aufbewahren. Originale ZIP-Datei und Entsperrsatz getrennt verwahren. Backups enthalten sensible Metadaten und verschlüsselte Werte, keine verwendbaren Agententokens. Die Sicherung ersetzt keinen externen OpenBao- oder Provider-Backupplan.

## Rückweg

Mit Stop.cmd die eigene Instanz beenden, den Datenordner erhalten und bei Bedarf den Agententoken widerrufen. Nur die eigens hinzugefügten Gateway-Einträge und Zeitpläne deaktivieren. Bei einer Wiederherstellung einen neuen leeren Ordner und die zur Sicherung gehörende Programmversion verwenden. [Wiederherstellung](../README.de.md) befolgen. Konten, Objektbestand, Verlauf und Rechte prüfen. Tokens neu ausstellen, Zeitpläne kontrolliert wieder aktivieren, Tresor separat entsperren. Bei Fehler den neuen Prozess beenden und die vorherige Installation unverändert lassen.

## Freigabegrenze

Gemessen wurde mit synthetischen Daten, lokalem Chrome, dem Python-MCP-Client und der OpenClaw-CLI. Eine aktive Chat-Sitzung, die Netzstrecke zum tatsächlichen Gateway, die Ausführung eines dauerhaft registrierten Jobs und echte Provider wurden nicht erprobt. Das vollständige frühere Prüfregister ist keine Einzelabnahme des Neubaus. Für offenen Netzwerkbetrieb, die alleinige Verwahrung kritischer Zugangsdaten oder unbeaufsichtigte Volladministration fehlt eine unabhängige Sicherheits- und Betriebsprüfung.

[Prüfprotokoll](verification-de.md) · [Werkzeugprüfung](mcp-checks-de.md) · [Einrichtung durch einen Agenten](agent-setup-de.md)
