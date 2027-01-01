//! Small, permission-filtered projections. Never build a full project to get an index.
use super::*;
use std::collections::BTreeSet;
const SECTIONS: &[&str] = &[
    "brief",
    "tasks",
    "questions",
    "next_steps",
    "completed",
    "blockers",
    "decisions",
    "infrastructure",
    "services",
    "goals",
    "findings",
    "references",
    "source_code",
    "other",
    "reports",
];
fn page(rows: Vec<V>, scope: V, limit: u64, cursor: &V) -> Result<V> {
    let limit = if limit == 0 { 10 } else { limit as usize };
    need((1..=50).contains(&limit), "limit")?;
    let count = rows.len();
    let stamp = hash(&json!([scope, rows]).to_string());
    let token = |n: usize| format!("{n}.{}", hash(&format!("{stamp}/{n}")));
    let offset = if cursor.is_null() {
        0
    } else {
        let text = cursor.as_str().ok_or("continuation")?;
        text.split_once('.')
            .and_then(|(n, _)| n.parse::<usize>().ok())
            .filter(|n| *n > 0 && *n < count && token(*n) == text)
            .ok_or("continuation")?
    };
    let next = offset + limit;
    Ok(
        json!({"count":count,"rows":rows.into_iter().skip(offset).take(limit).collect::<Vec<_>>(),"continuation":(next<count).then(||token(next))}),
    )
}
fn compact(row: &Entry) -> V {
    let d = &row.data;
    json!({"id":d.id,"rev":row.rev,"kind":d.kind,"name":d.name,"status":d.status})
}
fn classify(d: &Data) -> &'static str {
    match d.kind.as_str() {
        "task" | "question" | "next_step" | "blocker" if work::closed(d) => "completed",
        "task" => "tasks",
        "question" => "questions",
        "next_step" => "next_steps",
        "decision" => "decisions",
        "blocker" => "blockers",
        "requirement" => "goals",
        "repository" => "source_code",
        "issue" | "article" => "references",
        "research" | "experiment" | "finding" | "evidence" | "page" => "findings",
        _ => "other",
    }
}
pub fn validate(v: &V) -> Result<()> {
    if v.get("project_sections").is_some() || v.get("neighbors").is_some() {
        need(
            v.get("view").is_none()
                && v.get("report_id").is_none()
                && v.get("rev").is_none()
                && v["schema"] != true,
            "selection",
        )?;
    }
    if let Some(keys) = v.get("project_sections") {
        need(
            v.get("project_limit")
                .is_none_or(|n| n.as_u64().is_some_and(|v| (1..=50).contains(&v))),
            "project_sections",
        )?;
        let keys = keys.as_array().ok_or("project_sections")?;
        need(
            !keys.is_empty()
                && keys.len() <= SECTIONS.len()
                && keys
                    .iter()
                    .all(|k| k.as_str().is_some_and(|s| SECTIONS.contains(&s)))
                && keys
                    .iter()
                    .filter_map(V::as_str)
                    .collect::<BTreeSet<_>>()
                    .len()
                    == keys.len()
                && v["sections"]
                    .as_array()
                    .is_some_and(|s| s.iter().any(|k| k == "project")),
            "project_sections",
        )?;
        if let Some(cursors) = v.get("project_cursors") {
            need(
                cursors.as_object().is_some_and(|m| {
                    m.iter().all(|(id, by_key)| {
                        (id == s(v, "id")
                            || v["ids"]
                                .as_array()
                                .is_some_and(|ks| ks.iter().any(|k| k == id)))
                            && by_key.as_object().is_some_and(|o| {
                                o.iter().all(|(k, token)| {
                                    keys.iter().any(|f| f == k) && token.is_string()
                                })
                            })
                    })
                }),
                "continuation",
            )?;
        }
    } else {
        need(
            v.get("project_limit").is_none() && v.get("project_cursors").is_none(),
            "project_sections",
        )?
    }
    if v.get("neighbors").is_some() {
        need(
            v["sections"]
                .as_array()
                .is_some_and(|keys| keys.iter().any(|k| k == "neighbors")),
            "neighbors",
        )?;
    }
    Ok(())
}
impl Catalog {
    pub fn project_index(&self, a: &Actor, i: &str, v: &V) -> Result<V> {
        let keys = v["project_sections"].as_array().ok_or("project_sections")?;
        let mut parts: Map<&str, Vec<V>> = keys
            .iter()
            .filter_map(V::as_str)
            .map(|k| (k, vec![]))
            .collect();
        let root = &self.items[i];
        if let Some(items) = parts.get_mut("brief") {
            let mut item = compact(root);
            let summary = root.data.fields.get("summary").map_or("", String::as_str);
            item["summary"] = json!(summary.chars().take(500).collect::<String>());
            if summary.chars().count() > 500 {
                item["truncated"] = json!(true);
            }
            items.push(item);
        }
        if let Some(items) = parts.get_mut("reports") {
            *items = self.report_list(a, i);
        }
        for row in self.items.values() {
            let d = &row.data;
            if d.parent != i {
                continue;
            }
            let Some(items) = parts.get_mut(classify(d)) else {
                continue;
            };
            if self.level(a, &d.id) == 0 {
                continue;
            }
            let mut summary = compact(row);
            if ["assignee_ref", "waiting_on_ref", "work_priority"]
                .iter()
                .any(|k| d.fields.contains_key(*k))
            {
                summary["responsibility"] = work::responsibility(d);
            }
            items.push(summary);
        }
        for link in &root.data.urls {
            let value = json!(link);
            let part = if matches!(s(&value, "kind"), "github" | "gitea" | "repository") {
                "source_code"
            } else {
                "references"
            };
            if let Some(items) = parts.get_mut(part) {
                items.push(value);
            }
        }
        if ["services", "infrastructure", "references", "source_code"]
            .iter()
            .any(|k| parts.contains_key(k))
        {
            for edge in self.links(a) {
                let Some((id, direction)) = other(edge, i) else {
                    continue;
                };
                let row = &self.items[id];
                let key = match row.data.kind.as_str() {
                    "service" => "services",
                    "host" | "system" | "device" | "network" | "site" | "interface" | "uplink" => {
                        "infrastructure"
                    }
                    "repository" => "source_code",
                    _ => "references",
                };
                if let Some(items) = parts.get_mut(key) {
                    let mut entry = compact(row);
                    entry["link"] = json!(edge.id);
                    entry["direction"] = json!(direction);
                    entry["relation"] = json!(edge.kind);
                    items.push(entry)
                }
            }
        }
        let mut result = json!({});
        for (k, items) in parts {
            result[k] = page(
                items,
                json!([a.uid, i, k]),
                num(v, "project_limit"),
                &v["project_cursors"][i][k],
            )?;
        }
        Ok(result)
    }
    pub fn direct_neighbors(&self, a: &Actor, i: &str, query: &V) -> Result<V> {
        let mut filter = query.clone();
        let obj = filter.as_object_mut().ok_or("neighbors")?;
        let cursor = obj.remove("continuation").unwrap_or(V::Null);
        let limit = obj.remove("limit").map_or(Ok(0), |n| {
            n.as_u64()
                .filter(|v| (1..=50).contains(v))
                .ok_or("neighbors")
        })?;
        let dir = s(&filter, "direction");
        need(
            matches!(dir, "" | "in" | "out" | "both")
                && filter.as_object().unwrap().iter().all(|(k, v)| {
                    if k == "direction" {
                        v.is_string()
                    } else {
                        matches!(
                            k.as_str(),
                            "relations" | "kinds" | "compute_types" | "statuses"
                        ) && v.as_array().is_some_and(|l| {
                            (1..=32).contains(&l.len()) && l.iter().all(|n| n.is_string())
                        })
                    }
                }),
            "neighbors",
        )?;
        let fits = |key: &str, value: &str| {
            filter[key]
                .as_array()
                .is_none_or(|arr| arr.iter().any(|n| n == value))
        };
        let mut rows = vec![];
        for e in self.links(a) {
            let Some((id, direction)) = other(e, i) else {
                continue;
            };
            let row = &self.items[id];
            let d = &row.data;
            if (!matches!(dir, "" | "both") && dir != direction)
                || !fits("relations", &e.kind)
                || !fits("kinds", &d.kind)
                || !fits("compute_types", d.class())
                || !fits("statuses", &d.status)
            {
                continue;
            }
            let mut out = compact(row);
            out["compute_type"] = json!(d.class());
            out["relation"] = json!(e.kind);
            out["direction"] = json!(direction);
            out["link"] = json!(e.id);
            rows.push(out);
        }
        page(rows, json!([a.uid, i, filter]), limit, &cursor)
    }
    pub fn relationship_summaries(&self, a: &Actor, rows: &mut [V]) {
        let mut index: Map<&str, (BTreeSet<&str>, BTreeSet<&str>)> = Map::new();
        let keys: Vec<_> = rows.iter().map(|r| s(r, "id").to_owned()).collect();
        for id in &keys {
            index.insert(id, Default::default());
        }
        for e in self.links(a) {
            for (here, id) in [(&e.from, &e.to), (&e.to, &e.from)] {
                let Some((projects, runbooks)) = index.get_mut(here.as_str()) else {
                    continue;
                };
                let d = &self.items[id].data;
                if d.kind == "project" {
                    projects.insert(id);
                }
                if d.kind == "runbook"
                    && e.from == *id
                    && matches!(e.kind.as_str(), "operations_runbook_for" | "applies_to")
                {
                    runbooks.insert(id);
                }
            }
        }
        for (row, key) in rows.iter_mut().zip(keys.iter()) {
            let (projects, runbooks) = &index[key.as_str()];
            let mut states = Map::new();
            let mut active = vec![];
            let mut open = 0;
            for id in projects {
                let entry = &self.items[*id];
                let status = entry.data.status.as_str();
                if projects::STATES.contains(&status) {
                    *states.entry(status).or_insert(0) += 1;
                    if matches!(status, "idea" | "planned" | "active" | "paused") {
                        open += 1;
                        if active.len() < 3 {
                            active.push(compact(entry));
                        }
                    }
                }
            }
            row["relationships"] = json!({"project_states":states,"open_projects":open,"projects":active,
                "assigned_runbooks":runbooks.len(),"runbooks":runbooks.iter().take(3).map(|id|compact(&self.items[*id])).collect::<Vec<_>>()});
        }
    }
}
fn other<'a>(edge: &'a Edge, i: &str) -> Option<(&'a str, &'static str)> {
    if edge.from == i {
        Some((&edge.to, "out"))
    } else if edge.to == i {
        Some((&edge.from, "in"))
    } else {
        None
    }
}
