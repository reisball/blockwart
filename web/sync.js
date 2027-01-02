import { fieldLabel } from "./fields.js";

export function syncLabel(path, definitions, t) {
  if (path.startsWith("fields.")) return fieldLabel(path.slice(7), definitions, t);
  return (
    {
      "resources.cpu": "CPU",
      "resources.memory": t("Memory"),
      "resources.storage": t("Storage"),
      "compute.type": t("Compute type"),
      "compute.state": t("Runtime state"),
      "nic.type": t("Interface type"),
      "nic.mac": "MAC",
      "nic.addresses": t("Addresses with prefix"),
      "nic.untagged": t("Untagged traffic"),
      "nic.assignment": t("IP assignment"),
      "nic.tagged": t("Tagged VLANs"),
    }[path] || path
  );
}

export function adjustable(path) {
  return path !== "compute.type" && path !== "fields.slot";
}

export function fieldShortcut(node, handle) {
  function doubleClick(e) {
    const row = e.target.closest("[data-resource],[data-field],[data-sync-path]");
    if (!row || !node.contains(row)) return;
    const { resource, field, syncPath } = row.dataset;
    const path = syncPath || (resource ? "resources." + resource : "fields." + field);
    if (adjustable(path)) handle(path);
  }
  node.addEventListener("dblclick", doubleClick);
  return {
    destroy() {
      node.removeEventListener("dblclick", doubleClick);
    },
  };
}
