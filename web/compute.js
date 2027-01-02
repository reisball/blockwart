export const types = [
  "physical_host",
  "platform",
  "vm",
  "system_container",
  "application_container",
  "service",
  "unknown",
];
export const states = ["running", "stopped", "paused", "suspended", "online", "offline", "unknown"];
export function descendants(snap, root, recursive) {
  if (!root || !snap) return null;
  const down = new Map();
  for (const edge of snap.edges) {
    if (!["runs_on", "hosts"].includes(edge.kind)) continue;
    const [host, child] = edge.kind === "runs_on" ? [edge.to, edge.from] : [edge.from, edge.to];
    if (
      !["host", "system"].includes(snap.items[host].data.kind) ||
      !["system", "service"].includes(snap.items[child].data.kind) ||
      snap.items[child].compute?.placement === "ambiguous"
    )
      continue;
    if (!down.has(host)) down.set(host, []);
    down.get(host).push(child);
  }
  const result = new Set(),
    pending = [root];
  for (const id of pending)
    for (const child of down.get(id) || []) {
      if (child === root || result.has(child)) continue;
      result.add(child);
      if (recursive) pending.push(child);
    }
  return result;
}
export function inventoryStatus(row, label) {
  const state = row.compute?.state;
  return [
    state && state !== "unknown" ? label(state) : "",
    row.data.status !== "active" ? label(row.data.status) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
export const byteScale = { bytes: 1, MiB: 2 ** 20, GiB: 2 ** 30, TiB: 2 ** 40 };
export function sizeUnit(n) {
  return ["TiB", "GiB", "MiB"].find((unit) => n >= byteScale[unit] && n % byteScale[unit] === 0) || "bytes";
}
export function primaryScope(type, metric) {
  if (type === "physical_host") return "installed";
  if (type === "platform") return metric === "storage" ? "root_filesystem" : "capacity";
  return ["vm", "application_container", "system_container"].includes(type) ? "allocation" : "";
}
export function cpuUnit(unit, t) {
  return (
    { vcpu: "vCPU", cores: t("Cores"), count: t("Count"), logical_cpu: t("Logical processors") }[unit] || unit
  );
}
export function displayUnit(fact) {
  const size = fact.unit === "bytes" ? sizeUnit(fact.value) : null;
  return size
    ? fact.value / byteScale[size] + " " + (size === "bytes" ? "B" : size)
    : fact.value + " " + ({ vcpu: "vCPU", logical_cpu: "logical CPU" }[fact.unit] || fact.unit);
}
