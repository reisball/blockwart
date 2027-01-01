//! A runbook is a normal versioned object. File bytes only leave through report_download.
use super::*;
use std::collections::BTreeSet;

fn assignment(kind: &str) -> bool {
    matches!(kind, "operations_runbook_for" | "applies_to" | "uses")
}
fn slug(name: &str) -> String {
    let words = name
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join("-")
        .to_ascii_lowercase();
    let value = words.chars().take(64).collect::<String>();
    if value.is_empty() {
        "runbook".into()
    } else {
        value.trim_end_matches('-').into()
    }
}
impl Catalog {
    pub fn assign_runbook(&mut self, a: &Actor, i: &str, input: &V, rev: u64) -> Result<()> {
        need(self.items[i].data.kind == "runbook", "kind")?;
        let ids: Vec<String> = parse(input["ids"].clone())?;
        let requested: BTreeSet<_> = ids.iter().collect();
        need(ids.len() <= 100 && requested.len() == ids.len(), "size")?;
        let base = self.link_hash(a, i);
        need(rev == 0 || s(input, "base") == base, "conflict")?;
        let visible = self
            .links(a)
            .into_iter()
            .filter(|e| e.from == i && assignment(&e.kind))
            .collect::<Vec<_>>();
        let mut add = vec![];
        let remove: Vec<_> = visible
            .iter()
            .filter(|e| !requested.contains(&e.to))
            .map(|e| e.id.clone())
            .collect();
        for target in &ids {
            need(self.level(a, target) > 0 && target != i, "forbidden")?;
            if visible.iter().any(|e| e.to == *target) {
                continue;
            }
            let kind = match self.items[target].data.kind.as_str() {
                "runbook" => "uses",
                "system" | "host" | "service" => "operations_runbook_for",
                _ => "applies_to",
            };
            add.push(json!({"from":i,"to":target,"kind":kind}));
        }
        if !add.is_empty() || !remove.is_empty() {
            self.mutate(
                a,
                "link",
                &json!({"add":add,"remove":remove,"bases":{(i):base}}),
            )?;
        }
        Ok(())
    }
    pub fn skill(&self, a: &Actor, i: &str) -> V {
        let d = &self.items[i].data;
        let name = slug(&d.name);
        let desc = d
            .fields
            .get("summary")
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(&d.name);
        let mut text = format!(
            "---\nname: {}\ndescription: {}\n---\n\n# {}\n",
            json!(name),
            json!(desc),
            d.name
        );
        for (k, label) in [
            ("when", "When to use"),
            ("prerequisites", "Prerequisites"),
            ("steps", "Steps"),
            ("check", "Verification"),
            ("rollback", "Rollback"),
        ] {
            if let Some(value) = d.fields.get(k).filter(|v| !v.trim().is_empty()) {
                text.push_str(&format!("\n## {label}\n\n{value}\n"))
            }
        }
        if !d.text.is_empty() {
            text.push_str(&format!("\n{}\n", d.text))
        }
        let mut nested = vec![];
        let mut objects = vec![];
        for link in self
            .links(a)
            .into_iter()
            .filter(|l| l.from == i && assignment(&l.kind))
        {
            let other = &self.items[&link.to];
            let entry = json!({"name":other.data.name,"id":link.to,"rev":other.rev});
            if other.data.kind == "runbook" {
                nested.push(entry)
            } else {
                objects.push(entry)
            }
        }
        for (label, entries) in [("Objects", &objects), ("Related skills", &nested)] {
            if !entries.is_empty() {
                text.push_str(&format!("\n## {label}\n\n"));
                for item in entries {
                    text.push_str(&format!(
                        "- {} (Blockwart ID `{}`, rev {})\n",
                        s(item, "name").replace(['\r', '\n'], " "),
                        s(item, "id"),
                        item["rev"]
                    ));
                }
            }
        }
        let files = self.report_list(a, i);
        if !files.is_empty() {
            text.push_str("\n## Files\n\nReview before use.\n\n");
            for file in &files {
                text.push_str(&format!("- `assets/{}`\n", s(file, "name")))
            }
        }
        json!({"name":name,"markdown":text,"objects":objects,"nested":nested,"files":files})
    }
}
