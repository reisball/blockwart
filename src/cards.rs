use super::*;
use std::collections::{BTreeSet, VecDeque};

pub fn stamped(v: &V, mut answer: V) -> V {
    // Hash only the authorized projection, never the global catalog or its epoch.
    let stamp = hash(
        &json!([
            v.get("select"),
            v.get("exact_name"),
            v.get("responsible"),
            v.get("work"),
            v.get("relationships"),
            v.get("project_sections"),
            v.get("neighbors"),
            answer
        ])
        .to_string(),
    )[..24]
        .to_owned();
    if s(v, "if_none_match") == stamp {
        return json!({"unchanged":true,"etag":stamp});
    }
    answer["etag"] = json!(stamp);
    answer
}
fn trimmed(v: &V) -> V {
    let Some(value) = v.as_str() else {
        return v.clone();
    };
    if value.chars().count() > 128 {
        json!(format!("{}…", value.chars().take(128).collect::<String>()))
    } else {
        v.clone()
    }
}
impl Catalog {
    pub fn card(&self, a: &Actor, i: &str, graph: &[Edge]) -> V {
        let r = &self.items[i];
        let d = &r.data;
        let brief = self.brief(i);
        let mut card = json!({"id":i,"rev":r.rev,"name":d.name,"kind":d.kind,"status":d.status,"facts":brief["facts"],"access":self.access(a,i,false)["documented"],"sync":self.provider_facts(a,i)});
        if let Some(resources) = brief.get("resources") {
            card["resources"] = resources.clone();
        }
        // Keep the search card small. Full interfaces and mappings are in inspect.sync.
        if let Some(sync) = card["sync"].as_object_mut() {
            let mut ips = BTreeSet::new();
            if let Some(config) = sync.remove("config") {
                sync.insert("configuration".into(), config["status"].clone());
                if !config["features"].is_null() {
                    sync.insert("features".into(), config["features"].clone());
                }
                for nic in config["interfaces"].as_array().into_iter().flatten() {
                    for key in ["ip", "ip6"] {
                        if let Some(ip) = nic[key].as_str() {
                            ips.insert(ip.to_string());
                        }
                    }
                }
            }
            if !ips.is_empty() {
                sync.insert(
                    "configured_ips".into(),
                    json!(ips.into_iter().take(6).collect::<Vec<_>>()),
                );
            }
            if let Some(net) = sync.remove("reported_network") {
                let mut ips = BTreeSet::new();
                for nic in net["interfaces"].as_array().into_iter().flatten() {
                    for addr in nic["addresses"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(V::as_str)
                    {
                        ips.insert(addr);
                    }
                }
                sync.insert("network_status".into(), net["status"].clone());
                if !ips.is_empty() {
                    sync.insert(
                        "reported_ips".into(),
                        json!(ips.into_iter().take(6).collect::<Vec<_>>()),
                    );
                }
            }
        }
        let mut parent = d.parent.as_str();
        while self.level(a, parent) > 0 {
            let p = &self.items[parent].data;
            if p.kind == "site" {
                card["site"] = json!(p.name);
                break;
            }
            parent = &p.parent
        }
        if !d.text.is_empty() && d.kind != "credential" {
            card["excerpt"] = trimmed(&json!(d.text));
        }
        if !d.tags.is_empty() {
            card["tags"] = self.brief(i)["tags"].clone();
        }
        for (k, v) in d.fields.iter().filter(|(k, _)| k.starts_with("x_")).take(4) {
            card["facts"][k] = trimmed(&json!(v));
        }
        let op = self.operations(i);
        card["endpoints"] = op["endpoints"].clone();
        card["latest"] = op["latest_tag"].clone();
        if let Some(obs) = self.observations.get(i) {
            card["checks"] = obs.clone();
        }
        let recent = &op["last_version_change"];
        if !recent.is_null() {
            card["version_change"] = json!([recent["at"],recent["actor"],recent["access"]["label"],{"before":trimmed(&recent["change"]["before"]),"after":trimmed(&recent["change"]["after"])}]);
        }
        card["compute"] = self.summary_compute(&crate::compute::Placement::visible(self, graph), i);
        let placement = self.placement(graph, i);
        let mut where_ = vec![];
        for p in &placement {
            where_.push(json!([p["relation"], p["item"]["name"], p["item"]["id"]]))
        }
        card["placement"] = json!(where_);
        let mut links = vec![];
        let mut knowledge = vec![];
        let mut seen = BTreeSet::new();
        for l in graph.iter().filter(|l| l.from == i || l.to == i) {
            let id = if l.from == i { &l.to } else { &l.from };
            if placement.iter().any(|p| s(&p["item"], "id") == id) {
                continue;
            }
            if l.kind == "contains"
                && graph.iter().any(|e| {
                    e.kind != "contains"
                        && ((e.from == i && e.to == *id) || (e.to == i && e.from == *id))
                })
            {
                continue;
            }
            if !seen.insert((id, l.kind.as_str())) {
                continue;
            }
            let e = &self.items[id];
            let work = WORK.contains(&e.data.kind.as_str())
                || matches!(e.data.kind.as_str(), "runbook" | "document" | "project");
            let list = if work { &mut knowledge } else { &mut links };
            if list.len() >= 6 {
                card[if work { "more_work" } else { "more_links" }] = json!(true);
                continue;
            }
            let dir = if l.from == i { "out" } else { "in" };
            let mut item =
                json!({"id":id,"name":e.data.name,"kind":e.data.kind,"via":l.kind,"dir":dir});
            if !l.protocol.is_empty() {
                item["protocol"] = json!(l.protocol);
            }
            if !l.prefix.is_empty() {
                item["prefix"] = json!(l.prefix);
            }
            if work {
                item["rev"] = json!(e.rev);
                if l.target_rev > 0 {
                    item["pinned"] = json!(if l.from == i {
                        l.target_rev
                    } else {
                        l.source_rev
                    });
                }
            }
            list.push(item);
        }
        card["links"] = json!(links);
        card["work"] = json!(knowledge);
        let mut events = vec![];
        for e in self.events.iter().rev().filter(|e| {
            e.target == i
                && matches!(
                    e.action.as_str(),
                    "create" | "update" | "comment" | "link" | "unlink"
                )
        }) {
            if matches!(e.action.as_str(), "link" | "unlink")
                && self.level(a, s(&e.detail, "to")) == 0
            {
                continue;
            }
            if e.action == "update"
                && e.changes.len() == 1
                && e.changes.contains_key("fields.version")
                && recent["at"] == e.at
            {
                continue;
            }
            let mut event = json!({"at":e.at,"actor":self.event_name(e),"action":e.action});
            if e.imported {
                event["imported"] = json!(true);
            }
            if let Some(label) = e.access.get("label")
                && (e.access["kind"] != "source" || self.admin(a))
            {
                event["via"] = label.clone();
            }
            if e.action == "comment" {
                event["text"] = trimmed(&e.detail["text"]);
            }
            if e.action == "update" {
                event["fields"] = json!(e.changes.keys().take(6).collect::<Vec<_>>());
            }
            if matches!(e.action.as_str(), "link" | "unlink") {
                event["relation"] = e.detail["kind"].clone();
                event["to"] = e.detail["to"].clone();
            }
            events.push(event);
            if events.len() == 2 {
                break;
            }
        }
        card["activity"] = json!(events);
        card.as_object_mut().unwrap().retain(|_, v| {
            !v.is_null()
                && v != ""
                && !v.as_array().is_some_and(|x| x.is_empty())
                && !v.as_object().is_some_and(|x| x.is_empty())
        });
        card
    }
    pub fn report(&self, a: &Actor) -> V {
        let mut counts = Map::<String, usize>::new();
        let mut gaps = vec![];
        let links = self.links(a);
        for (id, r) in &self.items {
            if self.level(a, id) == 0 {
                continue;
            }
            let d = &r.data;
            *counts.entry(d.kind.clone()).or_default() += 1;
            let mut missing = vec![];
            if d.endpoints.iter().any(|ep| ep.scope == "unknown") {
                missing.push("scope")
            }
            if d.kind == "service"
                && !links.iter().any(|l| {
                    matches!(
                        l.kind.as_str(),
                        "documents" | "operations_runbook_for" | "applies_to"
                    ) && (l.from == *id || l.to == *id)
                })
            {
                missing.push("documentation")
            }
            if d.kind == "requirement"
                && !links.iter().any(|l| {
                    l.kind == "evidence_for"
                        && l.to == *id
                        && l.target_rev == r.rev
                        && self.items[&l.from].rev == l.source_rev
                })
            {
                missing.push("evidence")
            }
            if !missing.is_empty() {
                gaps.push(json!({"id":id,"name":d.name,"missing":missing}))
            }
        }
        json!({"counts":counts,"gaps":gaps})
    }
    pub fn shortest(&self, a: &Actor, v: &V) -> Result<V> {
        let start = s(v, "id");
        let end = s(v, "to");
        need(
            self.level(a, start) > 0 && self.level(a, end) > 0,
            "missing",
        )?;
        let edges = self.graph(a);
        let mut prev = Map::new();
        let mut queue = VecDeque::from([start]);
        let mut seen = BTreeSet::from([start]);
        while let Some(node) = queue.pop_front() {
            if node == end {
                break;
            }
            for l in &edges {
                if (!s(v, "kind").is_empty() && l.kind != s(v, "kind"))
                    || (l.kind == "contains" && v["grouping"] != true)
                {
                    continue;
                }
                let next = if l.from == node && s(v, "direction") != "in" {
                    l.to.as_str()
                } else if l.to == node && s(v, "direction") != "out" {
                    l.from.as_str()
                } else {
                    continue;
                };
                if seen.insert(next) {
                    prev.insert(next, (node, l));
                    queue.push_back(next)
                }
            }
        }
        if !seen.contains(end) {
            return Ok(json!({"path":[],"edges":[]}));
        }
        let mut cursor = end;
        let mut path = vec![self.brief(end)];
        let mut steps = vec![];
        while cursor != start {
            let (node, l) = prev[cursor];
            let mut edge = json!(l);
            edge.as_object_mut()
                .unwrap()
                .retain(|_, v| v != "" && v != 0);
            steps.push(edge);
            path.push(self.brief(node));
            cursor = node;
        }
        steps.reverse();
        path.reverse();
        Ok(json!({"path":path,"edges":steps}))
    }
}
