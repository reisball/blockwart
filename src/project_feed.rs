//! Actor-scoped checkpoints over the ordered visible projection. No global audit offsets.
use super::*;
use std::collections::BTreeSet;

fn short(text: &str) -> String {
    text.chars().take(180).collect()
}
impl Catalog {
    pub fn project_feed(&self, a: &Actor, id: &str, q: &V, marker_only: bool) -> Result<V> {
        need(
            self.level(a, id) > 0 && self.items[id].data.kind == "project",
            "missing",
        )?;
        let limit = match q.get("limit") {
            Some(n) => n
                .as_u64()
                .filter(|n| (1..=100).contains(n))
                .ok_or("limit")? as usize,
            None => 10,
        };
        let check = |k: &str| {
            q.get(k)
                .map(|v| {
                    v.as_str()
                        .filter(|s| s.len() == 64)
                        .ok_or("refresh_required")
                })
                .transpose()
        };
        let after = check("checkpoint")?;
        let through = check("through")?;
        need(through.is_none() || after.is_some(), "refresh_required")?;
        let current: BTreeSet<_> = self
            .items
            .iter()
            .filter(|(k, r)| {
                r.data.parent == id && WORK.contains(&r.data.kind.as_str()) && self.level(a, k) > 0
            })
            .map(|(k, _)| k.as_str())
            .collect();
        let mut members = BTreeSet::from([id]);
        let mut cursor = hash(&json!(["project-feed-v1", a.uid, id]).to_string());
        let mut started = after.is_none_or(|s| s == cursor);
        let mut stop = through.is_some_and(|s| s == cursor);
        let mut rows = vec![];
        let mut checkpoint = cursor.clone();
        let mut more = false;
        for e in &self.events {
            if stop {
                break;
            }
            let i = e.target.as_str();
            let action = e.action.as_str();
            if matches!(action, "create" | "update") && current.contains(i) {
                if s(&e.detail, "parent") == id {
                    members.insert(i);
                } else {
                    members.remove(i);
                }
            }
            let link = matches!(action, "link" | "unlink");
            let to = s(&e.detail, "to");
            if link {
                if (!members.contains(i) && !members.contains(to))
                    || self.level(a, i) == 0
                    || self.level(a, to) == 0
                {
                    continue;
                }
            } else if !members.contains(i)
                || !matches!(
                    action,
                    "create" | "update" | "comment" | "report.add" | "report.remove"
                )
            {
                continue;
            }
            let mut item = json!({"id":i,"action":action,"rev":e.rev,"at":e.at,"actor":self.event_name(e),"actor_id":e.actor});
            if link {
                item["relation"] = e.detail["kind"].clone();
                item["to"] = json!(to);
                item["link"] = e.detail["id"].clone();
            } else if action == "comment" {
                let comment = s(&e.detail, "text");
                item["comment"] = json!(short(comment));
                item["truncated"] = json!(comment.chars().nth(180).is_some());
            } else if action.starts_with("report.") {
                if !self.can_report(a, i, 1) {
                    continue;
                }
                item["report"] =
                    json!({"id":e.detail["id"],"name":e.detail["name"],"bytes":e.detail["bytes"]});
            } else {
                item["status"] = e.detail["status"].clone();
                item["fields"] = json!(e.changes.keys().take(12).collect::<Vec<_>>());
                if e.changes.len() > 12 {
                    item["truncated"] = json!(true);
                }
            }
            cursor = hash(&format!("{cursor}/{item}"));
            if !started {
                started = after.is_some_and(|s| s == cursor);
                checkpoint = cursor.clone();
            } else if !marker_only {
                if rows.len() < limit {
                    item["checkpoint"] = json!(cursor);
                    rows.push(item);
                    checkpoint = cursor.clone();
                } else {
                    more = true;
                }
            }
            stop = through.is_some_and(|s| s == cursor);
        }
        need(started && (through.is_none() || stop), "refresh_required")?;
        if marker_only {
            return Ok(json!(cursor));
        }
        Ok(json!({"id":id,"events":rows,"checkpoint":checkpoint,"through":cursor,"more":more}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn identical_timestamps_still_advance_in_storage_order() {
        let mut c = Catalog::default();
        c.users.insert(
            "agent".into(),
            Account {
                role: "reader".into(),
                ..Default::default()
            },
        );
        let a = Actor {
            uid: "agent".into(),
            mode: "read".into(),
            session: false,
            access: V::Null,
        };
        c.items.insert(
            "p".into(),
            Entry {
                data: Data {
                    id: "p".into(),
                    kind: "project".into(),
                    ..Default::default()
                },
                ..Default::default()
            },
        );
        for _ in 0..2 {
            c.event(&a, "comment", "p", 0, json!({"text":"same"}));
            c.events.last_mut().unwrap().at = "2027-01-01T00:00:00Z".into();
        }
        let first = c.project_feed(&a, "p", &json!({"limit":1}), false).unwrap();
        let second = c
            .project_feed(
                &a,
                "p",
                &json!({"limit":1,"checkpoint":first["checkpoint"],"through":first["through"]}),
                false,
            )
            .unwrap();
        assert_ne!(first["checkpoint"], second["checkpoint"]);
        assert_eq!(first["through"], second["checkpoint"]);
        assert_eq!(second["events"].as_array().unwrap().len(), 1);
    }
}
