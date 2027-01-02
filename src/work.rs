//! Assignment is public metadata of a visible work item. It never grants access.
use super::*;
use serde::Deserialize;

const TRACKED: &[&str] = &["task", "question", "next_step", "decision", "blocker"];
const STATES: &[&str] = &[
    "open",
    "planned",
    "active",
    "in_progress",
    "blocked",
    "waiting",
    "done",
    "completed",
    "cancelled",
    "archived",
];
const PRIORITIES: &[&str] = &["low", "normal", "high", "urgent"];
pub fn closed(d: &Data) -> bool {
    matches!(
        d.status.as_str(),
        "done" | "completed" | "cancelled" | "archived"
    )
}
pub fn schema() -> V {
    let states = TRACKED.iter().map(|k| (*k, STATES)).collect::<Map<_, _>>();
    json!({"states":states,"closed":["done","completed","cancelled","archived"],"priorities":PRIORITIES,"references":["account:<id>","ref:<key>"]})
}
fn valid_ref(value: &str) -> bool {
    value
        .split_once(':')
        .is_some_and(|(scheme, key)| matches!(scheme, "ref" | "account") && good_id(key))
}
fn get<'a>(d: &'a Data, k: &str) -> Option<&'a str> {
    d.fields
        .get(k)
        .filter(|v| !v.is_empty())
        .map(String::as_str)
}
pub fn responsibility(d: &Data) -> V {
    json!({"assignee":get(d,"assignee_ref"),"waiting_on":get(d,"waiting_on_ref"),"priority":get(d,"work_priority")})
}
impl Catalog {
    pub fn validate_work(&self, a: &Actor, d: &mut Data) -> Result<()> {
        if !TRACKED.contains(&d.kind.as_str()) {
            return Ok(());
        }
        let old = self.items.get(&d.id).map(|r| &r.data);
        if d.status.is_empty() && old.is_none() {
            d.status = "open".into();
        }
        need(
            old.is_some_and(|p| p.status == d.status) || STATES.contains(&d.status.as_str()),
            "work_status",
        )?;
        for key in ["assignee_ref", "waiting_on_ref", "work_priority"] {
            let Some(v) = get(d, key) else { continue };
            if old.and_then(|p| get(p, key)) == Some(v) {
                continue;
            }
            if key == "work_priority" {
                need(PRIORITIES.contains(&v), "work_priority")?;
                continue;
            }
            need(valid_ref(v), "work_reference")?;
            if let Some(uid) = v.strip_prefix("account:") {
                need(
                    (a.uid == uid || self.admin(a))
                        && self.users.get(uid).is_some_and(|u| u.active),
                    "work_reference",
                )?;
            }
        }
        Ok(())
    }
}
#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Filter {
    pub assignee: String,
    pub waiting_on: String,
    pub priority: String,
    pub progress: String,
    pub project_states: Vec<String>,
}
impl Filter {
    pub fn read(a: &Actor, v: &V) -> Result<Option<Self>> {
        let Some(query) = v.get("work") else {
            return Ok(None);
        };
        let mut f: Self = parse(query.clone())?;
        need(
            matches!(f.progress.as_str(), "" | "open" | "completed" | "blocked")
                && (f.priority.is_empty() || PRIORITIES.contains(&f.priority.as_str()))
                && f.project_states
                    .iter()
                    .all(|s| projects::STATES.contains(&s.as_str())),
            "work_filter",
        )?;
        for value in [&mut f.assignee, &mut f.waiting_on] {
            if value == "me" {
                *value = format!("account:{}", a.uid)
            }
            need(
                matches!(value.as_str(), "" | "none" | "any") || valid_ref(value),
                "work_reference",
            )?;
        }
        Ok(Some(f))
    }
    pub fn matches(&self, c: &Catalog, a: &Actor, i: &str) -> bool {
        let d = &c.items[i].data;
        if !TRACKED.contains(&d.kind.as_str()) || c.level(a, &d.parent) == 0 {
            return false;
        }
        let parent = &c.items[&d.parent].data;
        let check = |query: &str, key: &str| match query {
            "" => true,
            "none" => get(d, key).is_none(),
            "any" => get(d, key).is_some(),
            v => get(d, key) == Some(v),
        };
        (self.project_states.is_empty() || self.project_states.contains(&parent.status))
            && check(&self.assignee, "assignee_ref")
            && check(&self.waiting_on, "waiting_on_ref")
            && check(&self.priority, "work_priority")
            && match self.progress.as_str() {
                "open" => !closed(d),
                "completed" => closed(d),
                "blocked" => d.status == "blocked",
                _ => true,
            }
    }
}
