//! Routes are evidence about the visible inventory, never connectivity assertions.
use super::*;
use ipnet::IpNet;
use std::net::IpAddr;

impl Catalog {
    pub fn lookup_ip(&self, a: &Actor, root: &str, ip: IpAddr) -> Result<V> {
        let edges = self.links(a);
        let mut origin = root;
        let mut result = json!({"start":root,"routes":[],"evidence":"catalog"});
        if self.items[root].data.kind == "service"
            && !edges
                .iter()
                .any(|e| e.from == root && matches!(e.kind.as_str(), "routes_via" | "routes_to"))
        {
            let placement = compute::Placement::visible(self, edges.iter().copied());
            let targets = placement.direct(root);
            result["targets"] = json!(targets);
            if targets.len() != 1 {
                result["resolution"] = json!(if targets.is_empty() {
                    "missing_context"
                } else {
                    "multiple_targets"
                });
                return Ok(result);
            }
            origin = self.items.get_key_value(targets[0]).unwrap().0;
            result["placement"] = json!(
                edges
                    .iter()
                    .find(|e| compute::placement_edge(e) == Some((root, origin)))
                    .map(|e| &e.id)
            );
        }
        result["origin"] = json!(origin);
        let mut candidates = vec![];
        let mut evidence = false;
        let mut conflict = false;
        for l in edges {
            if l.from == origin && matches!(l.kind.as_str(), "routes_via" | "routes_to") {
                evidence = true;
                if let Ok(net) = l.prefix.parse::<IpNet>()
                    && net.contains(&ip)
                {
                    let mut row = json!(l);
                    row["basis"] = json!("explicit");
                    candidates.push((net.prefix_len(), row));
                }
            }
            if l.kind != "member_of" {
                continue;
            }
            let d = &self.items[&l.from].data;
            if d.id != origin && d.parent != origin {
                continue;
            }
            let Some(nic) = &d.nic else { continue };
            if nic.connection == "unused" || nic.assignment == "none" {
                continue;
            }
            for raw in nic.addresses.iter().flatten() {
                let Ok(cidr) = raw.parse::<IpNet>() else {
                    continue;
                };
                let net = cidr.trunc();
                evidence = true;
                if !net.contains(&ip) {
                    continue;
                }
                let target = &self.items[&l.to].data;
                if let Some(prefix) = target.fields.get("prefix").filter(|p| p.contains('/'))
                    && prefix.parse::<IpNet>().is_ok_and(|p| p.trunc() != net)
                {
                    conflict = true;
                    continue;
                }
                candidates.push((net.prefix_len(),json!({"basis":"connected","kind":"member_of","from":origin,"to":l.to,"interface":l.from,"membership":l.id,"address":raw,"prefix":net.to_string()})));
            }
        }
        let best = candidates.iter().map(|(bits, _)| *bits).max();
        let routes: Vec<_> = candidates
            .into_iter()
            .filter(|(bits, _)| Some(*bits) == best)
            .map(|(_, row)| row)
            .collect();
        result["resolution"] = json!(match routes.len() {
            0 if conflict => "conflicting_evidence",
            0 if !evidence => "missing_context",
            0 => "no_match",
            1 => s(&routes[0], "basis"),
            _ => "ambiguous",
        });
        result["routes"] = json!(routes);
        Ok(result)
    }
}
