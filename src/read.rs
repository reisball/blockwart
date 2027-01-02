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
                if v["project_feed"] == true {
                    need(
                        v.as_object().is_some_and(|o| {
                            o.keys().all(|k| {
                                matches!(
                                    k.as_str(),
                                    "project_feed"
                                        | "id"
                                        | "checkpoint"
                                        | "through"
                                        | "limit"
                                        | "compact"
                                        | "key"
                                )
                            })
                        }),
                        "work_filter",
                    )?;
                    return self.project_feed(a, i, v, false);
                }
                need(
                    v.get("checkpoint").is_none() && v.get("through").is_none(),
                    "work_filter",
                )?;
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
                let mut contacts = self.responsibilities(a, &idx);
                for (id, row) in &mut items {
                    if let Some(person) = contacts.remove(id) {
                        row["responsible"] = person;
                    }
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
                    let members: Vec<_> = links
                        .iter()
                        .filter(|l| l.kind == "member_of")
                        .map(|l| &l.to)
                        .collect();
                    if !members.is_empty() {
                        nets.insert(k.clone(), json!({"source":k,"ids":members}));
                    }
                }
                Ok(crate::cards::stamped(
                    v,
                    json!({"definitions":self.definitions,"work_schema":crate::work::schema(),"items":items,"edges":edges,"bases":bases,"networks":nets,"me":{"name":u.name,"role":u.role,"id":uid,"admin":self.admin(a),"create":self.can_create(a),"vault":if a.session||self.admin(a){u.vault.as_str()}else{""}}}),
                ))
            }
            "export" => {
                need(self.admin(a), "forbidden")?;
                Ok(
                    json!({"format":"blockwart/1","reports":self.reports.values().collect::<Vec<_>>(),"definitions":self.definitions.values().collect::<Vec<_>>(),"items":self.items.values().filter(|r|!r.deleted).map(|r|&r.data).collect::<Vec<_>>(),"edges":self.links(a),
                    "versions":self.events.iter().filter(|e|matches!(e.action.as_str(),"create"|"update")&&self.items.get(&e.target).is_some_and(|r|!r.deleted&&e.rev<r.rev)).map(|e|&e.detail).collect::<Vec<_>>()}),
                )
            }
            "inspect" => {
                crate::project_reads::validate(v)?;
                if let Some(rid) = v.get("report_id") {
                    return self.report_download(a, i, rid.as_str().ok_or("format")?);
                }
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
                            let mut request = v.clone();
                            request.as_object_mut().unwrap().remove("ids");
                            request.as_object_mut().unwrap().remove("if_none_match");
                            request["id"] = json!(k);
                            if let Some(cursors) = request
                                .get_mut("project_cursors")
                                .and_then(V::as_object_mut)
                            {
                                cursors.retain(|name, _| name == k);
                            }
                            let mut one = self.read(a, "inspect", &request)?;
                            one.as_object_mut().unwrap().remove("etag");
                            rows.push(one);
                        }
                        return Ok(crate::cards::stamped(v, json!({"rows":rows})));
                    }
                    let graph = self.graph(a);
                    let contacts = self.responsibilities(
                        a,
                        &crate::compute::Placement::visible(self, self.links(a)),
                    );
                    let rows = keys
                        .iter()
                        .filter_map(|k| k.as_str())
                        .filter(|k| self.level(a, k) > 0)
                        .map(|k| {
                            let mut card = self.card(a, k, &graph);
                            if let Some(person) = contacts.get(k) {
                                card["responsible"] = person.clone();
                            }
                            card
                        })
                        .collect::<Vec<_>>();
                    return Ok(crate::cards::stamped(v, json!({"rows":rows})));
                }
                if v["schema"] == true {
                    return Ok(
                        json!({"definitions":self.definitions,"project_states":crate::projects::STATES,"work_schema":crate::work::schema(),"interface_types":crate::interfaces::TYPES,"compute_types":crate::compute::TYPES,"runtime_states":crate::compute::STATES,"kinds":KINDS,"work":WORK,"can_define":self.can_define(a)}),
                    );
                }
                if self.level(a, i) == 0 {
                    return Err("missing");
                }
                if s(v, "view") == "brief" {
                    let mut card = self.card(a, i, &self.graph(a));
                    if let Some(person) = self
                        .responsibilities(
                            a,
                            &crate::compute::Placement::visible(self, self.links(a)),
                        )
                        .remove(i)
                    {
                        card["responsible"] = person;
                    }
                    return Ok(crate::cards::stamped(v, card));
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
                if wants("responsible") {
                    let person = self
                        .responsibilities(
                            a,
                            &crate::compute::Placement::visible(self, self.links(a)),
                        )
                        .remove(i);
                    if selected.is_some() || person.is_some() {
                        row["responsible"] = json!(person);
                    }
                }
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
                    let members: Vec<_> = self
                        .links(a)
                        .into_iter()
                        .filter(|l| l.from == i && l.kind == "member_of")
                        .map(|l| &l.to)
                        .collect();
                    row["networks"] = if members.is_empty() {
                        V::Null
                    } else {
                        json!({"source":i,"ids":members})
                    };
                }
                if wants("skill") && self.items[i].data.kind == "runbook" {
                    row["skill"] = self.skill(a, i);
                }
                if wants("project") && self.items[i].data.kind == "project" {
                    row["project"] = if v.get("project_sections").is_some() {
                        self.project_index(a, i, v)?
                    } else {
                        self.project_view(a, i)
                    };
                }
                if selected.is_some() && wants("checkpoint") {
                    row["checkpoint"] = self.project_feed(a, i, &json!({}), true)?;
                }
                if selected.is_some() && wants("neighbors") {
                    row["neighbors"] =
                        self.direct_neighbors(a, i, v.get("neighbors").unwrap_or(&json!({})))?;
                }
                if wants("reports") {
                    row["reports"] = json!(self.report_list(a, i));
                }
                if wants("topology") {
                    row["topology"] = self.topology(a, i);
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
                let work = crate::work::Filter::read(a, v)?;
                let summaries = v["relationships"] == true;
                if summaries || work.is_some() {
                    need(
                        matches!(s(v, "unit"), "" | "object")
                            && ["scheme", "endpoint_type", "scope"]
                                .iter()
                                .all(|k| s(v, k).is_empty())
                            && num(v, "port") == 0
                            && (work.is_none()
                                || (!summaries
                                    && v.get("select").is_none()
                                    && v["names_only"] != true
                                    && v["context"] != true)),
                        "selection",
                    )?;
                }
                let mut ranking = std::collections::BTreeMap::new();
                let q = s(v, "q").to_lowercase();
                let exact = if let Some(raw) = v.get("exact_name") {
                    let value = raw
                        .as_str()
                        .map(str::trim)
                        .filter(|x| !x.is_empty() && x.len() <= 240)
                        .ok_or("exact_name")?;
                    Some(value.to_lowercase())
                } else {
                    None
                };
                let selected = if let Some(fields) = v.get("select") {
                    let fields = fields.as_array().ok_or("selection")?;
                    let allowed = [
                        "id",
                        "name",
                        "kind",
                        "rev",
                        "status",
                        "compute_type",
                        "technology",
                        "runtime_state",
                        "external_id",
                        "responsible",
                        "address",
                        "version",
                    ];
                    need(
                        !fields.is_empty()
                            && fields.len() <= allowed.len()
                            && fields
                                .iter()
                                .all(|f| f.as_str().is_some_and(|k| allowed.contains(&k)))
                            && fields
                                .iter()
                                .filter_map(V::as_str)
                                .collect::<std::collections::BTreeSet<_>>()
                                .len()
                                == fields.len()
                            && ["compact", "context", "names_only"]
                                .iter()
                                .all(|k| v[*k] != true)
                            && matches!(s(v, "unit"), "" | "object")
                            && ["scheme", "scope", "endpoint_type"]
                                .iter()
                                .all(|k| s(v, k).is_empty())
                            && num(v, "port") == 0,
                        "selection",
                    )?;
                    Some(fields)
                } else {
                    None
                };
                if summaries && selected.is_some_and(|sel| !sel.iter().any(|k| k == "id")) {
                    return Err("selection");
                }
                let idx = crate::compute::Placement::visible(self, self.links(a));
                let contacts = self.responsibilities(a, &idx);
                let responsible = match v.get("responsible") {
                    Some(raw) => raw
                        .as_str()
                        .map(str::trim)
                        .filter(|s| !s.is_empty())
                        .ok_or("responsible")?
                        .to_lowercase(),
                    None => String::new(),
                };
                let scope = s(v, "execution_host");
                let reachable =
                    (!scope.is_empty()).then(|| idx.below(self, scope, v["recursive"] == true));
                for (k, mut r) in self
                    .items
                    .keys()
                    .filter_map(|k| self.visible_one(a, k).map(|r| (k.clone(), r)))
                {
                    if work.as_ref().is_some_and(|f| !f.matches(self, a, &k)) {
                        continue;
                    }
                    if let Some(person) = contacts.get(&k) {
                        r["responsible"] = person.clone();
                    }
                    if !responsible.is_empty() {
                        let p = &r["responsible"];
                        let matches = if responsible == "me" {
                            s(p, "id") == uid
                        } else {
                            s(p, "id") == responsible || s(p, "name").to_lowercase() == responsible
                        };
                        if !matches {
                            continue;
                        }
                    }
                    let d = &r["data"];
                    if exact
                        .as_ref()
                        .is_some_and(|x| s(d, "name").trim().to_lowercase() != *x)
                    {
                        continue;
                    }
                    if !s(v, "tag").is_empty()
                        && !self.items[&k]
                            .data
                            .tags
                            .iter()
                            .any(|tag| tag.eq_ignore_ascii_case(s(v, "tag")))
                    {
                        continue;
                    }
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
                        let nic = &d["nic"];
                        let observed =
                            r["sync"]["config"]["interfaces"]
                                .as_array()
                                .is_some_and(|nics| {
                                    nics.iter().any(|nic| {
                                        nic["vlan"].as_u64() == Some(n)
                                            || nic["trunks"].as_str().is_some_and(|x| {
                                                crate::schema::vlan_ids(&x.replace(';', ","))
                                                    .is_ok_and(|set| {
                                                        n <= 4094 && set.contains(&(n as u16))
                                                    })
                                            })
                                    })
                                });
                        if !observed
                            && nic["untagged"].as_u64() != Some(n)
                            && nic["pvid"].as_u64() != Some(n)
                            && !nic["tagged"].as_str().is_some_and(|x| {
                                crate::schema::vlan_ids(x)
                                    .is_ok_and(|set| n <= 4094 && set.contains(&(n as u16)))
                            })
                            && !self.definitions.values().any(|f| {
                                f.widget == "vlans"
                                    && d["fields"][&f.key].as_str().is_some_and(|x| {
                                        crate::schema::vlan_ids(x)
                                            .is_ok_and(|set| n <= 4094 && set.contains(&(n as u16)))
                                    })
                            })
                        {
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
                        || !s(v, "endpoint_type").is_empty()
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
                                "intranet" => !matches!(
                                    ep.scope.as_str(),
                                    "lan" | "internal" | "local" | "vpn"
                                ),
                                x => ep.scope != x,
                            }) || (!s(v, "scheme").is_empty()
                                && !s(v, "scheme").eq_ignore_ascii_case(url.scheme()))
                                || (!s(v, "endpoint_type").is_empty()
                                    && !ep
                                        .access_type(&url)
                                        .eq_ignore_ascii_case(s(v, "endpoint_type")))
                                || (num(v, "port") > 0
                                    && num(v, "port") != Endpoint::port(&url).unwrap_or(0) as u64)
                            {
                                continue;
                            }
                            rows.push(json!({"id":k,"name":d["name"],"endpoint":ep,"endpoint_type":ep.access_type(&url),"protocol":url.scheme(),"port":Endpoint::port(&url),"rev":r["rev"]}))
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
                if work.is_some() {
                    for row in &mut page {
                        let d = &self.items[s(row, "id")].data;
                        row["project_id"] = json!(d.parent);
                        row["project_status"] = json!(self.items[&d.parent].data.status);
                        row["responsibility"] = crate::work::responsibility(d);
                    }
                } else if let Some(fields) = selected {
                    for row in &mut page {
                        let i = s(row, "id");
                        let d = &self.items[i].data;
                        let info = self.summary_compute(&idx, i);
                        let mut out = json!({});
                        for field in fields.iter().filter_map(V::as_str) {
                            out[field] = match field {
                                "compute_type" => info["type"].clone(),
                                "technology" => info["technology"].clone(),
                                "runtime_state" => info["state"].clone(),
                                "responsible" => json!(contacts.get(i)),
                                "external_id" => self.provider_facts(a, i)["external_id"].clone(),
                                "address" | "version" => json!(d.fields.get(field)),
                                _ => row[field].clone(),
                            }
                        }
                        *row = out;
                    }
                } else if v["names_only"] != true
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
                if work.is_none() && selected.is_none() && v["names_only"] != true {
                    for row in &mut page {
                        if let Some(person) = contacts.get(s(row, "id")) {
                            row["responsible"] = person.clone();
                        }
                        let info = self.summary_compute(&idx, s(row, "id"));
                        if !info.is_null() {
                            row["compute"] = info;
                        }
                    }
                }
                if summaries {
                    self.relationship_summaries(a, &mut page);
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
