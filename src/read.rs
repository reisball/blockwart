use crate::model::*;
use serde_json::{Value as V, json};
impl Catalog {
    pub fn read(&self, a: &Actor, op: &str, v: &V) -> Result<V> {
        let uid = &a.uid;
        let u = &self.users[uid];
        let i = s(v, "id");
        match op {
            "accounts" => self.accounts(a, v),
            "history" => {
                let audit = v["audit"] == true;
                if !s(v, "since").is_empty() {
                    need(
                        chrono::DateTime::parse_from_rfc3339(s(v, "since")).is_ok(),
                        "format",
                    )?;
                }
                need(!audit || self.admin(a), "forbidden")?;
                Ok(json!(self.query_events(a, v, audit)))
            }
            "trace" => self.trace(a, v),
            "snapshot" => {
                let mut items = self.visible(a);
                let idx = crate::compute::Placement::visible(self, self.links(a));
                for (id, row) in &mut items {
                    row["compute"] = self.summary_compute(&idx, id);
                }
                let edges = self.links(a);
                let mut outgoing: std::collections::BTreeMap<&str, Vec<&Edge>> =
                    std::collections::BTreeMap::new();
                for l in &edges {
                    outgoing.entry(&l.from).or_default().push(l)
                }
                let mut bases = serde_json::Map::new();
                let mut nets = serde_json::Map::new();
                for k in items.keys() {
                    let links = outgoing.get(k.as_str()).cloned().unwrap_or_default();
                    bases.insert(k.clone(), json!(hash(&json!(links).to_string())));
                    let mut node = k.as_str();
                    for _ in 0..100 {
                        let Some(r) = items.get(node) else { break };
                        let members: Vec<_> = outgoing
                            .get(node)
                            .into_iter()
                            .flatten()
                            .filter(|l| l.kind == "member_of")
                            .map(|l| &l.to)
                            .collect();
                        if !members.is_empty() {
                            nets.insert(k.clone(), json!({"source":node,"ids":members}));
                            break;
                        }
                        if !matches!(s(&r["data"], "kind"), "system" | "service") {
                            break;
                        }
                        node = s(&r["data"], "parent");
                    }
                }
                Ok(crate::cards::stamped(
                    v,
                    json!({"definitions":self.definitions,"items":items,"edges":edges,"bases":bases,"networks":nets,"me":{"name":u.name,"role":u.role,"id":uid,"admin":self.admin(a),"create":self.can_create(a),"vault":if a.session||self.admin(a){u.vault.as_str()}else{""}}}),
                ))
            }
            "export" => {
                need(self.admin(a), "forbidden")?;
                Ok(
                    json!({"format":"blockwart/1","definitions":self.definitions.values().collect::<Vec<_>>(),"items":self.items.values().filter(|r|!r.deleted).map(|r|&r.data).collect::<Vec<_>>(),"edges":self.links(a),
                    "versions":self.events.iter().filter(|e|matches!(e.action.as_str(),"create"|"update")&&self.items.get(&e.target).is_some_and(|r|!r.deleted&&e.rev<r.rev)).map(|e|&e.detail).collect::<Vec<_>>()}),
                )
            }
            "inspect" => {
                if s(v, "view") == "report" {
                    return Ok(crate::cards::stamped(v, self.report(a)));
                }
                if s(v, "view") == "graph" {
                    let edges = self.graph(a);
                    let nodes = self
                        .items
                        .keys()
                        .filter(|i| self.level(a, i) > 0)
                        .map(|i| self.brief(i))
                        .collect::<Vec<_>>();
                    return Ok(crate::cards::stamped(
                        v,
                        json!({"nodes":nodes,"edges":edges}),
                    ));
                }
                if let Some(keys) = v["ids"].as_array() {
                    need((1..=12).contains(&keys.len()), "size")?;
                    if v.get("sections").is_some() {
                        let mut rows = Vec::new();
                        for k in keys
                            .iter()
                            .filter_map(V::as_str)
                            .filter(|k| self.level(a, k) > 0)
                        {
                            let mut one = self.read(
                                a,
                                "inspect",
                                &json!({"id":k,"sections":v["sections"],"depth":v["depth"]}),
                            )?;
                            one.as_object_mut().unwrap().remove("etag");
                            rows.push(one);
                        }
                        return Ok(crate::cards::stamped(v, json!({"rows":rows})));
                    }
                    let graph = self.graph(a);
                    let rows = keys
                        .iter()
                        .filter_map(|k| k.as_str())
                        .filter(|k| self.level(a, k) > 0)
                        .map(|k| self.card(a, k, &graph))
                        .collect::<Vec<_>>();
                    return Ok(crate::cards::stamped(v, json!({"rows":rows})));
                }
                if v["schema"] == true {
                    return Ok(
                        json!({"definitions":self.definitions,"compute_types":crate::compute::TYPES,"runtime_states":crate::compute::STATES,"kinds":KINDS,"work":WORK,"can_define":self.can_define(a)}),
                    );
                }
                if self.level(a, i) == 0 {
                    return Err("missing");
                }
                if s(v, "view") == "brief" {
                    return Ok(crate::cards::stamped(v, self.card(a, i, &self.graph(a))));
                }
                if num(v, "rev") > 0 {
                    let rev = num(v, "rev");
                    let data = self
                        .history(a, i, false)
                        .into_iter()
                        .find(|r| {
                            num(r, "rev") == rev && matches!(s(r, "action"), "create" | "update")
                        })
                        .ok_or("missing")?;
                    return Ok(json!({"data":data["detail"],"rev":rev,"at":data["at"]}));
                }
                let mut row = self.visible_one(a, i).ok_or("missing")?;
                let selected = v["sections"].as_array();
                if let Some(keys) = selected {
                    for field in ["name", "kind"] {
                        if keys.iter().any(|key| key == field) {
                            row[field] = row["data"][field].clone();
                        }
                    }
                }
                let wants = |key: &str| selected.is_none_or(|keys| keys.iter().any(|k| k == key));
                if wants("links") || wants("related") {
                    let links: Vec<_> = self
                        .links(a)
                        .into_iter()
                        .filter(|l| l.from == i || l.to == i)
                        .collect();
                    let mut related = vec![];
                    for l in &links {
                        let other = if l.from == i { &l.to } else { &l.from };
                        let e = &self.items[other];
                        related.push(json!({"id":other,"kind":e.data.kind,"name":e.data.name,"status":e.data.status,"rev":e.rev}))
                    }
                    row["links"] = json!(links);
                    row["related"] = json!(related);
                }
                if wants("networks") {
                    let mut node = i;
                    row["networks"] = V::Null;
                    for _ in 0..100 {
                        if self.level(a, node) == 0 {
                            break;
                        }
                        let members = self
                            .edges
                            .values()
                            .filter(|l| {
                                l.from == node && l.kind == "member_of" && self.level(a, &l.to) > 0
                            })
                            .map(|l| &l.to)
                            .collect::<Vec<_>>();
                        if !members.is_empty() {
                            row["networks"] = json!({"source":node,"ids":members});
                            break;
                        }
                        let d = &self.items[node].data;
                        if !matches!(d.kind.as_str(), "service" | "system") {
                            break;
                        }
                        node = &d.parent;
                    }
                }
                if wants("compute") {
                    row["compute"] = self.compute_view(a, i);
                }
                if wants("base") {
                    row["base"] = json!(self.link_hash(a, i));
                }
                if wants("access") {
                    row["access"] = self.access(a, i, true);
                }
                if wants("infrastructure") {
                    row["infrastructure"] = self.infrastructure(a, i);
                }
                if wants("context") || wants("publications") || wants("placement") {
                    let graph = self.graph(a);
                    if wants("context") {
                        row["context"] =
                            self.walk(&graph, i, num(v, "depth").clamp(1, 5), 32, "", "");
                    }
                    if wants("publications") {
                        row["publications"] = json!(self.publications(&graph, i));
                    }
                    if wants("placement") {
                        row["placement"] = json!(self.placement(&graph, i));
                    }
                }
                if wants("operations") && self.items[i].data.kind == "service" {
                    row["operations"] = self.operations(i);
                }
                if let Some(keys) = v["sections"].as_array() {
                    need(
                        !keys.is_empty()
                            && keys
                                .iter()
                                .all(|k| k.as_str().is_some_and(|s| row.get(s).is_some())),
                        "field",
                    )?;
                    row.as_object_mut()
                        .unwrap()
                        .retain(|k, _| k == "rev" || keys.iter().any(|key| key == k.as_str()));
                    row["id"] = json!(i);
                }
                Ok(crate::cards::stamped(v, row))
            }
            "find" => {
                let mut rows = vec![];
                let mut ranking = std::collections::BTreeMap::new();
                let q = s(v, "q").to_lowercase();
                let idx = crate::compute::Placement::visible(self, self.links(a));
                let scope = s(v, "execution_host");
                let reachable =
                    (!scope.is_empty()).then(|| idx.below(self, scope, v["recursive"] == true));
                for (k, r) in self
                    .items
                    .keys()
                    .filter_map(|k| self.visible_one(a, k).map(|r| (k.clone(), r)))
                {
                    let d = &r["data"];
                    if reachable.as_ref().is_some_and(|set| !set.contains(&k)) {
                        continue;
                    }
                    if ["compute_type", "technology", "runtime_state"]
                        .iter()
                        .any(|key| !s(v, key).is_empty())
                    {
                        let info = self.summary_compute(&idx, &k);
                        if [
                            ("compute_type", "type"),
                            ("technology", "technology"),
                            ("runtime_state", "state"),
                        ]
                        .iter()
                        .any(|(key, field)| {
                            !s(v, key).is_empty()
                                && !s(v, key).eq_ignore_ascii_case(s(&info, field))
                        }) {
                            continue;
                        }
                    }
                    if let Some(n) = v["vlan"].as_u64() {
                        if !self.definitions.values().any(|f| {
                            f.widget == "vlans"
                                && d["fields"][&f.key].as_str().is_some_and(|x| {
                                    crate::schema::vlan_ids(x)
                                        .is_ok_and(|set| n <= 4094 && set.contains(&(n as u16)))
                                })
                        }) {
                            continue;
                        }
                    }
                    let rank = crate::context::score(&r, &q);
                    if rank == 0 || (s(v, "status").is_empty() && s(d, "status") == "archived") {
                        continue;
                    }
                    ranking.insert(k.clone(), rank);
                    if ["parent", "kind", "status"]
                        .iter()
                        .any(|key| !s(v, key).is_empty() && s(d, key) != s(v, key))
                    {
                        continue;
                    }
                    if matches!(s(v, "unit"), "endpoint" | "web")
                        || !s(v, "scheme").is_empty()
                        || !s(v, "scope").is_empty()
                        || num(v, "port") > 0
                    {
                        for ep in &self.items[&k].data.endpoints {
                            let Ok(url) = reqwest::Url::parse(&ep.uri) else {
                                continue;
                            };
                            if s(v, "unit") == "web"
                                && (!matches!(url.scheme(), "http" | "https")
                                    || s(d, "kind") != "service")
                            {
                                continue;
                            }
                            if (match s(v, "scope") {
                                "" => false,
                                "intranet" => {
                                    !matches!(ep.scope.as_str(), "lan" | "internal" | "local")
                                }
                                x => ep.scope != x,
                            }) || (!s(v, "scheme").is_empty() && s(v, "scheme") != url.scheme())
                                || (num(v, "port") > 0
                                    && num(v, "port")
                                        != url.port_or_known_default().unwrap_or(0) as u64)
                            {
                                continue;
                            }
                            rows.push(json!({"id":k,"name":d["name"],"endpoint":ep,"rev":r["rev"]}))
                        }
                    } else {
                        rows.push(json!({"id":k,"name":d["name"],"kind":d["kind"],"status":d["status"],"rev":r["rev"]}))
                    }
                }
                rows.sort_by(|x, y| {
                    ranking[s(y, "id")].cmp(&ranking[s(x, "id")]).then_with(|| {
                        s(x, "name")
                            .to_lowercase()
                            .cmp(&s(y, "name").to_lowercase())
                    })
                });
                let count = rows.len();
                let offset = num(v, "offset") as usize;
                let compact = v["compact"] == true
                    || (v["compact"].is_null() && !q.is_empty() && v["context"] != true);
                let limit = if num(v, "limit") == 0 {
                    if compact { 3 } else { 50 }
                } else {
                    num(v, "limit").min(200) as usize
                };
                let mut page: Vec<_> = rows.into_iter().skip(offset).take(limit).collect();
                if v["names_only"] != true
                    && (!q.is_empty()
                        || v["context"] == true
                        || compact
                        || page.iter().any(|r| r.get("endpoint").is_some()))
                {
                    let graph = self.graph(a);
                    for row in &mut page {
                        let key = s(row, "id").to_owned();
                        if !row["endpoint"].is_null() {
                            row["summary"] = json!(self.items[&key].data.fields.get("summary"));
                            row["placement"] = json!(self.placement(&graph, &key));
                            let ep = s(&row["endpoint"], "id");
                            row["publications"] = json!(
                                self.publications(&graph, &key)
                                    .into_iter()
                                    .filter(|l| s(&l["public"], "id") == ep
                                        || s(&l["backend"], "id") == ep)
                                    .collect::<Vec<_>>()
                            );
                        } else {
                            if compact {
                                *row = self.card(a, &key, &graph);
                                continue;
                            }
                            row["context"] = self.walk(&graph, &key, 1, 6, "", "");
                            row["access"] = self.access(a, &key, false);
                            row["sync"] = self.provider_facts(a, &key);
                            row["infrastructure"] = self.infrastructure(a, &key);
                            row["placement"] = json!(self.placement(&graph, &key));
                            if self.items[&key].data.kind == "service" {
                                row["operations"] = self.operations(&key);
                            }
                        }
                    }
                }
                if v["names_only"] != true {
                    for row in &mut page {
                        let info = self.summary_compute(&idx, s(row, "id"));
                        if !info.is_null() {
                            row["compute"] = info;
                        }
                    }
                }
                Ok(crate::cards::stamped(
                    v,
                    json!({"count":count,"rows":page,"ambiguous":count>1,"next":if offset.saturating_add(limit)<count{json!(offset+limit)}else{V::Null}}),
                ))
            }
            _ => Err("unknown"),
        }
    }
}
