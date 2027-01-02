use super::*;
use std::collections::BTreeSet;

pub fn changes(old: Option<&Data>, new: &Data) -> Map<String, V> {
    let mut out = Map::new();
    let Some(old) = old else { return out };
    let (a, b) = (json!(old), json!(new));
    // Parent IDs are access-dependent. Never include a hidden parent in a diff.
    for field in [
        "name",
        "responsible_id",
        "status",
        "text",
        "endpoints",
        "tags",
        "compute",
        "nic",
        "urls",
    ] {
        if a[field] != b[field] {
            out.insert(field.into(), json!({"before":a[field],"after":b[field]}));
        }
    }
    for k in old
        .fields
        .keys()
        .chain(new.fields.keys())
        .collect::<BTreeSet<_>>()
    {
        if old.fields.get(k) != new.fields.get(k) {
            out.insert(
                format!("fields.{k}"),
                json!({"before":old.fields.get(k),"after":new.fields.get(k)}),
            );
        }
    }
    out
}
impl Catalog {
    pub fn save_preview(&self, next: &Catalog, a: &Actor, i: &str) -> V {
        let old = self.items.get(i);
        let row = &next.items[i];
        let base = old.map_or(0, |r| r.rev);
        let mut delta = changes(
            Some(&old.map(|r| r.data.clone()).unwrap_or_default()),
            &row.data,
        );
        if old.is_none() {
            delta.insert("kind".into(), json!({"before":null,"after":row.data.kind}));
        }
        let mut fields = Map::new();
        let mut budget = 8192usize;
        let mut omitted = 0;
        for (path, mut change) in delta {
            let size = change.to_string().len() + path.len() + 32;
            if size > budget || fields.len() >= 64 {
                omitted += 1;
                continue;
            }
            budget -= size;
            change["operation"] = json!(if change["after"].is_null() {
                "remove"
            } else if base == 0 || change["before"].is_null() {
                "add"
            } else {
                "change"
            });
            fields.insert(path, change);
        }
        let mut effects = vec![];
        if let Some(e) = next.events[self.events.len()..]
            .iter()
            .find(|e| e.target == i && e.action == "update")
        {
            for (field, change) in &e.changes {
                if let Some(mode) = change.get("sync") {
                    effects.push(json!({"field":field,"sync":mode}));
                }
            }
        }
        for key in ["monitor", "release_url"] {
            let plan = |c: &Catalog| c.schedules.get(i).is_some_and(|p| p.contains_key(key));
            if plan(self) && !plan(next) {
                effects.push(json!({"reset_schedule":key}));
            }
            if self.observations.get(i).and_then(|v| v.get(key)).is_some()
                && next.observations.get(i).and_then(|v| v.get(key)).is_none()
            {
                effects.push(json!({"clear_observation":key}));
            }
        }
        if self.link_hash(a, i) != next.link_hash(a, i) {
            effects.push(json!({"links_changed":true}))
        }
        if old
            .is_some_and(|r| r.data.parent != row.data.parent && self.level(a, &r.data.parent) > 0)
        {
            effects.push(json!({"parent_changed":true}))
        }
        if self.report_list(a, i) != next.report_list(a, i) {
            effects.push(json!({"attachments_changed":true}))
        }
        json!({"operation":if base==0{"create"}else{"update"},"base_rev":base,"proposed_rev":row.rev,"committed":false,"id_persisted":base!=0,"changes":fields,"omitted":omitted,"effects":effects})
    }

    pub fn event_name<'a>(&'a self, e: &'a Event) -> &'a str {
        if !e.actor_name.is_empty() {
            &e.actor_name
        } else {
            self.users
                .get(&e.actor)
                .map(|u| u.name.as_str())
                .unwrap_or("system")
        }
    }
    pub fn query_events(&self, a: &Actor, v: &V, audit: bool) -> Vec<V> {
        let q = s(v, "q").to_lowercase();
        let since = chrono::DateTime::parse_from_rfc3339(s(v, "since")).ok();
        let field = s(v, "field");
        let actor = s(v, "actor").to_lowercase();
        let take = match num(v, "limit") {
            0 => usize::MAX,
            n => n.min(500) as usize,
        };
        self.history(a, s(v, "id"), audit)
            .into_iter()
            .filter(|e| {
                if let Some(start) = since
                    && chrono::DateTime::parse_from_rfc3339(s(e, "at")).is_ok_and(|at| at <= start)
                {
                    return false;
                }
                let ok = field.is_empty()
                    || e["changes"].get(field).is_some()
                    || e["changes"].get(format!("fields.{field}")).is_some();
                let name = self
                    .items
                    .get(s(e, "target"))
                    .map(|r| r.data.name.as_str())
                    .unwrap_or_default();
                ok && (actor.is_empty()
                    || s(e, "actor").to_lowercase().contains(&actor)
                    || s(e, "actor_id") == actor)
                    && (s(v, "action").is_empty() || s(v, "action") == s(e, "action"))
                    && (q.is_empty() || format!("{} {}", name, e).to_lowercase().contains(&q))
            })
            .skip(num(v, "offset") as usize)
            .take(take)
            .map(|mut e| {
                if v["compact"] == true {
                    if let Some(item) = self.items.get(s(&e, "target")) {
                        e["name"] = json!(item.data.name);
                    }
                    if matches!(s(&e, "action"), "link" | "unlink") {
                        e["relation"] = e["detail"]["kind"].clone();
                        e["to"] = e["detail"]["to"].clone();
                    }
                    if e["action"] == "comment" {
                        e["text"] = json!(
                            s(&e["detail"], "text")
                                .chars()
                                .take(180)
                                .collect::<String>()
                        );
                    }
                    if !field.is_empty() {
                        e["changes"]
                            .as_object_mut()
                            .unwrap()
                            .retain(|k, _| k == field || k == &format!("fields.{field}"));
                    }
                    if e["action"] == "probe" {
                        e["probe"] = e["detail"].clone();
                    }
                    // Bound large text diffs in compact history. Full values stay
                    // available with compact=false or by inspecting the revision.
                    let mut shortened = false;
                    if let Some(changes) = e["changes"].as_object_mut() {
                        for diff in changes.values_mut() {
                            for key in ["before", "after"] {
                                if let Some(text) =
                                    diff[key].as_str().filter(|s| s.chars().nth(180).is_some())
                                {
                                    diff[key] = json!(format!(
                                        "{}…",
                                        text.chars().take(180).collect::<String>()
                                    ));
                                    shortened = true;
                                }
                            }
                        }
                    }
                    if shortened {
                        e["truncated"] = json!(true);
                    }
                    if let Some(label) = e["access"].get("label").cloned() {
                        e["via"] = label;
                    }
                    e.as_object_mut().unwrap().retain(|k, x| {
                        !matches!(k.as_str(), "detail" | "actor_name" | "access")
                            && x != false
                            && x != 0
                            && !x.as_object().is_some_and(|x| x.is_empty())
                    });
                }
                e
            })
            .collect()
    }
    pub fn operations(&self, i: &str) -> V {
        let d = &self.items[i].data;
        let endpoints=d.endpoints.iter().filter_map(|ep|{
            let url=reqwest::Url::parse(&ep.uri).ok()?;
            Some(json!({"id":ep.id,"uri":ep.uri,"scope":ep.scope,"kind":ep.access_type(&url),"port":Endpoint::port(&url),"protocol":url.scheme()}))
        }).collect::<Vec<_>>();
        let mut recent = V::Null;
        let mut version = V::Null;
        for e in self.events.iter().rev().filter(|e| {
            e.target == i && matches!(e.action.as_str(), "update" | "create" | "comment")
        }) {
            let mut item = json!({"at":e.at,"actor":self.event_name(e),"actor_id":e.actor,"access":e.access,"rev":e.rev,"action":e.action,"imported":e.imported});
            if recent.is_null() {
                item["fields"] = json!(e.changes.keys().collect::<Vec<_>>());
                recent = item.clone();
            }
            if let Some(delta) = e.changes.get("fields.version") {
                item["change"] = delta.clone();
                version = item;
                break;
            }
        }
        let installed = d.fields.get("version");
        let observed = self.observations.get(i);
        let tag = observed.and_then(|o| o["release_url"]["version"].as_str());
        let comparison = match (installed, tag) {
            (Some(current), Some(latest)) if !current.is_empty() => {
                if current.strip_prefix('v').unwrap_or(current)
                    == latest.strip_prefix('v').unwrap_or(latest)
                {
                    "equal"
                } else {
                    "different"
                }
            }
            _ => "unknown",
        };
        json!({"endpoints":endpoints,"installed":installed,"repository":d.fields.get("repository"),"latest_tag":tag,"comparison":comparison,"observations":observed,"checks":self.checks(i),"last_edit":recent,"last_version_change":version})
    }
}
