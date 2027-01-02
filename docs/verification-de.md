# Lokaler Prüfstand

[Aktuelle Testbefehle und Browserprüfungen](development.md) · [Grenzen](verification.md)

Der Neubau ist eine laufende lokale Entwicklungsversion mit synthetischen Funktionstests. Der frühere Abgleich der 383 Prüfpositionen ist eine fachliche Planungsgrundlage. Er ist keine Abnahme dieser Implementierung. Eine Datenmigration ist aus dem Auftrag entfallen. Der Import ist eine eigenständige Produktfunktion.

## Nachweise und Grenzen

| Bereich | Geprüft |
|---|---|
| Einrichtung | Testinstallation in einem neuen Ordner mit Leerzeichen, Kopierprüfung, abweichender Loopback-Port, lokaler Agentenleitfaden, dreistufige Ersteinrichtung, MCP-Tokenprüfung und alternativer Einstieg über Einstellungen |
| Rust und Speicher | Echter Offline-Build, eingebettete SurrealDB mit SurrealKV, Schreibkonflikte, persistente Sicherung, Wiederherstellung in leeres Ziel, zwei Starts, Tokenentfernung und Tresorentsperrung |
| Fachkern | Sichtbare Links, versteckte Zwischenschritte, gleichzeitige interne und öffentliche Endpunkte, Pfade, Route mit längstem Präfix, Aliasauflösung, Mehrdeutigkeit, persönliche Felder und VLAN-Bereiche |
| Automatisierung | Teiländerung einer Version, Vorher und Nachher, Kontoname und Tokenkennung, veraltete Revision, wiederholte Anfrage, Suche nach Objekt, Feld, Akteur und Zeitpunkt |
| Rechte | Personen, Agenten, Teilbäume, Vollzugriff, Einschränkung von Tokens, nachträglich angepasste Rechte bei gleichem Schlüssel, Widerruf, Sperre und Schutz des letzten menschlichen Administrators |
| Tresor | Integritätsprüfung, falscher Entsperrsatz, persönliche und geteilte Bereiche, mehrere Werte je Konto und Objekt, Entzug, konkurrierende Schreibvorgänge, kein Testgeheimnis in Katalogantworten, Logs der geprüften Aktionen, Export oder Sicherung im Klartext |
| Datenquellen | Proxmox gegen einen lokalen HTTPS-Testserver mit eigener Test-CA, überprüftem Authorization-Header und simulierten API-Antworten. Vorschau, Konflikt, zeitgesteuerter Abruf, fehlende und wiederkehrende Gäste, manuelle Felder und Fehler |
| Externe Integrationen | HTTP, Gatus, Release-Tags und OpenBao KV v2 mit lokalen Testantworten. Keine echte Drittinstanz kontaktiert. Kein Nachweis der Kompatibilität mit einer konkreten Installation |
| Browser | Chrome mit isoliertem Profil. Inventar, mobile Breite, Navigation, Graph, Nutzer, Token, Feldeditor, Importe, Versionsverlauf, Tresor und Datenquellen |
| MCP | JSON-RPC, stdio-Adapter, berechtigungsabhängiger Katalog, selektive Antworten, mehrere Kurzprofile, Änderungserkennung, Sichtschutz, Berichte, Pfadsuche und gemeinsame Importformate |

Die [aktuelle MCP-Prüfung](mcp-checks-de.md) dokumentiert die Laufzeittests und den gemessenen Kontextumfang. Der HTTP-Zugang nutzt den zustandslosen JSON-Modus von [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports). Es gibt keinen eigenständigen SSE-Kanal.

## Reproduktion aus dem Quellpaket

Abhängigkeiten sind in Cargo.lock und package-lock.json festgehalten. Für eine eigene Kompilierung Rust und Cargo mit Edition 2024, Node, npm und Python ab 3.10 verwenden. Die Browserläufe benötigen Chrome. Die Testquelle benötigt OpenSSL. Für den lokalen Betrieb reicht das fertige Paket.

- Im Projektordner `npm ci` und `npm run build` für die Oberfläche.
- Unter Linux `cargo test --locked` und `cargo build --locked`. Die Tests verwenden `bin/blockwart-mcp`. Dafür die erzeugte Datei in einem gesonderten Testordner unter diesem Namen bereitstellen. Keine laufende Binärdatei überschreiben.
- Für die Testläufe eine eigene lokale Instanz mit `BW_DIR=test-runtime/suite BW_PORT=39742 ./bin/blockwart-mcp` starten. Die Ports 39742 bis 39747 müssen für diese isolierten Tests frei sein. Die Skripte legen Testkonten und synthetische Daten an und sind ausschließlich für wegwerfbare Testkataloge bestimmt.
- In dieser Reihenfolge `python tests/flow.py`, `python tests/permissions.py`, `python tests/context.py`, `python tests/operations.py` und `python tests/agent.py` aufrufen. Unter Windows ggf. `python -X utf8` nutzen.
- In WSL mit demselben Testordner `python3 tests/restore.py`, `python3 tests/roundtrip.py`, `python3 tests/integrations.py` und `python3 tests/proxmox.py` aufrufen.
- Browserprüfungen mit `node tests/browser.mjs`, `node tests/graph.mjs`, `node tests/wallet.mjs` und `node tests/source-ui.mjs`. Die Tests erzeugen Screenshots nur im Testordner.

Zusammenhängende Regression mit `python3 tests/verify.py` und Werkzeugprüfung mit `python3 tests/catalog.py` in Ubuntu aus dem Projektordner. Die Hauptprüfung erzeugt einen eigenen Katalog auf Port 39764, die Werkzeugprüfung einen weiteren auf 39765. Die Ports 39743 bis 39745 werden für getrennte Testinstanzen genutzt. Die Testdateien unter test-runtime bleiben außerhalb der Verteilung.

Für den offiziellen Python-Client wurde mcp 1.30.0 unter test-runtime/sdk-mcp installiert. Dazu eine frische Installationskopie auf Port 39755 unter test-runtime/Setup Probe 15 anlegen, `BW_TEST_COPY` auf `Setup Probe 15` setzen und `python tests/mcp_http.py` aufrufen. Danach prüft `python tests/openclaw_cli.py` getrennte Zugänge mit der isoliert unter test-runtime/oc-cli eingerichteten Windows-CLI. Dafür wurden die npm-Pakete openclaw 2026.12.26, node-win-x64 24.24.0 und @openclaw/fs-safe-win32-x64-msvc 0.29.1 ohne Installationsskripte verwendet. Der Test erzeugt ein eigenes Wegwerfprofil und führt die Befehle der Vorschau darin aus.

Für den Assistenten den Paketordner entpacken und aus dem Projektordner eine frische Testkopie mit `& 'C:\Pfad\zum\Paket\Blockwart\Install.ps1' -Destination (Join-Path (Get-Location) 'test-runtime/Setup Probe 2') -Port 39747 -Start` anlegen. Anschließend `node tests/setup.mjs` im Projektordner ausführen und nur die Testkopie mit deren Stop.cmd beenden. Der Test richtet in dieser neuen Kopie ein synthetisches Konto ein und validiert die Verbindung per MCP. Er darf ausschließlich auf der genannten Testkopie laufen.

Die Proxmox-Abfragen orientieren sich an der [Beschreibung des Versionsabrufs durch die Proxmox-Entwicklung](https://lists.proxmox.com/pipermail/pve-devel/2011-December/002239.html), am [Beispiel für Cluster-Ressourcen im Proxmox-Forum](https://forum.proxmox.com/threads/vm-param-for-cluster-resource-endpoint-returns-no-results.153632/) und am [Beispiel für die Token-Authentifizierung](https://forum.proxmox.com/threads/proxmox-api-optional-parameters.93076/). Maßgeblich für die lokalen Tests sind die in tests/proxmox.py festgelegten Antworten.

Offen bleiben insbesondere Last und Ausfallverhalten sehr großer Kataloge, ein externes Audit der Rechte und des Tresors, echter Betrieb gegen konkrete Proxmox-, GitHub-, Gatus- und OpenBao-Installationen sowie die vollständige fachliche Einzelabnahme. Die Proxmox-Version ist die am API-Einstieg gemeldete Version. GitHub-Links und Releases sind nutzbar, eine beidseitige Synchronisation von GitHub-Issues und Repositories gibt es nicht.
