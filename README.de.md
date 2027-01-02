# Blockwart lokal

**0.3.5 · Entwicklungsstand.** Für eine Neuinstallation ein leeres Verzeichnis und Testdaten verwenden. Für die eingebettete 0.3.0 gibt es einen [Updateweg](#updates). Ein Merge auf main veröffentlicht kein Release.

[Ordnerstruktur](docs/development.md#repository-layout) · [Aus dem Quellcode bauen](docs/development.md#build-from-source) · [CI und Tests](docs/development.md#continuous-integration)

[English](README.md) · [Dokumentation](docs/README.md) · [Entwicklung](docs/development.md)

Beim ersten Besuch ist Englisch voreingestellt. Deutsch sowie Hell- und Dunkelmodus lassen sich vor der Anmeldung und in der Anwendung umschalten. Unter **Einstellungen** kann das Gerätedesign übernommen werden. Die Auswahl wird in diesem Browser pro Adresse gespeichert.

Blockwart läuft auf Linux x86-64 oder unter Windows mit WSL Ubuntu. Im Paket sind Server und Webclient enthalten. Die Einrichtung verwendet Python 3.10 oder neuer.

**Angemeldet bleiben** ist beim Anmelden zunächst ausgeschaltet. Ohne Häkchen gilt die Sitzung nur im aktuellen Tab und höchstens acht Stunden. Mit Häkchen kannst du Blockwart im selben Browser unter derselben Adresse bis zu 30 Tage ohne erneute Anmeldung öffnen. Verwende das nur auf einem vertrauenswürdigen Gerät. Abmelden beendet die Sitzung in allen zugehörigen Tabs. Auch ein Passwortwechsel, eine Kontosperre oder ein Neustart des Blockwart-Servers beendet die Sitzung.

## Updates

Unter **Einstellungen → Softwareupdates** können Administratoren die installierte Version sehen und auf Wunsch GitHub nach einem passenden Paket und den Änderungen fragen. Ab 0.3.1 im Installationsordner unter Linux `./blockwart update`, unter Windows mit WSL `.\Update.ps1` ausführen. Für den mitgelieferten Systemdienst gilt `sudo /opt/blockwart/blockwart update`. Zum Prüfen ohne Installation `--check` oder `-Check` anhängen. Ohne veröffentlichtes Rust-Paket ein vertrauenswürdig geprüftes lokales ZIP verwenden.

**Erstes Update von 0.3.0** · Das neue ZIP separat entpacken. Im neuen Ordner Blockwart mit dem bisherigen Installationsordner als Ziel arbeiten. Die bisherige Instanz muss eingerichtet sein und laufen. Pfade und SHA-256-Wert anpassen. Unter Linux beispielsweise `python3 -I updates.py update --target "$HOME/blockwart" --package "$ZIP" --sha256 "$SHA"`. Unter Windows `.\Update.ps1 -Destination 'C:\Apps\Blockwart' -Package $zip -Sha256 $sha`. [Ausführliche Anleitung und Wiederanlauf](docs/updates.md)

**Vor dem Update sichern** ist ab Updater 0.3.4 standardmäßig auf **Ja** gesetzt. Unter **Einstellungen → Softwareupdates → Update durchführen** die gewünschte Option wählen und den angezeigten Befehl auf dem Host ausführen. Für den ersten Wechsel von einer älteren Installation den Updater aus dem separat entpackten neuen ZIP verwenden.

| Auswahl | Linux | Windows mit WSL |
| --- | --- | --- |
| Einmal ohne Sicherung aktualisieren | `./blockwart update --no-backup` | `.\Update.ps1 -NoBackup` |
| Einmal mit Sicherung aktualisieren | `./blockwart update --backup` | `.\Update.ps1 -Backup` |
| Nur den Standard auf Nein setzen | `./blockwart update --set-backup no` | `.\Update.ps1 -SetBackup no` |
| Nur den Standard auf Ja setzen | `./blockwart update --set-backup yes` | `.\Update.ps1 -SetBackup yes` |

Die einmaligen Schalter funktionieren auch beim lokalen ZIP. Die Standardauswahl gilt für die jeweilige Installation und bleibt bei Updates erhalten. `--check` bzw. `-Check` zeigt die wirksame Auswahl an.

**Ja** sichert vor dem Wechsel Programm, Konfiguration und Katalog unter `.updates/`. Bei einem Fehler stellt der Updater das frühere Programm und den passenden Katalog wieder her. **Nein** überspringt die Sicherung und lässt frühere Sicherungen unberührt. Für den Wiederanlauf hält der Updater vorübergehend nur die alten Programmdateien über Hardlinks verfügbar. Änderungen am Katalog lassen sich dann nur mit einer eigenen Sicherung rückgängig machen.

Der Updater prüft in beiden Fällen den Neustart. Gültige Agent-Tokens, Rechte, Zeitpläne, Quellen und Tresordaten bleiben erhalten. Nach dem Neustart erneut anmelden und den Tresor entsperren. Sichere den Installationsordner gegen fremden Zugriff. Bei einer unterbrochenen Aktualisierung mit vorhandener Markierung `.update-pending` die Option `--recover` oder `-Recover` verwenden. Der Updateweg gilt für die eingebettete Rust-Version ab 0.3.0.

## Start des privaten Pilotbetriebs

**Möchtest du Blockwart nur auf diesem Rechner nutzen oder auch von anderen Geräten im LAN aus?** [Kläre den Zugriff vor der Installation](docs/agent-setup-de.md#1-zugriff-vor-der-installation-klären). Standard ist der lokale IPv4-Zugriff über `127.0.0.1` oder `localhost` mit dem konfigurierten Port. Für HTTPS im privaten LAN müssen Serveradresse, Zertifikat und erlaubte Client-IPs für Web und MCP bestätigt werden.

**Linux** — Prüfsumme mit `sha256sum -c Blockwart-lokal.sha256` prüfen, ZIP in einen neuen privaten Ordner entpacken und im Ordner Blockwart `python3 install.py ~/blockwart --lang de` ausführen. Dann im Zielordner `./run-local.sh` starten. Den Schlüssel auf dem Server unter `runtime/setup.key`, bei eigenem `BW_DIR` dort oder beim Dienst unter `/var/lib/blockwart/setup.key` vertraulich lesen. Vor der Ersteinrichtung ersetzt ein Neustart den Schlüssel, danach wird er gelöscht. Für die Rückkehr zum lokalen Betrieb im Zielordner `python3 access.py --local-only` ausführen und neu starten. [Installations- und Dienstanleitung](docs/linux.md).

[Freigabe, Voraussetzungen und Rückweg](docs/pilot-de.md) · [Werkzeugprüfung und Messwerte](docs/mcp-checks-de.md) · [Skill](skills/blockwart/SKILL.md)

MCP über Streamable HTTP läuft im selben Rust-Prozess unter `/mcp`. Für den optionalen lokalen stdio-Adapter, die OpenClaw-Vorschau und die Schnellreferenz wird Python ab 3.10 benötigt. Im Assistenten kann der Benutzer für jeden Agenten getrennt entscheiden, ob er den Skill und eine privat gepflegte Kurzliste möchte. Blockwart verändert keine OpenClaw-Installation und richtet keine Netzwerkfreigabe ein.

## Einrichtung mit Agent

Vor dem ersten Start kann ein Agent direkt die lokale Datei [deutsche Einrichtungsanleitung](docs/agent-setup-de.md) lesen. Für den laufenden Katalog gibt es auch [die Anleitung über den lokalen Standardport](http://127.0.0.1:39741/?agent=setup). Im Einrichtungsassistenten kopiert „Link kopieren“ die Adresse des aktuellen Ports. Dieser Link funktioniert nur auf demselben Rechner. Der Inhalt ist eine Anleitung ohne Zugriffsschlüssel. Die Anleitung erteilt keine Berechtigung und löst selbst keine Installation aus.

Für eine zusätzliche, leere Kopie prüft `Install.ps1 -Destination 'C:\Apps\Blockwart' -Port 39741 -Check` die Voraussetzungen. Der übergeordnete Ordner muss existieren und der Zielordner neu sein. Mit `-Start` anstelle von `-Check` kopiert das Skript die Startdateien, prüft die Kopie und startet im Hintergrund. Das Ziel erhält die gewählte Portnummer als Port.txt. Die Kopie enthält die Laufzeit und Anleitungen, der vollständige Quellcode liegt im Ausgangspaket. Auf dem Zielrechner zeigt `python -X utf8 agentcheck.py` den Einrichtungsstatus. Mit gesetztem BLOCKWART_TOKEN prüft es die tatsächlich verfügbaren Funktionen. Es liest keine Inventardaten.

## Erste Schritte

1. **Start.cmd** im entpackten Ordner ausführen. Die Anwendung läuft auf [127.0.0.1:39741](http://127.0.0.1:39741/). Beim ersten Start zeigt der Editor den einmaligen Schlüssel aus `runtime/setup.key`. Alternativ die Datei lokal öffnen. Jeder Neustart vor der Ersteinrichtung ersetzt den Einrichtungsschlüssel.
2. Schlüssel, Benutzernamen und ein eigenes Passwort mit mindestens acht Zeichen eingeben. Verwende möglichst ein längeres, einzigartiges Passwort. Der erste Zugang ist ein menschlicher Administrator. Der Schlüssel wird nach erfolgreicher Einrichtung entfernt. Die erste Sitzung gilt bis zu acht Stunden.
3. Optional einen Agenten einrichten, Token sicher übernehmen und über „Token testen“ den MCP-Werkzeugkatalog abrufen. Alternativ überspringen. Unter **Einstellungen → Einrichtung öffnen** kannst du den zweiten Schritt erneut aufrufen.
4. Unter **Datenimport** eine Vorschau öffnen. „Betrieb & IP-Vergabe“ zeigt die Schichten eines Dienstes, einen zweiten Standort und eine IP-Reservierung. „Dienste & Verbindungen“ zeigt Proxyregeln und Sensoren. „Zwei Standorte & Routing“ enthält VPN, Netzbereiche und Kameras. „Katalog & Wissen“ enthält Doku, Runbook, Projekt und Belege. Alle Beispiele sind synthetisch. Erst die Bestätigung legt Objekte an.
5. Über **Stop.cmd** den eigenen Neubau beenden. Nur eine Instanz mit diesem Port starten. Die Daten bleiben unter `runtime/` erhalten. Die ZIP-Datei enthält keine Laufzeitdaten.

Es findet keine Übernahme aus einer bestehenden Blockwart-Installation statt. Die Anwendung greift weder auf Bestandsdatenbanken noch auf andere Blockwart-Instanzen zu. Es gibt keinen Netzwerk-Scan. Die LAN-Freigabe ist optional. Direkte Internetfreigaben sind nicht vorgesehen.

## Ideen und Projekte

Unter **Projekte → Neuer Eintrag** reichen Titel und Kurzbeschreibung. Beim Wechsel von **Idee** zu **Geplant** oder **Aktiv** bleiben ID, Notizen und Verknüpfungen erhalten. Die Liste lässt sich nach Status und Schlagwort filtern. Auf der Projektseite stehen Ziele, Aufgaben, offene Fragen, nächste Schritte und erledigte Arbeit zusammen. Erkenntnisse haben eigene Quellen, Schlagwörter und Revisionen.

Unter **Weblink hinzufügen** kannst du GitHub, Gitea, Artikel, Issues und Dokumentation verlinken. **Vorhandener Eintrag** verknüpft bestehende Dienste und Infrastruktur. Der tatsächliche Ausführungsort stammt aus der dokumentierten Hosting-Beziehung. Beim Lösen einer Projektverknüpfung bleibt der Dienst auf seiner VM.

**Bericht anhängen** akzeptiert PDF, TXT, MD, CSV und JSON bis 1 MiB pro Datei. Für den Download an einer Erkenntnis braucht der Leser Zugriff auf Projekt und Erkenntnis. Administrative Exporte und Sicherungen enthalten die Berichte. [Beispiel und MCP-Aufrufe](docs/projects.md)

## Inventar, Wege und Wissen

**Karten anpassen** legt für dein Konto in diesem Browser fest, welche Karten im Inventar erscheinen. Unter **Filter** findest du Objekttypen, Laufzeitstatus, Ausführungstyp, Technologie, besondere Markierung und Ausführungsort. Die Karten und der Filter teilen sich die Typauswahl. Auch bei geschlossenem Filter lassen sich einzelne Kriterien entfernen. **Alle Typen** hebt nur die Typauswahl auf. **Alle zurücksetzen** leert auch die Suche.

Direkt unter dem Logo kannst du die Seitenleiste verkleinern oder ausblenden. Der Schalter am linken Rand stellt die vorherige Breite wieder her. Unter **Verwaltung** findest du unter anderem Datenimport und Feldschema. Tippe direkt ins Suchfeld rechts oben oder springe mit Strg+K hinein. Im Inventar filtert sie direkt. Mit Eingabe oder links über **Katalog durchsuchen** öffnest du die vollständige Trefferliste.

Die Übersicht und der Editor verwenden dieselben Feldnamen und Werte der jeweiligen Revision. Leere optionale Felder sind als **Nicht eingetragen** erkennbar.

Unter **Datenimport → Optionaler Beispieldatensatz** findest du auch **Hosts und Ausführung** und **Schnittstellen und Internetzugänge**. Der zweite [Beispielkatalog](examples/interfaces.json) zeigt unter **Site B** zwei LANs und zwei Internetanschlüsse. Folge **LAN B → net1 → Dual NIC guest**. Dort siehst du, wie die virtuelle Netzwerkkarte über Bridge B an Port 2 des NAS hängt. Eine VPN-Verbindung allein belegt keine Weiterleitung. Prüfe unter **Verbindungen** am VPN-Gegenüber die dokumentierte Route zur Zieladresse.

Am Standort legst du mit **Netzwerk hinzufügen** ein Netz an. Wähle Gateway und Internetzugang unabhängig voneinander. Am Host, Gerät oder Gastsystem wählst du **Schnittstelle hinzufügen**. Vergib Adressen mit Präfix, etwa `192.0.2.7/24`. Leere Felder stehen für unbekannte Werte. Markiere einen ungenutzten Port ausdrücklich. Beim Umbenennen bleiben Verbindungen und Freigaben erhalten. [Details und Berechtigungen](docs/catalog.md#interfaces-and-uplinks)

VLANs pflegst du direkt an der Schnittstelle. Im Beispiel sendet der NAS-Port 1 ungetaggt. Am Switch steht für SW1 die ungetaggte VLAN-ID 10 mit Eingangs-PVID 10. SW2 führt die getaggten VLANs `20,30-32`. Ein vorhandenes Feld `x_vlans` am Switch bleibt unabhängig von den einzelnen Ports.

Für einen Server einen **Host** mit Hardwareangaben anlegen. Bei Systemen den Ausführungstyp Plattform, VM, Systemcontainer oder Anwendungscontainer wählen. Technologie, Produkt, Rolle und Laufzeitstatus sind getrennt. Im [Beispiel](examples/compute.json) führt der Weg vom Webdienst über OCI-Container, VM und Plattform zum physischen Host. Mit den Inventarfiltern lassen sich auch verschachtelte Systeme einbeziehen. Für den eigentlichen Dienst gibt es Kurzbeschreibung, Aliase, installierte Version, Repository und beliebig viele Endpunkte mit Bereich und URL. Der Port kommt aus der Adresse. Eine Host-Zuordnung ordnet Einträge und steuert Teilbaumfreigaben. Die Beziehung „Läuft auf“ dokumentiert den tatsächlichen Betrieb. Auch mehrere Beziehungen sind möglich.

Unter **Bearbeiten → Verantwortlich** kannst du als Administrator eine aktive Person oder einen Agenten auswählen. Wer das Objekt bearbeiten darf, kann sich selbst eintragen oder die direkte Zuordnung aufheben. Das ändert keine Berechtigungen. Mit **Automatisch erben** gilt die nächste sichtbare Zuweisung aus der Kataloghierarchie oder über eine Betriebsbeziehung. Ein Dienst kann so die Zuständigkeit seines LXC übernehmen. Bei gleich nahen, verschiedenen Zuständigkeiten hilft eine direkte Zuweisung. Der Name erscheint in Übersicht und Suche. Agenten können gezielt mit [`responsible`](docs/agents.md#inventory-contacts) suchen.

- **Topologie** zeigt den sichtbaren Graphen und eine Standortansicht. Einen Startpunkt und optional ein Ziel wählen. Die Pfeile geben die dokumentierte Richtung an. Der kürzeste sichtbare Verbindungsweg beweist keine tatsächliche Erreichbarkeit. IPv4- und IPv6-Routen werden je Ausgangspunkt nach dem längsten passenden Präfix ausgewählt.
- **Endpunkte → Öffentlich / Intern** filtert nach Erreichbarkeit. Die Auswahl gilt auch für SSH und weitere Protokolle. Der Zugangstyp kann beispielsweise Web oder API sein. In den Dienstdetails sind alle Endpunkte des freigegebenen Dienstes sichtbar. Eine Weiterleitung verbindet einen öffentlichen Pfad mit dem internen Ziel und einer eigenen Proxy-Referenz. Ohne Freigabe auf den Proxy fehlen die Beziehung und der Pfad.
- **Verbindungen** erfasst unter anderem Router, Netzmitgliedschaft, Tunnel, Schnittstellen, Durchreichung, Integrationen, Quellen und Prüfdatum. Bei einer DHCP-Reservierung „IP-Vergabe“ setzen und „IP reserviert durch“ zum Router hinzufügen. Installationstag und Zeitpunkt der Erfassung bleiben getrennt.
- **Dokumentation**, **Runbooks** und **Projekte** unterstützen strukturierte Einträge, Kommentare und Versionsstände. Zur Projektarbeit gehören Forschung, Fragen, Anforderungen, Aufgaben, Entscheidungen, Experimente, Belege, Repository-, Issue- und Commit-Verweise sowie Chronikeinträge. Für Nachweise und Zitate werden die Revisionsstände gespeichert. Die Chronik lässt sich nach dem Anlegen nicht überschreiben.
- **Aktivität** und **Verlauf** zeigen Konto, Zugriffsmethode, Uhrzeit und geänderte Felder. Bei API-Zugriffen wird das Token über Namen und ID zugeordnet. Ein importierter Versionsstand belegt nur den Importzeitpunkt. Für die tatsächliche Installation gibt es ein separates Datum.
- **Feldschema** erweitert die Formulare und die Validierung, etwa mit der VLAN-Vorlage für Switches. Neue Schlüssel beginnen mit `x_`. Das Feld gilt für Typ und optional Rolle. Ein separater Schematoken darf neue optionale Felder hinzufügen. Pflichtfelder und Änderungen an bestehenden Definitionen erfordern Administration.

## Konten und Agenten

Unter **Benutzer & Agenten → Zugang anlegen** Person oder Agent wählen. „Ausgewählte Objekte“ beschränkt die Sicht auf eigene Objekte und explizite Freigaben. Rechte für ein Objekt oder seinen Teilbaum sind Lesen, Kommentieren, Bearbeiten und Objekt verwalten. Die globale Rolle Leser oder Bearbeiter gilt dagegen im ganzen Katalog. Freigaben addieren sich. Es gibt keine negativen Ausnahmen zu einer globalen Rolle.

Soll ein Agent alle Objekte bearbeiten, wähle **Bearbeiter** und beim Token **Bearbeiten im Rahmen der Kontorechte**. Zusätzliche Freigaben brauchst du dafür nicht. Mit **Nur lesen** darf derselbe Agent über diesen Token nur lesen. Für einzelne schreibbare Objekte bei sonstigem Lesezugriff wähle **Leser**, gib die betreffenden Objekte zum Bearbeiten frei und erlaube dem Token die Bearbeitung.

Unter **Tresor und eigene Felder** kannst du einen separaten Token zum Anlegen optionaler Felder erlauben. Wähle dafür die Tokenberechtigung **Lesen und optionale Felder anlegen**. Dieser Token darf beispielsweise ein neues VLAN-Feld definieren. Für die Werte brauchst du einen Token mit Schreibrecht. Der Tresorschalter am Token erlaubt Zugriff auf zugewiesene Zugangsdaten im entsperrten Tresor, auch bei einem Lesetoken. Tokens mit dieser Berechtigung können Passwörter im Klartext abrufen.

Beispiel mit einem Host, einer untergeordneten VM und einem Dienst in der VM. **Bearbeiten** am Host erlaubt Änderungen am Host und das Anlegen neuer Untereinträge. Erst **Untergeordnete Einträge einschließen** erweitert diese Freigabe auf bestehende und künftige Kinder und Enkel im Katalog. „Läuft auf“ allein vererbt keine Rechte. Für Ausnahmen nur die gewünschten Zweige freigeben. Direkte Leserechte am Dienst schränken geerbte Schreibrechte nicht ein. Selbst angelegte Einträge bleiben nach Entfernen einer Freigabe im Besitz des Agenten. Ein Lesetoken begrenzt den Zugriff auf Lesen. [Beispiele](docs/security.md#who-can-edit-a-child)

Für einen Agenten genügt normalerweise ein eigener Blockwart-Token. Ein vorhandener Schlüssel bleibt bei Änderungen seiner Freigaben gültig. Unter **Rechte ändern** lassen sich auch der Zugriffsmodus und der Tresorzugriff am selben Token anpassen. Rechte werden bei jedem Aufruf geprüft. Ein Client mit zwischengespeicherter Werkzeugliste muss sie gegebenenfalls neu abrufen. Optional ist „Gültig bis zum Widerruf“ für Agenten verfügbar. Abgelaufene oder offengelegte Schlüssel ersetzen. Beim Sperren eines Kontos und beim Zurücksetzen des Passworts werden bestehende Tokens widerrufen. Vollzugriffstokens verfallen auch beim Verlust der Adminrolle.

Für einen administrativen Agenten **Administrator** und **Vollzugriff (Admin)** wählen und ausdrücklich bestätigen. Für die lokale Tresorverwaltung und Datenquellen zusätzlich den Tresor am Token aktivieren. Für den externen OpenBao-Zugriff das zugehörige Kontorecht setzen. Ein solcher Agent kann Konten, Rechte und Tokens verwalten und sich neue Berechtigungen verschaffen. Nur einem entsprechend vertrauenswürdigen Client geben.

## Zugangsdaten

### Ein Verweis auf eine andere Ablage

Beim Objekt unter **Zugänge & Referenzen** die Art und die Kennung eintragen, etwa einen Eintrag in Vaultwarden, im Credential Safe oder in OpenBao. Nur Kennungen und Pfade verwenden. Diese Verweise liegen als Metadaten in der lokalen Datenbank und in Sicherungen. Am Objekt sieht das zugewiesene Konto seinen eigenen Verweis. Die Objektverwaltung sieht bei fremden Verweisen nur die Kontonamen. Ein fehlender eigener Eintrag bedeutet, dass kein eigener Zugang dokumentiert ist.

### Lokaler Tresor für Agenten

1. **Lokaler Tresor** als Administrator mit einem unabhängigen Entsperrsatz ab 16 Zeichen einrichten. Diesen separat sichern. Es gibt keine Wiederherstellung des Entsperrsatzes. Nach Serverneustart oder manueller Sperre ist der Tresor gesperrt. Abmelden allein sperrt ihn nicht.
2. Beim Agenten Leserecht am Zielobjekt, den persönlichen Tresorbereich und den Tresorzugriff am Token freigeben. Ein Lesetoken kann keine Werte schreiben. Für eigene Schreibvorgänge braucht der Agent einen schreibenden Token und Schreibrecht im jeweiligen Bereich. Dafür genügt am Katalogobjekt Leserecht.
3. Vom Objekt über **Lokaler Tresor → Zugang hinterlegen** einen Eintrag speichern. Persönlich und das gewünschte Konto wählen. Die UI gruppiert nach Objekt und Empfänger. Über das Plus neben dem Namen weitere Einträge anlegen, beispielsweise einen Token pro Repository. Die Bezeichnung ist sichtbare Metadaten. Nur der geschützte Wert gehört ins Geheimnisfeld.
4. Für einen geteilten Wert einen **gemeinsamen Bereich** mit namentlichen Lese- und Schreibrechten anlegen. Das Geheimnis einmal in diesem Bereich speichern. Mitgliedschaft gilt für alle dortigen Einträge, zusätzlich bleibt Leserecht am jeweiligen Zielobjekt erforderlich. Ein Administrator muss selbst Mitglied sein, um dort zu lesen. Wer Bereiche administriert, kann deren Mitgliedschaft ändern.
5. Mit **Ersetzen** den gespeicherten Wert austauschen. Die Ausgabe eines neuen Tokens bei GitHub, Proxmox oder anderen Systemen bleibt Sache des jeweiligen Anbieters. Ein Entzug in Blockwart verhindert künftige Abrufe. Bereits gelesene Werte müssen bei Bedarf beim Anbieter widerrufen werden.

Persönlich für einen Agenten angelegte Werte kann die erstellende Administration weiterhin lesen und verwalten. Ein fremdes persönliches Wallet lässt sich über die normale Objektübersicht nicht öffnen. Datenbank, Sicherungen und das Administratorkonto sind Vertrauensgrenzen. Geschützte Werte werden mit XChaCha20-Poly1305 verschlüsselt, der Schlüssel wird mit Argon2id aus dem Entsperrsatz abgeleitet. Bezeichnungen, Zuordnungen, Ereignisse und übrige Katalogdaten sind nicht verschlüsselt. Bei einem autorisierten Abruf landet der Wert als Klartext beim Client und kann dort in Modellkontext, Verlauf oder Logs gelangen. Für sensible Vorgänge einen vertrauenswürdigen lokalen Client verwenden. Keine Zugangsdaten in Freitext, URLs, Importdateien oder Kommentare schreiben.

OpenBao bleibt optional. Der Server liest `BAO_ADDR` und `BAO_TOKEN` aus seiner eigenen Prozessumgebung. Die Anbindung verwendet KV v2 unter `secret` und den Schlüssel `blockwart/<Objekt-ID>`. Werte im externen Tresor werden nicht mitgesichert. Die integrierte Alternative wurde lokal gebaut und getestet, ein unabhängiges Sicherheitsaudit steht aus.

## Runbooks

Unter **Runbooks** findest du auch vorhandene Dokumente. Ein neues Runbook ist wie ein Skill aufgebaut. Weise ihm über **Zugeordnete Objekte** Geräte, Dienste oder andere Runbooks zu. Nach dem Speichern kannst du über **Datei anhängen** beispielsweise Vorlagen und Skripte hinzufügen. Ein Anhang ist bis 1 MiB groß und wird in Blockwart weder bearbeitet noch ausgeführt. Beim Herunterladen die in der SKILL.md genannten Dateien im Unterordner `assets/` ablegen.

## Proxmox als Datenquelle

1. Host bei einem einzelnen Knoten oder Standort bei mehreren Knoten anlegen. Bestehende Teilbaumfreigaben des Ziels prüfen.
2. Im eigenen persönlichen Tresorbereich am Zielobjekt einen dedizierten Proxmox-Lesetoken im Format `benutzer@realm!tokenname=wert` speichern. Nur eigenes, persönlich angelegtes Zugangsmaterial ist für diese Bindung auswählbar.
3. Unter **Datenquellen → Quelle hinzufügen** den Namen, die HTTPS-Basisadresse (z. B. `https://pve.example:8006`), Ziel und Tresoreintrag wählen. Bei privater Zertifizierungsstelle deren öffentliches CA-Zertifikat als PEM eintragen. Private Schlüssel gehören dort nicht hinein.
4. Unter **Importierte Daten** die gewünschten Angaben auswählen. **Import prüfen**, die Knoten und Gäste vergleichen und übernehmen. Blockwart ruft die API-Version und die Cluster-Ressourcen ab. Die Versionsangabe gilt für den abgefragten API-Server. Stand und Ressourcen der einzelnen Gäste stammen aus der Ressourcenliste. Vorlagen und Speicherobjekte werden übersprungen.
5. Optional einen Abgleich ab 300 Sekunden planen, vorbelegt sind 900 Sekunden. Der erste geplante Abruf erfolgt zeitnah. Für weitere Abfragen muss der Tresor entsperrt sein. Der Zeitplan gehört zur registrierten Quelle und bleibt unabhängig von der auslösenden Sitzung bestehen. Mit „Deaktivieren“ oder „Quelle trennen“ beenden.

Nach einem Neustart bleibt der Tresor gesperrt. Unter **Datenquellen** siehst du je Quelle das Intervall, eine mögliche Sperre, den nächsten oder überfälligen Termin und den letzten erfolgreichen Abgleich. Ein gesperrter Tresor verursacht keinen Proxmox-Fehler. Ein Administrator kann ihn unter **Lokaler Tresor** entsperren. Der nächste automatische Lauf holt einen fälligen Abgleich einmal nach. Erst der erfolgreiche Abruf aktualisiert die Daten. [Details für API und MCP](docs/integrations.md#scheduled-sync-after-a-restart)

Alle aktiven Administratoren können über **Datenquelle bearbeiten** die vorhandene Verbindung verwalten. Agenten brauchen ein Vollzugriffstoken mit Tresorfreigabe. Der persönliche Eintrag des Erstellers bleibt privat. Bei einem Wechsel von Adresse, CA oder Ziel sowie nach Deaktivierung des bisherigen Zugangs einen eigenen Zugang neu zuordnen. Dann Änderungen prüfen und die Synchronisierung bei Bedarf wieder aktivieren. Für mehrere Knoten einen Standort und pro Zeile `Knotenname=Host-ID` eintragen. Ohne Zuordnung bleibt der physische Ausführungsort offen.

Vor der Aktualisierung eines bestehenden Katalogs eine Sicherung anlegen. Die Vorschau zeigt Zuordnungen alter Quellsysteme zu Plattform, VM und Systemcontainer sowie Widersprüche. Freie Systeme bleiben bis zur manuellen Klassifikation unbekannt. Eigene Felder, Notizen und Kataloggruppen bleiben erhalten. Die Hardwarekapazität, die von der Plattform gemeldeten Werte und die Zuteilung an Gäste haben unterschiedliche Bedeutungen. Aus einer veralteten Beobachtung ergibt sich kein Ausfall.

Unter **Datenquellen → Datenquelle bearbeiten → Importierte Daten** kannst du die externe ID ausblenden, eine eigene Bezeichnung setzen und CPU, Arbeitsspeicher sowie Speicherplatz einzeln wählen. Name, Produkt und Technologie lassen sich am Objekt bearbeiten. Den vom Anbieter gemeldeten Namen kannst du zusätzlich einblenden. Die API-Version steht nur bei der Quelle. Der Betriebszustand mit Zeitpunkt und Aktualität bleibt eine Beobachtung.

- **Konfigurierter Betriebssystemtyp** ist im Formular für neue Quellen vorausgewählt. Bei bestehenden Quellen bleibt die bisherige Auswahl erhalten. Für einen LXC kann Proxmox etwa `debian` melden. Die installierte **Betriebssystemversion** trägst du bei Bedarf unter **Bearbeiten → Systeminformationen** separat ein, etwa `13`. Das Betriebssystem bleibt synchronisiert.
- **Schnittstellen und konfigurierte IP-Adressen** zeigt unter anderem MAC, Bridge, VLAN, Gateway und statische Adressen oder DHCP. Bei VMs stammt die IP-Konfiguration aus Cloud-Init.
- **Privilegien, Nesting und Startoptionen** zeigt beispielsweise, ob ein LXC unprivilegiert ist und Nesting aktiviert hat. **PCI- und Geräteweitergabe** zeigt PCI-Zuordnungen und Gerätepfade. Aus einer PCI-Adresse allein lässt sich kein GPU-Modell ableiten.
- **Adressen laufender Gäste abfragen** liefert separat die zuletzt gemeldeten IP-Adressen. LXC benötigt `VM.Audit`, eine VM zusätzlich einen laufenden QEMU-Gast-Agent und die passende Leseberechtigung. Verweigerte Abfragen sind als nicht verfügbar gekennzeichnet.

Die übrigen Zusatzabfragen sind anfangs ausgeschaltet. Ab 0.3.2 befüllt die Quelle die normalen Inventarfelder. Konfigurierte Schnittstellen werden eigene Objekte unter dem Gast. Die erste konfigurierte Adresse und gemeldete Adressen sind am Gast sichtbar. Teilbaumfreigaben prüfen. Beim Update von 0.3.1 übernimmt Blockwart die vorhandenen Beobachtungen aktiver Admin-Bindungen lokal. Abweichende manuelle Werte vor dem nächsten Übernehmen in der Vorschau prüfen.

Ab 0.3.3 speichert Blockwart CPU-Anzahl, RAM und Speicherplatz als Zahlen mit eigener Einheit. Beim Update werden die bisher gesperrten Mengen aus 0.3.2 lokal umgestellt. Eigene Freitexte und frühere Revisionen bleiben erhalten. Bei einem Gastsystem findest du Rolle und Suchnamen unter **Objektinformationen**, Adressen unter **Schnittstellen** und direkt ausgeführte Dienste samt Version unter **Dienste**. Mit **Dienst verknüpfen** ordnest du einen vorhandenen Dienst zu.

**Ein Feld selbst pflegen** kannst du mit Bearbeitungsrecht per Doppelklick auf den synchronisierten Wert oder über **Bearbeiten → Feldabgleich → Überschreiben**. Nach dem Speichern überspringt der Abgleich genau dieses Feld. Die Ausnahme steht in den Quellinformationen und der Verlauf zeigt Konto, Zeitpunkt und Änderung. **Sync fortsetzen** und Speichern übernimmt den nächsten verfügbaren Quellwert. Bei einem fehlgeschlagenen Abruf bleibt der bisherige Wert stehen.

Bei Gästen zeigt das Inventar den Betriebszustand. Unter **Quellinformationen → Feldänderungen anzeigen** siehst du die zuletzt geänderten und die weiterhin gesperrten Felder. Abwählen einer Feldgruppe gibt die Werte zur Bearbeitung frei. **Deaktivieren** beendet den Zeitplan und gibt alle Felder frei. **Quelle trennen** entfernt zusätzlich die Verbindung. In beiden Fällen bleiben Inventar, letzte Werte und Verlauf erhalten. Zum Fortsetzen **Abgleich prüfen → Übernehmen und aktivieren** wählen und den Zeitplan erneut setzen. Nur den Tresor zu sperren pausiert den Abruf, die Felder bleiben gesperrt. [Optionen, Rechte und Grenzen](docs/integrations.md#choose-source-observations)

Identität ist die Kombination aus Quelle und Knotennamen bzw. Gasttyp und VM-ID. Eine Verschiebung ändert die Betriebsbeziehung. Eigene Notizen und Namen bleiben erhalten. Beim nächsten erfolgreichen Abgleich eines gemeldeten Objekts entfallen die doppelten Importfelder mit dem Präfix `pve_`. Vorhandene Produktbezeichnungen an Plattformen kannst du selbst umbenennen. Frühere Revisionen und der Verlauf bleiben erhalten. Neue oder nach einer Lücke zurückgekehrte Gäste brauchen eine manuelle Übernahme. Bei fehlenden Objekten bleiben die letzten Werte sichtbar. Ein fehlender Gast kann auch auf geänderte API-Rechte zurückgehen. Eine ohne beobachtete Lücke wiederverwendete VM-ID erkennt der Connector nicht sicher. Bei einer getrennten und neu registrierten Quelle entsteht ein neuer Identitätsbereich. Es gibt keinen automatischen Abgleich mit bereits manuell angelegten VMs. Keine Schreibzugriffe auf den Hypervisor.

### Health und Releases

Am Dienst lässt sich eine HTTP- oder Gatus-URL eintragen. Für ein GitHub-Repository im Format `https://github.com/owner/repo` wird die Release-API abgeleitet. Eine eigene Release-URL geht vor. Die gespeicherten Ziele bleiben zunächst inaktiv. Eine Administration kann das exakte Ziel einmalig bestätigen oder einen Zeitplan einrichten. HTTP ab 60 Sekunden, Releases ab 900 Sekunden. Zeitangaben sind Sollintervalle. Prüfungen laufen nacheinander. URL- oder Quellenwechsel setzt die jeweilige Freigabe zurück. `BW_ALLOWED_HOSTS` erlaubt optional einzelne Hosts für manuelle Prüfungen ohne separate URL-Bestätigung. Standardmäßig leer lassen.

Der Vergleich meldet übereinstimmende oder abweichende Versionszeichenfolgen und ignoriert ein führendes kleines v. Keine automatische Installation, keine Sortierung beliebiger Versionsformate. Die installierte Version pflegt ein Benutzer oder Agent. Die letzte Beobachtung ersetzt keine Verfügbarkeitshistorie.

## Dateien, Sicherung und Wiederanlauf

Über **Datenimport** JSON nach [Beispiel](examples/beispiel.json), UTF-8-CSV oder Markdown laden. CSV braucht die Kopfzeile `id,kind,name`. Optional sind `parent,status,text,tags` und `field.<name>` möglich. Komma oder Semikolon als Trennzeichen, Tags durch | trennen. Markdown legt einen Dokumententwurf an. Der Server prüft die Vorschau und verwirft veraltete Pläne. Aktualisierungen ersetzen den kompletten Datensatz der jeweiligen ID. Bei vielen Änderungen während der Vorschau erneut prüfen. Ein JSON-Export enthält Katalogobjekte, Felddefinitionen, Beziehungen, Berichte und frühere Fassungen. Er überträgt keine Konten, Tresorwerte, Zugangsreferenzen, Kommentare oder aktiven Zeitpläne.

**Einstellungen → Sicherung erstellen** schreibt eine lokale JSON-Datei nach `runtime/`. Diese Sicherung enthält unter anderem Passwort-Hashes, Verweispfade, Historie, Quellkonfiguration und verschlüsselte lokale Werte. Geschützt und getrennt vom Entsperrsatz aufbewahren. Anwendungstokens, Sitzungen und aktive Zeitpläne müssen nach der Wiederherstellung neu eingerichtet werden.

Wiederherstellung in einem frischen, separaten Ordner in Ubuntu aus dem Anwendungsverzeichnis ausführen. Den Dateinamen durch die konkrete Sicherungsdatei ersetzen. Ein befülltes Ziel wird abgewiesen.

```bash
umask 077
BW_DIR=restore-test ./bin/blockwart-mcp runtime/backup-XYZ.json
BW_DIR=restore-test BW_PORT=39743 ./bin/blockwart-mcp
```

Danach nur die separate Kopie unter `http://127.0.0.1:39743/` prüfen. Der Wiederanlauf ersetzt die laufende Instanz nicht.

## Technik und Prüfstand

Rust, Axum und eingebettete SurrealDB mit SurrealKV. Svelte liefert den lokalen Client, ohne externe CDN-Anfragen. Der Katalog wird aktuell je Änderung als zusammenhängender Stand gespeichert. Das vereinfacht atomare Änderungen und begrenzt die Skalierung. Ein einzelner schreibender Prozess, speicherbasierte Suche, keine Hochverfügbarkeit und keine manipulationssichere externe Auditablage. Der UI-Graph begrenzt einen Ausschnitt auf 90 Knoten und 180 Kanten. Für größere Datenmengen vom gewünschten Objekt aus navigieren.

[Agenten und Schnittstellen](docs/agents-de.md) · [Prüfprotokoll und Grenzen](docs/verification-de.md) · [Werkzeugdefinitionen](agents/tools.json)
