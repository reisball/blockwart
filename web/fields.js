export const flags = [
  "privileged",
  "nesting",
  "keyctl",
  "fuse",
  "on_boot",
  "guest_agent",
  "firewall",
  "link_down",
];
export const fields = {
  assignee_ref: "Assigned to",
  waiting_on_ref: "Waiting for",
  work_priority: "Priority",
  privileged: "Privileged",
  nesting: "Nesting",
  keyctl: "Keyctl",
  fuse: "FUSE",
  on_boot: "Start on boot",
  guest_agent: "Guest agent",
  passthrough: "Device passthrough",
  reported_addresses: "Reported IP addresses",
  bridge: "Bridge",
  model: "Adapter model",
  gw: "IPv4 gateway",
  gw6: "IPv6 gateway",
  firewall: "Firewall",
  link_down: "Link disabled",
  address_origin: "Address source",
  adapter: "Adapter",
  slot: "Slot",
  ip: "IPv4 address",
  ip6: "IPv6 address",
  when: "When to use",
  aliases: "Aliases",
  summary: "Summary",
  motivation: "Motivation",
  os: "Operating system",
  os_version: "Operating system version",
  address_mode: "IP assignment",
  installed_at: "Installed on",
  gpu: "GPU",
  disk: "Disk space",
  repository: "GitHub repository",
  version: "Installed version",
  cpu: "CPU",
  cpu_model: "CPU model or description",
  memory: "Memory",
  address: "Address",
  room: "Room",
  role: "Role",
  hardware: "Hardware",
  software: "Installed software",
  source: "Source",
  health: "Manual health status",
  interface: "Interface",
  port: "Physical port",
  prefix: "Prefix",
  isp: "Internet provider",
  verified: "Verified on",
  prerequisites: "Prerequisites",
  steps: "Steps",
  check: "Success check",
  rollback: "Rollback",
  criteria: "Criteria",
  result: "Result",
  question: "Question",
  answer: "Answer",
  goal: "Goal",
  conditions: "Conditions",
  provider: "HTTP / Gatus",
  monitor: "Monitoring URL",
  release_url: "Release API (optional with a GitHub URL)",
  pve_id: "Proxmox ID",
  pve_status: "Last observed state",
  pve_name: "Name in Proxmox",
  pve_ram: "Memory (Proxmox)",
  pve_disk: "Storage (Proxmox)",
  pve_cpu: "CPU (Proxmox)",
  pve_missing: "Missing since",
  issue: "Issue",
  pr: "Pull request",
  commit: "Commit",
};

const defaults = {
  host: [
    "aliases",
    "os",
    "os_version",
    "cpu",
    "gpu",
    "disk",
    "memory",
    "address",
    "room",
    "role",
    "hardware",
    "software",
    "version",
  ],
  device: ["aliases", "address", "room", "role", "hardware", "software"],
  service: [
    "summary",
    "aliases",
    "version",
    "repository",
    "source",
    "provider",
    "monitor",
    "release_url",
    "health",
  ],
  uplink: ["isp"],
  network: ["role", "address", "prefix", "interface", "port"],
  system: ["role", "aliases", "os", "os_version", "cpu_model", "address"],
  component: ["version", "source"],
  document: ["source", "verified"],
  runbook: ["summary", "when", "prerequisites", "steps", "check", "rollback", "verified"],
  project: ["summary", "motivation", "goal", "source"],
  finding: ["source"],
  article: ["source"],
  decision: ["source"],
  repository: ["repository", "issue", "pr", "commit", "version"],
  requirement: ["criteria", "source"],
  experiment: ["conditions", "result", "version", "source"],
  evidence: ["criteria", "result", "version", "source"],
  research: ["question", "answer", "source"],
  issue: ["repository", "issue", "pr", "commit", "version"],
};
export function applicableFields(d, definitions) {
  const fieldKeys = [
    ...new Set([
      ...(defaults[d.kind] || []),
      ...(d.kind === "system" && ["platform", "application_container"].includes(d.compute?.type)
        ? ["version"]
        : []),
      ...(["host", "device", "network", "system"].includes(d.kind)
        ? d.kind === "system"
          ? ["address_mode"]
          : ["address_mode", "installed_at"]
        : d.kind === "service"
          ? ["installed_at"]
          : []),
      ...Object.keys(d.fields).filter((k) => !definitions[k] && !k.startsWith("pve_")),
      ...(Object.values(definitions).some((f) => f.role && f.kind === d.kind) ? ["role"] : []),
    ]),
  ];
  const customFields = Object.values(definitions).filter(
    (f) =>
      (d.kind === f.kind || (f.kind === "hardware" && ["network", "device"].includes(d.kind))) &&
      (!f.role.trim() || f.role.trim().toLowerCase() === (d.fields.role || "").trim().toLowerCase()),
  );

  const remaining = Object.keys(d.fields).filter(
    (k) => !fieldKeys.includes(k) && !customFields.some((f) => f.key === k),
  );
  return { fieldKeys, customFields, keys: [...fieldKeys, ...customFields.map((f) => f.key), ...remaining] };
}
export function fieldLabel(k, definitions, t) {
  return definitions[k]?.label || t(fields[k] || k, "field");
}

export const systemKeys = [
  "os",
  "os_version",
  "cpu_model",
  "cpu",
  "gpu",
  "memory",
  "disk",
  "hardware",
  "privileged",
  "nesting",
  "keyctl",
  "fuse",
  "on_boot",
  "guest_agent",
  "passthrough",
];
export const addressKeys = ["address", "address_mode", "reported_addresses"];
export function fieldGroup(d, key) {
  if (d.kind !== "system") return "details";
  if (systemKeys.includes(key)) return "system";
  if (addressKeys.includes(key)) return "network";
  if (key === "installed_at") return "date";
  if (
    key === "software" ||
    (key === "version" && !["platform", "application_container"].includes(d.compute?.type))
  )
    return "software";
  return "details";
}

export function systemLabel(d, key, definitions, t) {
  if (d.kind === "system") {
    const title = {
      aliases: "Additional search names",
      address: "Primary address",
      installed_at: "Installation date",
      cpu: "CPU notes",
      disk: "Storage notes",
      memory: "Memory notes",
    }[key];
    if (title) return t(title);
  }
  return fieldLabel(key, definitions, t);
}
