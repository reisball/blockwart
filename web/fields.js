export const fields = {
  aliases: "Aliases",
  summary: "Summary",
  motivation: "Motivation",
  os: "Operating system",
  address_mode: "IP assignment",
  installed_at: "Installed on",
  gpu: "GPU",
  disk: "Disk space",
  repository: "GitHub repository",
  version: "Installed version",
  cpu: "CPU",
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
  system: ["aliases", "role", "os", "cpu", "memory", "disk", "address", "version", "software"],
  component: ["version", "source"],
  document: ["source", "verified"],
  runbook: ["prerequisites", "steps", "check", "rollback", "verified"],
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
      ...(["host", "device", "network", "system"].includes(d.kind)
        ? ["address_mode", "installed_at"]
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
