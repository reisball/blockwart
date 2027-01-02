# MCP für Blockwart · Ergebnis der Werkzeugprüfung

Der angebotene Katalog umfasst vier Lesewerkzeuge. Ein Bearbeiter ohne Zusatzrechte erhält insgesamt acht, die volle Administration mit allen Zusatzfreigaben 21. Kein zusätzliches Werkzeug dient der Einrichtung oder der Memory-Pflege. Projektarbeit und andere Objekte nutzen genau einen Schreibweg. Die Prüfung umfasst die tatsächlichen Einträge aus tools/list und mindestens einen erfolgreichen Aufruf jedes Werkzeugs über /mcp. Die zusätzlichen Verbote und Konfliktfälle stehen in `tests/catalog.py` im Quellpaket.

## Gemessene Größe

Eine Messung auf dem synthetischen Katalog mit tiktoken und o200k_base. Gezählt wurde kompaktes UTF-8-JSON des Werkzeugkatalogs bzw. der fachlichen Antwort ohne JSON-RPC-Rahmen. Der Client kann Inhalte anders verpacken. Es sind keine abgerechneten Modellkosten. Die Testdaten enthalten zufällige IDs und Zeitstempel.

| Fall | Bytes | Tokens |
|---|---:|---:|
| Vier Lesewerkzeuge | 2.788 | 680 |
| Acht Werkzeuge zum Lesen und Bearbeiten | 6.200 | 1.510 |
| Alle 21 bei maximaler Freigabe | 12.877 | 3.092 |
| Dienst vollständig inspizieren | 5.233 | 1.486 |
| Suche mit Kurzprofil zum selben Dienst | 1.188 | 368 |
| Nur Treffer mit names_only | 163 | 55 |
| Unverändert bei gleichem ETag | 52 | 23 |
| Vier IDs mit Name und Typ in einem Aufruf | 318 | 104 |
| Eine lange Textänderung, vollständig | 15.458 | 3.270 |
| Dieselbe Änderung als gekennzeichneter Auszug | 606 | 151 |

Der Skill selbst umfasste 207 Tokens einschließlich Frontmatter. Die knappen Varianten liefern bewusst verschiedene Detailstufen. Ein typischer Einstieg über den Namen braucht einen Aufruf. Bei bekannter ID reichen gezielte Abschnitte. Komplexe Änderungen brauchen einen frischen Stand und bei Planpflicht zusätzlich eine Vorschau. Die täglichen Referenzen werden ohne Modell durch eine gebündelte Werkzeugabfrage gepflegt.

## Einzelprüfung

| Werkzeug | Erfolgreich ausgeführter Fall | Effizienz und Grenze |
|---|---|---|
| find | Dienst, Trefferliste, ETag | Kurze Treffer bei Mehrdeutigkeit. Standard mit Kontext für die Alltagsfrage. Die Suche läuft noch über den sichtbaren Bestand. |
| inspect | Vollstand und vier ausgewählte IDs | sections begrenzt Antworten, auch im Stapel. Nur angeforderte Graphteile werden berechnet. |
| trace | Pfad Runbook → Dienst → Dokument | Ein Aufruf über mehrere Kanten. Große ungerichtete Graphen bleiben ein Lasttestthema. |
| history | Langer Textvergleich | Zehn Ereignisse als Vorgabe. Große Texte mit truncated. Vollstand gezielt abrufen. |
| save_object | Aufgabe anlegen und versionieren | Ein Weg für Projektarbeit, Inventar und Wissen. Teiländerung über fields, Revision und Wiederholungsschlüssel. |
| link | Dokument und Dienst verknüpfen | Größtes Einzelschema mit 348 Tokens. Die Typen verhindern Raten. Mehrere Änderungen mit gemeinsamen Ausgangsständen möglich. |
| comment | Kommentar an Dokument | Kurze Bestätigung, keine Rückgabe des Dokuments. |
| reference | Externe Zugangsreferenz | Nur die Kennung. Rechte getrennt vom tatsächlichen Geheimnis. |
| define_field | VLAN-Feld planen und bestätigen | Zwei Aufrufe für kontrollierte Typänderung. |
| accounts | Kurzliste, Filter, Detailkonto | Einzelne ID für Rechte und Token-Metadaten. Bei vielen Konten limit und offset verwenden. |
| account | Eigenständigen Agenten anlegen | Explizite Rolle. Vor Änderungen vollständiges Konto lesen. |
| token | Ausstellen und widerrufen | Wert ist ein Geheimnis. Nur bei sicherer Übernahme außerhalb des Modells nutzen. |
| backup | Lokale Sicherung | Nur der Dateiname geht an den Agenten. |
| import | Vorschau und Plan anwenden | Bei großen Dateien UI bevorzugen. Der Inhalt wird zum Bestätigen erneut benötigt. |
| export | Katalog exportieren | Absichtlich umfangreich. Für eine Sicherung backup verwenden. |
| retire | Objekt entfernen | Revision und eigener Schlüssel. Entfernen bleibt getrennt vom Speichern. |
| probe | HTTP-Testziel | Einzelne Prüfung ohne dauerhaften Auftrag. |
| schedule | Aktivieren und Abschalten | Vorheriges Intervall und Revision schützen vor Überschreiben. |
| vault | KV-v2-Lesen am lokalen Testdienst | Separates Recht. Klartextantworten gehören ausschließlich in vertrauenswürdige Clients. |
| safe | Liste am Objekt | Objektfilter spart unnötige Einträge. Nur mit gesonderter Freigabe. |
| source | Liste der Datenquellen | Proxmox-Vorschau und Abgleich zusätzlich im unabhängigen HTTPS-Fixture-Test. |

Der vollständige Admin-Katalog ist für gewöhnliche Suchaufgaben teuer. Als Standard genügt der aufgabenbezogene Zugang. Alle Werkzeuge bleiben für entsprechend freigeschaltete Admin-Agenten verfügbar. Bei einem geteilten Gateway sind die Einträge je Agent zu isolieren. Werkzeugfilter ersetzen keine Rechteprüfung.

## Reproduktion

In WSL im Projektordner `python3 tests/catalog.py` ausführen. Das Skript arbeitet in einem neuen Testverzeichnis mit lokalen HTTP-Testantworten und legt die gemessenen synthetischen Nutzdaten unter test-runtime/catalog-metrics.json ab. Anschließend `python tests/count_tokens.py` mit tiktoken ausführen. Tests mit dem offiziellen SDK und der echten OpenClaw-CLI sind im [Prüfprotokoll](verification-de.md) beschrieben.
