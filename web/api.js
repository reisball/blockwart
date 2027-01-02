import { writable } from "svelte/store";
export { lang } from "./preferences.js";
const rememberedKey = "bwRemembered";
function remembered() {
  try {
    const value = localStorage.getItem(rememberedKey);
    return /^Browser [a-f0-9]{24}$/.test(value) ? value : "";
  } catch {
    return "";
  }
}

// Only a selector is persistent in JS. The matching secret is an HttpOnly cookie.
let active = sessionStorage.bwSession || remembered();
export const session = writable(active);
export function setSession(secret, selector) {
  const next = selector ? "Browser " + selector : secret || "";
  if (selector) localStorage.setItem(rememberedKey, next);
  else if (active && active === remembered()) localStorage.removeItem(rememberedKey);
  if (secret) sessionStorage.bwSession = secret;
  else sessionStorage.removeItem("bwSession");
  active = next;
  session.set(active);
}
window.addEventListener("storage", (event) => {
  if (
    (event.key === rememberedKey || event.key === null) &&
    active.startsWith("Browser ") &&
    active !== remembered()
  ) {
    // Drop this session on logout or replacement. Never switch an open tab to another user.
    active = "";
    session.set("");
  }
});
export const uuid = () => crypto.randomUUID();
export async function api(op, args = {}) {
  const current = active;
  const r = await fetch("/api/" + op, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: current.startsWith("Browser ") ? current : "Bearer " + current,
    },
    body: JSON.stringify(args),
  });
  if (r.status === 401 && current === active) setSession("");
  const obj = await r.json().catch(() => ({ error: "format" }));
  if (!r.ok) throw Error(obj.error || "network");
  return obj;
}
export function problem(e, t) {
  return (
    {
      interface_in_use: t("Remove interface links first."),
      address: t("Use distinct IPv4 or IPv6 addresses with prefixes."),
      unused: t("An unused port cannot be attached or assigned to a network."),
      mac: t("Enter six hexadecimal byte pairs separated by colons."),
      edge: t("Check the link type and both objects."),
      work_status: t("Choose a supported work status."),
      responsible: t("Choose an active account you can assign."),
      work_reference: t("Choose an active account or a stable ref: key."),
      work_priority: t("Choose a valid priority."),
      refresh_required: t("Refresh the project before resuming changes."),
      project_summary: t("Enter a short summary of up to 500 characters."),
      project_status: t("Select a project status."),
      project_url: t("Use a named HTTP or HTTPS link without credentials."),
      report: t("Choose a PDF, TXT, MD, JSON or CSV report up to 1 MiB."),
      report_limit: t("Report storage is full."),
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
      password: t("Choose a password with at least 8 characters."),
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
      parent_unavailable: t("Save the parent first or verify access."),
      continuation: t("The graph or query changed. Restart the trace."),
      source_locked: t("The data source manages this field. Reload the object."),
      immutable: t("Type or chronology entry is immutable."),
    }[e.message] || t("Check failed · ") + e.message
  );
}
export const projectStates = ["idea", "planned", "active", "paused", "completed", "discarded"];
export const work = [
  "finding",
  "next_step",
  "article",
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
export const inventoryKinds = [
  "host",
  "service",
  "system",
  "network",
  "device",
  "site",
  "component",
  "credential",
  "interface",
  "uplink",
];
export const kinds = [...inventoryKinds, "document", "runbook", "project"];
export const labels = {
  disconnected: "Getrennt",
  physical_host: "Physischer Host",
  platform: "Plattform",
  vm: "VM",
  system_container: "Systemcontainer",
  application_container: "Anwendungscontainer",
  manual: "Manuell",
  proxmox: "Proxmox",
  confirmed: "Bestätigt",
  ambiguous: "Widersprüchlich",
  multiple: "Mehrere",
  missing: "Fehlend",
  stale: "Veraltet",
  paused: "Pausiert",
  suspended: "Angehalten",
  virtualization: "Virtualisierung",
  container_runtime: "Container-Laufzeit",
  other: "Sonstige",
  cpu: "CPU",
  memory: "Arbeitsspeicher",
  storage: "Speicher",
  installed: "Verbaut",
  capacity: "Kapazität",
  root_filesystem: "Root-Dateisystem",
  datastore: "Datenspeicher",
  allocation: "Zuweisung",
  usage: "Verbrauch",
  manage: "Objekt verwalten",
  full: "Vollzugriff",
  schema: "Schema erweitern",
  hardware: "Geräte und Netzwerke",
  interface: "Schnittstelle",
  uplink: "Internetzugang",
  physical: "Physisch",
  virtual: "Virtuell",
  bridge: "Brücke",
  switch_port: "Switch-Port",
  vlan: "VLAN",
  tunnel: "Tunnel",
  none: "Keine",
  mixed: "Gemischt",
  unused: "Ungenutzt",
  dhcp: "DHCP",
  slaac: "SLAAC",
  gateway: "Gateway",
  host: "Host",
  network: "Netzwerk",
  site: "Standort",
  system: "System",
  device: "Gerät",
  service: "Dienst",
  component: "Komponente",
  credential: "Zugangsreferenz",
  idea: "Idee",
  planned: "Geplant",
  completed: "Abgeschlossen",
  discarded: "Verworfen",
  finding: "Erkenntnis",
  next_step: "Nächster Schritt",
  article: "Artikel",
  github: "GitHub",
  gitea: "Gitea",
  documentation: "Dokumentation",
  project: "Projekt",
  runbook: "Runbook",
  document: "Dokument",
  task: "Aufgabe",
  question: "Frage",
  conditions: "Bedingungen",
  result: "Ergebnis",
  answer: "Antwort",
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
  blocked: "Blockiert",
  in_progress: "In Arbeit",
  waiting: "Wartet",
  cancelled: "Abgebrochen",
  urgent: "Dringend",
  high: "Hoch",
  normal: "Normal",
  low: "Niedrig",
  running: "Läuft",
  stopped: "Aus",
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
  interface: "Link",
  uplink: "Globe",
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
  "gateway",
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
