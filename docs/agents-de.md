# Blockwart aus einem Agenten nutzen

Die UI, die JSON-API und MCP prüfen dieselben Katalogrechte im Rust-Prozess. Die UI steuert Ansichten, Dialoge und lokale Darstellungsoptionen. Ein Agent kann die zugrunde liegenden Daten lesen und die fachlichen Aktionen direkt ausführen.

## Einrichten

1. Im Webclient ein Agentenkonto erstellen. Den einmal ausgegebenen Token im geschützten Speicher des MCP-Clients ablegen. Einen eigenen Zugang pro Agent verwenden.
2. Im Assistenten oder unter **Benutzer & Agenten → MCP einrichten** das Profil wählen. Blockwart bietet lokal Streamable HTTP unter `http://127.0.0.1:39741/mcp` an. Bei anderer Portwahl gilt der angezeigte Port. Für OpenClaw den Auftrag oder die Konfiguration ohne Tokenwert kopieren. Der [Skill](../skills/blockwart/SKILL.md) funktioniert im privaten Agenten-Workspace. Die [Anleitung](agent-setup-de.md) enthält den Abgleich mehrerer Agenten und die optionale tägliche Schnellreferenz.
3. Ein lokaler Client mit stdio startet `python` mit `-X`, `utf8` und dem absoluten Pfad zu `mcp.py`. Der Adapter benötigt `BLOCKWART_TOKEN` aus geschütztem Speicher. Er verwendet denselben HTTP-Endpunkt und liefert die Nutzlast einmal als kompakten JSON-Text. `BW_TOOLS=find,inspect,trace,history,save_object` begrenzt das Angebot im Adapter. Die Rechte prüft der Server für jede Anfrage.
4. Lokale Programme können auch `POST http://127.0.0.1:39741/api/<operation>` mit JSON und Bearer-Token verwenden. Keine Zugangsdaten in Quelltext oder Argumente schreiben.

### Mit OpenClaw starten

Im Einzelprofil den generierten Eintrag in `mcp.servers` ergänzen. Unter „Selbst einrichten“ gibt es eine kopierbare Konfiguration mit Umgebungsvariable. Auf einem Gateway mit mehreren Agenten gelten zusätzlich die Werkzeugregeln. Der schreibgeschützte Helfer `openclaw_setup.py` schlägt für andere registrierte Agenten passende Sperren vor. Der Helfer erfasst nach seinem Namensschema eingerichtete Server. Abweichend benannte Einträge immer separat prüfen. Bei neuen Agenten oder Namensänderungen die Regeln erneut prüfen. Ein Gateway mit gemeinsamem Systemzugriff ist keine Isolation zwischen nicht vertrauenswürdigen Personen. Bei verschiedenen Vertrauensbereichen sind getrennte Prozesse, Betriebssystemkonten und Secret-Speicher nötig.

Die [OpenClaw-Anleitung zu MCP](https://docs.openclaw.ai/tools/mcp), die [Werkzeugregeln je Agent](https://docs.openclaw.ai/tools/multi-agent-sandbox-tools) und die [Befehle zur Konfiguration](https://docs.openclaw.ai/cli/config) beschreiben die verwendeten Einstellungen. Bei gestopptem Gateway erlaubt `openclaw mcp probe <server> --json` eine gezielte Prüfung. Ein laufendes Gateway in einer neuen Sitzung testen. Ohne Auftrag keine Dienste stoppen. [OpenClaw CLI](https://docs.openclaw.ai/cli/mcp/registry)

### Zuständigkeit abfragen

Ein normaler Suchtreffer enthält die bekannte Zuständigkeit. Für eine gezielte Abfrage reicht `blockwart.find` mit `{"q":"Beispieldienst","select":["id","name","responsible"]}`. Mit `{"responsible":"me"}` erhältst du deine sichtbaren Objekte. Auch ein exakter Kontoname oder eine Konto-ID ist möglich. Bei bekannter Objekt-ID liefert `blockwart.inspect` mit `sections: ["responsible"]` die direkte oder geerbte Person bzw. den Agenten. Bei `ambiguous` gibt es widersprüchliche Zuordnungen. Eine Zuständigkeit vergibt keine Rechte.

Als Administrator kannst du über `blockwart.save_object` mit `patch.responsible_id` eine aktive Konto-ID zuweisen. Ein leerer String aktiviert wieder die Vererbung. Es gelten dieselben Rechte und Revisionsprüfungen wie im Webclient. Beim Betriebssystem wird die Version separat in `fields.os_version` gepflegt. Für ausdrücklich gewünschte Ausnahmen vom Abgleich gibt es [Feldregeln mit Beispielen](agents.md#field-ownership).

### Schnellreferenz pflegen

Nur nach Zustimmung. Der [Skill](../skills/blockwart/SKILL.md) wird im jeweiligen [Workspace](https://docs.openclaw.ai/tools/skills) abgelegt. Die [MEMORY.md](https://docs.openclaw.ai/concepts/memory) bleibt kurz. `blockwart_memory.py` benötigt die CLI im richtigen Profil und die geschützte Variable der MCP-Verbindung. Gleiche Argumente wie bei der Konfigurationsvorschau verwenden. Zum Beispiel im Paketordner mit fiktiver öffentlicher Token-ID und frei gewähltem Agentennamen

```text
python -X utf8 blockwart_memory.py --agent nova --url http://127.0.0.1:39741/mcp --token-id 0123456789abcdef01234567 --pin nas --pin photos
```

Ohne `--apply` bleibt die Datei unverändert. `--pin` ersetzt bei Bestätigung die gesamte Auswahl. Für einen [täglichen Befehlsjob](https://docs.openclaw.ai/cli/cron) den Befehl mit absoluten Pfaden, `--apply` und **ohne** `--pin` verwenden. Dafür das von OpenClaw unterstützte Argument `--command-argv` mit einer JSON-Argumentliste und `--no-deliver` wählen. Vorher Laufzeitumgebung und bestehende Jobs prüfen. Der Benutzer kann auch einen lokalen geplanten Task wählen. Die Prozessumgebung muss den Zugang geschützt bereitstellen. Die UI legt keinen Job auf einem Fremdsystem an.

Der Abgleich liest maximal acht IDs aus dem markierten Abschnitt und ruft sie in einer Anfrage über `inspect` ab. Er übernimmt nur Objekt-ID, einfachen Kurznamen und Typ. Freitext, Adressen aus den Objektfeldern, Inhalte und Zugangsdaten werden nicht übernommen. Als IDs und Namen nur unkritische Bezeichnungen wählen. Geänderte Namen werden aktualisiert, nicht mehr sichtbare Einträge entfernt. Bei 401 oder 403 des Zielservers wird der Abschnitt entfernt. Bei anderen Abruffehlern wird ein erreichbarer bestehender Abschnitt als veraltet markiert. Ist der Job selbst ausgefallen, bleibt das Prüfdatenfeld stehen. Nach spätestens einem Tag ohne erfolgreichen Lauf live nachsehen. Bestehende Sitzungen können bisherige Inhalte im Kontext behalten. Kein Zugang wird über eine Memory-Zeile erteilt.

## Schnell eine Frage beantworten

Beispiel mit dem Testdatensatz „Katalog & Wissen“. In den Kästen stehen jeweils die JSON-Argumente.

**1. Eine Frage nach dem Fotodienst mit `blockwart.find` beginnen.**

```json
{"q":"Fotodienst","limit":3}
```

Der Server liefert bei Namenssuchen standardmäßig Kurzprofile. Darin stehen unter anderem sichtbare Nachbarn, Endpunkte, Standort, Version, Prüfungen, letzte Änderungen, Dokumentation, Projekt- und Runbook-Verweise und der Hinweis auf eigene Zugänge. Leere Bereiche fallen weg. `placement` enthält Beziehung, Name und ID, vom nächsten System zum Host. `version_change` enthält Zeitpunkt, Konto, Zugangsbezeichnung und das Wertepaar. `access` sagt nur aus, ob ein eigener Eintrag dokumentiert ist. Die Felder `more_work` und `more_links` weisen auf weitere sichtbare Treffer hin.

Mit `names_only=true` erhältst du eine kurze Trefferliste. Bei Mehrdeutigkeit die Treffer anhand von IDs und sichtbarem Kontext unterscheiden. Mit `offset` und `limit` weiterblättern. `compact=false` ermöglicht die längere Suchantwort. `unit=web` und `scope=intranet` liefern interne Webdienste, `scope=public` die veröffentlichten Endpunkte. Für den kompletten Stand eines Dienstes seine ID inspizieren.

**2. Mit `blockwart.inspect` nur die benötigten Details anfordern.**

```json
{"id":"photos","sections":["operations","placement","publications"]}
```

`sections` wählt Felder der Detailantwort. Weitere Beispiele sind `data`, `related`, `links`, `context`, `infrastructure`, `sync`, `access` und `base`. Für die vollständige Fassung reicht die ID. Zusätzlich `rev` wählt einen früheren Stand. `view=brief` fasst ein Objekt zusammen, `ids` holt bis zu zwölf sichtbare Kurzprofile in einem Aufruf.

```json
{"ids":["photos","doc","run","project"]}
```

Für Wiederholungen das unveränderte Argumentobjekt um `if_none_match` mit dem empfangenen `etag` ergänzen. Gleich gebliebene Antworten liefern nur `unchanged` und `etag`. Das Kennzeichen gilt für die sichtbare Projektion. Für einen Schreibkonflikt zählt immer die Objekt- oder Beziehungsrevision.

**3. Änderungen mit `blockwart.history` nachschlagen.**

```json
{"id":"photos","field":"version","limit":3}
```

Weitere Filter sind `actor` (Kontoname oder ID), `q`, `action`, `since` (RFC 3339, exklusive Untergrenze), `offset` und `audit` (Administration). MCP liefert standardmäßig zehn kompakte Ereignisse. `compact=false` liefert Vollstände samt Zugangskennung. Lange Textänderungen sind mit `truncated` gekennzeichnet. Angaben zu Installation und Aktualisierung sind nur so zuverlässig wie die dokumentierten Belege.

**4. Nach einer tatsächlich ausgeführten Änderung z. B. `blockwart.save_object` verwenden.**

```json
{"id":"photos","rev":1,"key":"job-2027-01-01-0001","fields":{"version":"0.4.3"}}
```

Aktuelle ID und Revision aus der Abfrage verwenden. Den Schlüssel pro Auftrag eindeutig wählen und nur bei einer identischen Wiederholung erneut nutzen. Bei Konflikt neu lesen und vergleichen. Ein einzelner Feldsatz lässt alle übrigen Angaben bestehen. Ein vollständiges Objekt unter `data` ersetzt dessen Daten. Neue Objekte mit Revision 0 anlegen. `preview=true` prüft die Änderung vorab.

## Was aus der UI per Agent möglich ist

| Aufgabe | MCP-Werkzeuge und Zuschnitt |
|---|---|
| Suche, Inventar, öffentlich oder intern, Monitoring | `find`, `inspect` mit Projektionen und sichtbaren Ergebnissen |
| Topologie und Berichte | `inspect` mit `view=graph` oder `view=report`. `trace` mit `id`, optional `to` für einen Weg, `ip` für Routen oder `depth` für Nachbarn |
| Dokumente, Runbooks, Hosts, Dienste und Projekte | `save_object` für alle Objekte, bei Projektarbeit mit Projekt-ID als `data.parent`. `inspect` mit `schema=true` listet Typen |
| Beziehungen und Verlauf | `link` mit `bases` je Quelle aus `inspect.base`, `add` und `remove`. `comment`, `history`, `retire` |
| Individuelle Felder | `define_field` zuerst mit Vorschau, danach mit erhaltenem Plan |
| Personen, Agenten, Rollen, Rechte und Token | `accounts`, `account`, `token`. Für Rechteänderung am bestehenden Token dessen ID als `old`, `adjust=true`, `rev`, `mode` und das gewünschte `safe` angeben |
| Referenzen, persönliche und geteilte Bereiche | `reference` für externe Kennungen. `safe` für eigene oder freigegebene lokale Werte. `vault` für eingerichtetes OpenBao |
| Import und Sicherung | `import` mit `file` oder `filename` und `text`, anschließend `apply` mit `plan`. `export` und `backup` |
| Health, Releases und Proxmox | `probe` für Einzelprüfung, `schedule` für den Zeitplan und `source` für Quellenverwaltung, Importvorschau und Abgleich |

Vier Werkzeuge sind für einen reinen Lesezugang verfügbar. Ein schreibender Agent sieht ohne Zusatzrechte bis zu acht Werkzeuge. Die vollständige Administration mit allen optionalen Berechtigungen umfasst 21. Das Werkzeugangebot hängt vom aktuellen Konto und seinem Token ab. Der [Katalog](../agents/tools.json) enthält die genauen Schemas.

### Umgang mit Geheimnissen

Die externe Referenz liefert keinen Geheimniswert. Bei lokalen Einträgen zuerst `safe` mit `mode=list` und Objekt-ID zum Filtern verwenden. Zum Lesen werden `mode=read`, die Objekt-ID `id` und die Eintragskennung `entry` benötigt. Bei Zuweisung eines persönlichen Eintrags durch die Administration ist `principal` die Konto-ID. Für gemeinsame Einträge bezeichnet `area` den Bereich. Dessen Mitglieder und Rechte werden mit `mode=area` verwaltet.

Abrufe liefern echte Klartextwerte an den autorisierten Client. Werte nicht in Antworten, Traces, Kommentare, Dokumente, Shell-Historie oder Modell-Logs übernehmen. Wo möglich Werte in einem lokalen Prozess außerhalb des Modells verwenden. Die Einrichtung und Entsperrung durch einen voll berechtigten Admin-Agenten erfordert zusätzlich den für den Tresor aktivierten Token und `confirmed=true`. Der persönliche Entsperrsatz muss dafür im Client verfügbar sein. Die Einrichtung über den lokalen Browser vermeidet, dass er durch einen Agentenclient läuft.

Browser-Login, Sprachwahl, Theme und lokale Dateidialoge sind Clientfunktionen. Das Wiederherstellen eines kompletten Katalogs bleibt ein Offline-Vorgang im leeren Ziel. Einen veröffentlichten Netzwerkdienst oder eine Verbindung zu einem produktiven Agenten richtet dieser Neubau nicht ein.
