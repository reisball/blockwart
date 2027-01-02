use crate::model::*;
use serde_json::{Value as V, json};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

pub fn normalize(s: &str) -> String {
    s.chars()
        .flat_map(char::to_lowercase)
        .filter(|c| c.is_alphanumeric())
        .collect()
}
pub fn score(row: &V, query: &str) -> u8 {
    let d = &row["data"];
    let name = normalize(s(d, "name"));
    let q = normalize(query);
    if q.is_empty() {
        return 1;
    }
    if name == q || normalize(s(d, "id")) == q {
        return 5;
    }
    if name.contains(&q) {
        return 4;
    }
    if normalize(&json!([d["tags"], d["fields"]["aliases"], d["fields"]["role"]]).to_string())
        .contains(&q)
    {
        return 3;
    }
    let all = normalize(&json!([d, row.get("sync"), row["responsible"]["name"]]).to_string());
    if query
        .split_whitespace()
        .map(normalize)
        .all(|part| all.contains(&part))
    {
        2
    } else {
        0
    }
}
impl Catalog {
    pub fn brief(&self, i: &str) -> V {
        let e = &self.items[i];
        let d = &e.data;
        let mut facts = BTreeMap::new();
        for k in [
            "role",
            "address",
            "address_mode",
            "installed_at",
            "summary",
            "aliases",
            "os",
            "os_version",
            "hardware",
            "cpu",
            "cpu_model",
            "gpu",
            "disk",
            "repository",
            "memory",
            "reported_addresses",
            "privileged",
            "nesting",
            "bridge",
            "passthrough",
            "room",
            "software",
            "version",
            "protocol",
            "interface",
            "source",
        ] {
            if let Some(value) = d.fields.get(k) {
                facts.insert(k, value.chars().take(140).collect::<String>());
            }
        }
        let mut row = json!({"id":i,"name":d.name,"kind":d.kind,"compute_type":d.class(),"status":d.status,"rev":e.rev,"facts":facts,"tags":d.tags.iter().take(6).collect::<Vec<_>>()});
        if let Some(c) = &d.compute {
            for r in &c.resources {
                if r.scope == crate::compute::primary_scope(d.class(), &r.metric) {
                    row["resources"][&r.metric] = json!({"value":r.value,"unit":r.unit});
                }
            }
        }
        row
    }
    pub fn graph(&self, a: &Actor) -> Vec<Edge> {
        let mut edges: Vec<_> = self.links(a).into_iter().cloned().collect();
        for (i, e) in &self.items {
            if !e.data.parent.is_empty()
                && self.level(a, i) > 0
                && self.level(a, &e.data.parent) > 0
            {
                edges.push(Edge {
                    id: format!("parent:{i}"),
                    from: e.data.parent.clone(),
                    to: i.clone(),
                    kind: "contains".into(),
                    source: "parent".into(),
                    ..Default::default()
                })
            }
        }
        edges
    }
    pub fn walk(
        &self,
        edges: &[Edge],
        root: &str,
        depth: u64,
        cap: usize,
        kind: &str,
        direction: &str,
    ) -> V {
        self.walk_page(edges, root, depth, cap, kind, direction, 0)
    }
    #[allow(clippy::too_many_arguments)]
    fn walk_page(
        &self,
        edges: &[Edge],
        root: &str,
        depth: u64,
        cap: usize,
        kind: &str,
        direction: &str,
        skip: usize,
    ) -> V {
        let mut queue = VecDeque::from([(root, 0)]);
        let mut visited = BTreeSet::from([root]);
        let mut included = BTreeSet::new();
        let mut nodes = vec![];
        let mut steps = vec![];
        let mut limited = false;
        while let Some((i, d)) = queue.pop_front() {
            if d >= depth {
                continue;
            }
            for e in edges {
                if !kind.is_empty() && kind != e.kind {
                    continue;
                }
                let (other, dir) = if e.from == i && direction != "in" {
                    (e.to.as_str(), "out")
                } else if e.to == i && direction != "out" {
                    (e.from.as_str(), "in")
                } else {
                    continue;
                };
                if !included.insert(&e.id) {
                    continue;
                }
                if steps.len() >= cap {
                    limited = true;
                    break;
                }
                if visited.insert(other) {
                    queue.push_back((other, d + 1));
                    if included.len() > skip {
                        nodes.push(self.brief(other))
                    }
                }
                if included.len() <= skip {
                    continue;
                }
                let mut edge = json!(e);
                edge.as_object_mut()
                    .unwrap()
                    .retain(|_, v| v != "" && v != 0);
                edge["direction"] = json!(dir);
                edge["hop"] = json!(d + 1);
                steps.push(edge)
            }
            if limited {
                break;
            }
        }
        json!({"start":self.brief(root),"nodes":nodes,"edges":steps,"limited":limited,"depth":depth})
    }
    pub fn trace_page(&self, a: &Actor, v: &V) -> Result<V> {
        let root = s(v, "id");
        let depth = num(v, "depth").clamp(1, 8);
        let kind = s(v, "kind");
        let direction = s(v, "direction");
        let graph = self.graph(a);
        let cursor = s(v, "continuation");
        let skip = if let Some(token) = v.get("continuation") {
            let (n, _) = token
                .as_str()
                .and_then(|t| t.split_once('.'))
                .ok_or("continuation")?;
            n.parse::<usize>()
                .ok()
                .filter(|n| *n > 0 && *n % 60 == 0 && *n <= graph.len())
                .ok_or("continuation")?
        } else {
            0
        };
        let mut page = self.walk_page(&graph, root, depth, 60, kind, direction, skip);
        let limited = page["limited"] == true;
        if limited || skip != 0 {
            // Authorize the graph anew, then bind the offset to this visible view and query.
            let nodes = graph
                .iter()
                .flat_map(|l| [l.from.as_str(), l.to.as_str()])
                .map(|id| (id, self.items[id].rev))
                .collect::<BTreeMap<_, _>>();
            let stamp =
                hash(&json!([a.uid, root, depth, kind, direction, graph, nodes]).to_string());
            let token = |n| format!("{n}.{}", hash(&format!("{stamp}/{n}")));
            if skip != 0 {
                need(
                    cursor == token(skip)
                        && page["edges"].as_array().is_some_and(|r| !r.is_empty()),
                    "continuation",
                )?;
            }
            if limited {
                page["continuation"] = json!(token(skip + 60));
            }
        }
        page["complete"] = json!(!limited);
        Ok(page)
    }
}
impl Catalog {
    // Preserve the difference between confirmed placement and a parent used only for grouping.
    pub fn placement(&self, edges: &[Edge], id: &str) -> Vec<V> {
        let mut todo = VecDeque::from([id]);
        let mut seen = BTreeSet::from([id]);
        let mut rows = vec![];
        while let Some(node) = todo.pop_front() {
            for e in edges {
                let target = match e.kind.as_str() {
                    "runs_on" if e.from == node => e.to.as_str(),
                    "hosts" if e.to == node => e.from.as_str(),
                    _ => continue,
                };
                if seen.contains(target)
                    || !matches!(self.items[target].data.kind.as_str(), "host" | "system")
                {
                    continue;
                }
                seen.insert(target);
                todo.push_back(target);
                rows.push(json!({"item":self.brief(target),"relation":e.kind,"from":node}));
                if rows.len() == 12 {
                    return rows;
                }
            }
        }
        rows
    }
    pub fn publications(&self, graph: &[Edge], root: &str) -> Vec<V> {
        let mut out = vec![];
        for l in graph.iter().filter(|l| l.from == root || l.to == root) {
            match l.kind.as_str(){
 "via"=>{
 let d=&self.items[&l.from].data;
 let public=d.endpoints.iter().find(|p|p.id==l.public);
 let internal=d.endpoints.iter().find(|p|p.id==l.internal);
 out.push(json!({"kind":"rule","proxy":self.brief(&l.to),"service":self.brief(&l.from),
 "public":public,"backend":internal,"rewrite":l.rewrite,"tls":l.tls,"auth":l.auth,"note":l.note,
 "source":l.source,"verified_at":l.verified_at,"edge":l.id,"placement":self.placement(graph,&l.from)}));
 },
 "exposes"=>out.push(json!({"kind":"association_only","proxy":self.brief(&l.from),"service":self.brief(&l.to),"edge":l.id})),
 _=>()
 }
        }
        out
    }
}
