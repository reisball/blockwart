import dagre from "@dagrejs/dagre";
export const layers = {
  physical: ["attached_to", "uplinks_to", "passed_through_to", "peers_with"],
  placement: ["hosts", "runs_on"],
  grouping: ["contains"],
  network: [
    "member_of",
    "gateway",
    "reserved_by",
    "tunnel_to",
    "routes_via",
    "routes_to",
    "communicates_via",
  ],
  apps: ["via", "uses", "registered_with", "integrated_with", "depends_on", "exposes", "feeds", "supports"],
};
export const colors = {
  physical: "var(--cable)",
  placement: "var(--placement)",
  grouping: "var(--grouping)",
  network: "var(--routes)",
  apps: "var(--apps)",
  other: "var(--other)",
};
export function layer(k) {
  return Object.keys(layers).find((n) => layers[n].includes(k)) || "other";
}
export const names = {
  attached_to: "Anschluss",
  uplinks_to: "Uplink",
  reserved_by: "IP reserviert durch",
  member_of: "Mitglied",
  gateway: "Gateway",
  routes_via: "Route über",
  routes_to: "Route ins Netz",
  tunnel_to: "Tunnel",
  peers_with: "Kopplung",
  communicates_via: "Kommunikation",
  passed_through_to: "Durchreichung",
  hosts: "Betrieb",
  runs_on: "Läuft auf",
  contains: "Zuordnung",
  registered_with: "Registriert bei",
  integrated_with: "Integration",
  via: "Über Proxy",
  uses: "Nutzt",
  depends_on: "Abhängig von",
  exposes: "Veröffentlicht",
  documents: "Dokumentiert",
  operations_runbook_for: "Betriebsanleitung",
  applies_to: "Gilt für",
  evidence_for: "Nachweis für",
  related_to: "Bezug",
  supports: "Unterstützt",
  feeds: "Versorgt",
  blocked_by: "Blockiert durch",
  implements: "Setzt um",
  informed_by: "Gestützt auf",
  precedes: "Geht voraus",
  supersedes: "Ersetzt",
  cites: "Zitiert",
};
export function vlanSummary(nic, lang) {
  if (!nic) return "";
  const de = lang === "de";
  const plain = de ? "Ungetaggt" : "Untagged";
  const tagged = de ? "Getaggt" : "Tagged";
  return [
    nic.untagged === "plain" ? plain : typeof nic.untagged === "number" ? plain + " " + nic.untagged : "",
    nic.tagged ? tagged + " " + nic.tagged : "",
    nic.pvid ? "PVID " + nic.pvid : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
export function caption(l, lang) {
  const relation = lang === "de" ? names[l.kind] : null;
  return [relation || l.kind.replaceAll("_", " "), l.protocol, l.prefix, l.interface, l.remote_interface]
    .filter(Boolean)
    .join(" · ");
}
export function site(d, snap) {
  let obj = d;
  while (obj) {
    if (obj.kind === "site") return obj;
    obj = snap.items[obj.parent]?.data;
  }
}
export function draw(snap, root, end, depth, selected, lang) {
  const items = Object.values(snap.items).map((r) => r.data);
  const edges = [...snap.edges];
  for (const d of items)
    if (d.parent) edges.push({ from: d.parent, to: d.id, id: "parent:" + d.id, kind: "contains" });
  // A NIC's fixed owner is part of its identity. Show these parent edges
  // with networking even when the general hierarchy layer is off.
  const layerOf = (e) =>
    e.kind === "contains" &&
    (snap.items[e.to].data.nic ||
      (snap.items[e.from].data.kind === "site" && ["network", "uplink"].includes(snap.items[e.to].data.kind)))
      ? "network"
      : layer(e.kind);
  const active = edges
    .filter((l) => selected.includes(layerOf(l)))
    .sort((a, b) => Number(a.kind === "contains") - Number(b.kind === "contains"));
  const adj = new Map(items.map((o) => [o.id, []]));
  for (const e of active) {
    adj.get(e.from).push([e.to, e]);
    adj.get(e.to).push([e.from, e]);
  }
  const queue = root ? [root] : [];
  const prev = new Map(),
    dist = new Map(queue.map((id) => [id, 0]));
  for (const i of queue) {
    if (!end && dist.get(i) >= depth) continue;
    for (const [next, e] of adj.get(i) || [])
      if (!dist.has(next)) {
        prev.set(next, [i, e]);
        dist.set(next, dist.get(i) + 1);
        queue.push(next);
      }
  }
  let ids = root
    ? queue
    : items
        .filter((i) => adj.get(i.id).length || selected.length === Object.keys(colors).length)
        .map((i) => i.id);
  let path = [];
  if (end && root) {
    if (!dist.has(end)) return { none: true, nodes: [], edges: [] };
    ids = [end];
    while (ids[0] !== root) {
      const [p, e] = prev.get(ids[0]);
      path.unshift(e);
      ids.unshift(p);
    }
  }
  // Keep the bounded drawing usable even when a host has hundreds of descendants.
  let limited = ids.length > 90;
  const visible = new Set(ids.slice(0, 90));
  const g = new dagre.graphlib.Graph({ multigraph: true });
  g.setGraph({
    rankdir: "LR",
    nodesep: 28,
    ranksep: 74,
    edgesep: 20,
    marginx: 40,
    marginy: 38,
    ranker: "tight-tree",
  });
  g.setDefaultEdgeLabel(() => ({}));
  for (const i of visible) g.setNode(i, { width: 188, height: 70 });
  const links = path.length ? path : active.filter((l) => visible.has(l.from) && visible.has(l.to));
  if (links.length > 180) limited = true;
  for (const e of links.slice(0, 180)) {
    if (!visible.has(e.from) || !visible.has(e.to)) continue;
    const [from, to] = [e.from, e.to].map((id) => snap.items[id].data);
    const text = caption(
      {
        ...e,
        interface: e.interface || (from.nic && from.name),
        remote_interface: e.remote_interface || (to.nic && to.name),
      },
      lang,
    );
    g.setEdge(
      e.from,
      e.to,
      { width: Math.min(180, text.length * 6.2 + 20), height: 22, labelpos: "c", edge: e, text },
      e.id,
    );
  }
  if (!g.nodeCount()) return { none: true, nodes: [], edges: [] };
  dagre.layout(g);
  const nodes = g.nodes().map((id) => ({ ...g.node(id), id, data: snap.items[id].data }));
  const lines = g.edges().map((i) => {
    const e = g.edge(i);
    return {
      ...e,
      ...e.edge,
      color: colors[layerOf(e.edge)],
      points: e.points.map((p) => p.x + "," + p.y).join(" "),
    };
  });
  return { limited, nodes, edges: lines, width: g.graph().width, height: g.graph().height };
}
