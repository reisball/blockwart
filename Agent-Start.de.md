# Blockwart gemeinsam einrichten

## 1. Zugriff vor der Installation klären

Frage zuerst: „Möchtest du Blockwart nur auf diesem Rechner nutzen oder auch von anderen Geräten im LAN aus?“

Nur lokal: Verwende die beim Start angezeigte Adresse (Standard: http://127.0.0.1:39741/). Auch localhost mit demselben Port funktioniert über IPv4. In einem separaten Container verweist 127.0.0.1 auf diesen Container.

Für das private LAN Server-IP, Port, vertrauenswürdiges TLS-Zertifikat mit IP-SAN und Client-IPs für Web und MCP getrennt abstimmen. [Einrichtungsanleitung](docs/linux.md) beachten. Bei fehlenden Voraussetzungen nachfragen, ob lokal gestartet oder gewartet werden soll. Keine Firewall-Regeln ändern.

Kläre, ob eine laufende Installation geöffnet oder ein eigener neuer Katalog eingerichtet werden soll. Frage, ob der Benutzer OpenClaw nutzt und auf welchem Rechner oder in welchem Container das Gateway läuft. Keine bestehenden Kataloge oder Datenbanken übernehmen. Bestehende Instanzen weder anhalten noch überschreiben.

Kläre bei einer Neuinstallation Zielrechner (Linux x86-64 oder Windows mit WSL Ubuntu), Zielordner und entpacktes Paket. Der Link zur Anleitung enthält keine Zugangsdaten. Ein Agent auf einem anderen Rechner braucht Zugriff auf das Paket am Zielort.

Bei einem laufenden Blockwart auf demselben Rechner genügt ein POST mit leerem JSON-Objekt an /api/status auf dem angegebenen lokalen Port. Alternativ aus dem zugehörigen Ordner ausführen.

    python -X utf8 agentcheck.py

Das Prüfprogramm zeigt Betriebsbereitschaft und Einrichtungsbedarf. Bei vorhandenem BLOCKWART_TOKEN prüft es die tatsächlich verfügbaren Werkzeuge. Kein Abruf der Inventardaten.

## 2. Neuinstallation nur bei Bedarf

Unter Linux die Prüfsumme kontrollieren. Im entpackten Paket `python3 install.py ~/blockwart --lang de --check` mit vereinbartem Ziel ausführen und anschließend ohne `--check` wiederholen. Im installierten Ordner mit `./run-local.sh` starten oder den systemd-Dienst einrichten. `python3 agentcheck.py` nennt die Adressen. Auf dem Server liegt der Schlüssel in `runtime/setup.key`, im gewählten Datenverzeichnis oder beim Dienst unter `/var/lib/blockwart/setup.key`. Ein Neustart ersetzt ihn bis zur Einrichtung. Danach wird er gelöscht.

Unter Windows einen noch nicht vorhandenen Zielordner und einen freien Port. Standard ist 39741. Nenne Ziel und Port vor dem Kopieren. Im entpackten Paket in PowerShell zuerst die Prüfung aufrufen. Beispielpfad an die Entscheidung des Benutzers anpassen.

    .\Install.ps1 -Destination 'C:\Apps\Blockwart' -Port 39741 -Check

Bei erfolgreicher Prüfung und beauftragter Installation denselben Befehl ohne -Check mit -Start ausführen. Er kopiert nur die benötigten Programmdateien, prüft die Kopie und startet im Hintergrund. Das Ziel muss neu sein und der übergeordnete Ordner bereits existieren. Keine externen Skripte oder Installer nachladen. Bei fehlender WSL-Umgebung den konkreten Bedarf nennen und die Systemeinrichtung separat abstimmen.

## 3. Benutzer und Agent

Öffne die ausgegebene lokale Adresse. Der Benutzer legt im Assistenten sein Administratorkonto mit eigenem Passwort an. Start.cmd zeigt im lokalen Editor den einmaligen Schlüssel aus runtime/setup.key. Keine Schlüssel, Passwörter oder Tokenwerte in den Chat übernehmen. Bei bereits eingerichtetem Konto mit dem angemeldeten Benutzer unter Einstellungen die Einführung erneut öffnen.

Frage den Benutzer bei OpenClaw ausdrücklich „Soll ich Blockwart direkt in deinem OpenClaw einrichten? Soll ich auch für weitere Agenten eigene Zugänge vorbereiten?“ Wenn er das wünscht, ermittle im gewählten Gateway-Profil zuerst vorhandene Einträge. Das folgende Hilfsprogramm aus dem Paket benötigt Python ab 3.10 und die lokale OpenClaw-CLI. Auf Linux bei Bedarf python3 verwenden.

    python -X utf8 openclaw_setup.py

Zeige die gefundenen Agenten mit ihrem Status. Nur diese gekürzte JSON-Ausgabe kann im Assistenten unter „Vorhandene OpenClaw-Agenten prüfen“ eingesetzt werden. Der Browser greift nicht auf das Gateway zu. Gleiche mit vorhandenen Blockwart-Konten ab. „Eingetragen“ bestätigt nur den Servernamen. Bestehende, anders benannte oder deaktivierte Einträge prüfen und erhalten. Niemals einen neuen Token allein zur Prüfung erzeugen.

Kläre für jeden gewünschten Agenten die Aufgaben. Biete Lesen, gezielte Objektfreigaben, Bearbeiten oder ausdrücklich bestätigte Administration an. Der Benutzer kann beim zweiten Schritt ein eigenes Agentenkonto erstellen. Alternativ kann ein berechtigter Installationsprozess die Kontenverwaltung verwenden, sofern er den Token direkt geschützt ablegen kann. Keine geheimen Antworten im Modellkontext ablegen. Laufzeit bis Widerruf, Tresorzugriff und Vollzugriff sind getrennte Entscheidungen. Spätere Änderungen an Rollen, Freigaben und Zugriffsmodus können mit demselben Schlüssel erfolgen.

## 4. OpenClaw über MCP verbinden

Im dritten Schritt die echte OpenClaw-ID und den Standort prüfen. Bei bestehendem Zugang unter Benutzer & Agenten am Token „MCP einrichten“ öffnen. Für denselben Netzwerkraum genügt die angezeigte lokale /mcp-Adresse. Auf einem anderen Rechner oder in einem eigenen Container ist 127.0.0.1 eine andere Maschine. Dort braucht es einen vertrauenswürdigen privaten HTTPS-Zugang zu genau /mcp oder einen bereits autorisierten lokalen Tunnel. Keine Freigabe, Portöffnung oder Umkonfiguration des Netzes ohne Auftrag. Die Weboberfläche und /api bleiben lokal.

Mit „Auftrag für OpenClaw kopieren“ erhältst du den Vorschau-Befehl, die öffentliche Token-ID und den Namen der Variablen. Der Benutzer hinterlegt den Token einmalig im geschützten Speicher für das Gateway und den Einrichtungsprozess. Keine Werte in Befehle, Chat oder Konfigurationsdateien kopieren. Zieladresse, Profil und geplante Änderungen mit dem Benutzer abgleichen. Mit --test den Token und die öffentliche ID am vereinbarten Ziel prüfen. Das Hilfsprogramm ändert OpenClaw nicht. Seine Ausgabe enthält Befehle als Argumentlisten. Nur bei bestätigtem Auftrag im richtigen Profil ausführen. Niemals aus den Listen Shell-Text erzeugen. Zuerst die Sperren der anderen Agenten setzen und kontrollieren. Erst danach den neuen MCP-Server hinzufügen. Bei Fehler oder veränderter Agentenliste anhalten und neu abgleichen. Das Gateway nicht von selbst stoppen.

Prüfe in einer neuen Sitzung des Zielagenten die Blockwart-Suche. Kontrolliere, dass die übrigen Agenten dessen Werkzeuge nicht verwenden können. Bei leerem Bestand ist eine leere Suche korrekt. Melde getrennt, ob der Token gültig ist, ob der Server in OpenClaw eingetragen ist und ob ein tatsächlicher Zugriff funktioniert hat. Frage jetzt auch nach noch offenen Agenten. Für jeden „Weiteren Agenten anlegen“ wählen und Rechte neu festlegen. Pro Agent ein eigenes Konto und ein eigener Token. Bei später neu hinzugefügten Gateway-Agenten die Sperren vor Benutzung kontrollieren.

Für andere Clients steht „Andere“ mit Streamable HTTP oder lokalem stdio zur Wahl. Den stdio-Adapter mit python und den Argumenten -X, utf8 und dem absoluten Pfad zu mcp.py neben Start.cmd starten. BLOCKWART_TOKEN aus dem geschützten Speicher beziehen.

## 5. Skill und private Schnellreferenz

Biete den mitgelieferten Skill skills/blockwart/SKILL.md an. Im lokalen Browser ist er unter /SKILL.md verfügbar. Bei Zustimmung im privaten Workspace des jeweiligen Agenten als skills/blockwart/SKILL.md ablegen. Vorhandene Skills vergleichen. Eine neue Sitzung lädt den aktuellen Stand. Ein eigenes OpenClaw-Plugin ist nicht erforderlich.

Frage pro Agent „Möchtest du bis zu acht wichtige Maschinen direkt im Kontext haben? Welche sollen es sein? Soll ich die Liste täglich ohne Sprachmodell abgleichen?“ Bei einem leeren Katalog die Auswahl nach dem ersten Import anbieten. Nur bei Zustimmung blockwart_memory.py mit den gleichen Parametern --agent, --url und --token-id aufrufen. Für die Erstauswahl pro Objekt --pin ID anfügen, die Vorschau prüfen und mit --apply bestätigen. Für andere Clients dieselben wenigen IDs nur im privaten, freigegebenen Speicher pflegen.

Bei gewünschter täglicher Pflege erst bestehende Aufgaben prüfen. Als OpenClaw-Befehlsjob mit --command-argv und --no-deliver im richtigen Profil oder als lokalen Timer den gleichen Abgleich mit --apply ohne --pin ausführen. Absolute Pfade verwenden. Den Token ausschließlich aus dem geschützten Prozessumfeld beziehen. Kein Shell-Befehl mit Geheimnissen. Den ersten Lauf und den nächsten Termin prüfen. Fehlt der Zugriff auf den Token im Job, die Aufgabe als offen melden. Bei eigener Löschung oder Umbenennung sofort abgleichen. Nur der markierte Abschnitt in MEMORY.md gehört diesem Abgleich.

## 6. Passende Datenquelle anbieten

Frage nach dem ersten sinnvollen Bestand. Wenn der Benutzer Proxmox nutzt, biete den lesenden Import mit Vorschau an. Sonst stehen JSON, CSV, Markdown, manuelle Erfassung oder synthetische Beispiele zur Wahl. Proxmox VE ist der vorhandene Inventar-Connector. HTTP, Gatus, Release-Abfragen und OpenBao sind optionale Integrationen mit anderen Aufgaben.

Bei Proxmox erst nach Freigabe den Host oder Standort und die HTTPS-Adresse klären. Der Benutzer hinterlegt einen dedizierten Lesetoken direkt im eigenen persönlichen Tresorbereich am Zielobjekt. Der Besitzer des Eintrags bindet ihn in Datenquellen an die URL. Wenn der Agent keine passende Berechtigung besitzt, führe den Benutzer durch die UI. Keine Zugangsdaten im Chat anfordern, keine Zertifikatsprüfung umgehen. Die Vorschau mit dem Benutzer prüfen, bevor Objekte übernommen werden. Einen regelmäßigen Abgleich nur bei gewünschtem Intervall aktivieren. Nach Neustarts muss der lokale Tresor entsperrt werden.

## 7. Abschluss

Nenne Installationsordner, lokale URL, getestete Agentenrechte, aktive Datenquellen und offene Entscheidungen. Zeige Einstellungen für die Sicherung und Stop.cmd zum Beenden. Datenquellen und weitere Agenten können jederzeit später ergänzt werden. Es gibt keine automatische Veröffentlichung oder Ferninstallation.
