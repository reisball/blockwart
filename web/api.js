import { writable } from "svelte/store";
export { lang } from "./preferences.js";
export const session = writable(sessionStorage.bwSession || "");
export function setSession(s) {
  sessionStorage.bwSession = s;
  session.set(s);
}
export const uuid = () => crypto.randomUUID();
export async function api(op, args = {}) {
  const r = await fetch("/api/" + op, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + (sessionStorage.bwSession || ""),
    },
    body: JSON.stringify(args),
  });
  if (r.status === 401) setSession("");
  const obj = await r.json().catch(() => ({ error: "format" }));
  if (!r.ok) throw Error(obj.error || "network");
  return obj;
}
export function problem(e, t) {
  return (
    {
      source_in_use: t("Disconnect the data source first."),
      locked: t("Local safe is locked."),
      passphrase: t("Check passphrase. Use at least 16 characters."),
      safe_in_use: t("Remove linked local secrets first."),
      reference: t("Enter an identifier, never a URL or secret."),
      field_key: t("Use x_ followed by lowercase characters, digits and underscores."),
      field_unknown: t("Field not defined yet."),
      field_scope: t("Field does not apply to this type or role."),
      required: t("A mandatory value is missing. Update existing records first."),
      field_value: t("Invalid field value."),
      vlans: t("Use VLANs from 1 to 4094 without overlaps, e.g. 10, 20-23."),
      choices: t("Enter distinct options."),
      login: t("Login failed or session expired."),
      password: t("Choose a password with at least 12 characters."),
      setup: t("Check setup key."),
      limit: t("Too many attempts. Try later."),
      last_admin: t("Keep an active administrator."),
      name: t("Name missing or in use."),
      token: t("Check token name and expiry."),
      grant: t("Select unique grants."),
      conflict: t("Revision changed. Draft retained. Compare current version."),
      forbidden: t("Insufficient permission."),
      collision: t("ID already in use. Enable updates for existing items."),
      duplicate: t("Duplicate ID in file."),
      parent: t("Missing parent or existing children."),
      cycle: t("Cycle in hierarchy."),
      endpoint: t("Check endpoint address, scope and ID."),
      pair: t("Select matching public and internal endpoints."),
      vault_uncertain: t("Outcome uncertain. Reconcile before retrying."),
      config: t("Local configuration missing."),
      format: t("Unknown format or invalid fields."),
      immutable: t("Type or chronology entry is immutable."),
    }[e.message] || t("Check failed · ") + e.message
  );
}
export const work = [
  "task",
  "question",
  "research",
  "requirement",
  "decision",
  "experiment",
  "evidence",
  "repository",
  "chronicle",
  "issue",
  "page",
  "blocker",
];
export const kinds = [
  "host",
  "service",
  "system",
  "network",
  "device",
  "site",
  "component",
  "credential",
  "document",
  "runbook",
  "project",
];
export const labels = {
  manage: "Objekt verwalten",
  full: "Vollzugriff",
  schema: "Schema erweitern",
  hardware: "Geräte und Netzwerke",
  host: "Host",
  network: "Netzwerk",
  site: "Standort",
  system: "System",
  device: "Gerät",
  service: "Dienst",
  component: "Komponente",
  credential: "Zugangsreferenz",
  project: "Projekt",
  runbook: "Runbook",
  document: "Dokument",
  task: "Aufgabe",
  question: "Frage",
  research: "Forschung",
  requirement: "Anforderung",
  decision: "Entscheidung",
  experiment: "Experiment",
  evidence: "Nachweis",
  repository: "Repository",
  chronicle: "Chronik",
  issue: "GitHub-Issue",
  page: "Seite",
  blocker: "Blockade",
  internal: "Intern",
  public: "Öffentlich",
  local: "Lokal",
  unknown: "Unbekannt",
  vpn: "VPN",
  lan: "LAN",
  running: "Läuft",
  stopped: "Gestoppt",
  online: "Online",
  offline: "Offline",
  active: "Aktiv",
  reserved: "DHCP-Reservierung",
  dynamic: "Dynamisch",
  static: "Am Gerät statisch",
  draft: "Entwurf",
  archived: "Archiviert",
  open: "Offen",
  done: "Erledigt",
  maintenance: "Wartung",
  read: "Lesen",
  write: "Bearbeiten",
  comment: "Kommentieren",
  edit: "Bearbeiten",
  scoped: "Gezielte Freigaben",
  reader: "Leser",
  editor: "Bearbeiter",
  admin: "Administrator",
  error: "Fehler",
  observed: "Beobachtet",
  failed: "Fehlgeschlagen",
};
export const icon = {
  host: "Server",
  device: "Monitor",
  network: "Network",
  site: "MapPin",
  credential: "LockKeyhole",
  project: "FolderKanban",
  runbook: "BookOpen",
  document: "FileText",
  service: "Layers",
  system: "HardDrive",
  evidence: "FileCheck2",
  repository: "GitBranch",
};
export const relations = [
  "hosts",
  "reserved_by",
  "attached_to",
  "uplinks_to",
  "member_of",
  "routes_via",
  "related_to",
  "uses",
  "depends_on",
  "supports",
  "feeds",
  "exposes",
  "documents",
  "operations_runbook_for",
  "applies_to",
  "blocked_by",
  "evidence_for",
  "implements",
  "informed_by",
  "precedes",
  "supersedes",
  "cites",
  "via",
  "runs_on",
  "registered_with",
  "passed_through_to",
  "integrated_with",
  "communicates_via",
  "routes_to",
  "tunnel_to",
  "peers_with",
];
export function download(data, name) {
  const link = document.createElement("a");
  link.download = name;
  link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}
