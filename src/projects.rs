//! Project pages assemble existing visible rows. Attachments are requested separately.
use crate::model::*;
use base64::{Engine, engine::general_purpose::STANDARD};
use serde::{Deserialize, Serialize};
use serde_json::{Value as V, json};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct WebLink {
    id: String,
    kind: String,
    name: String,
    url: String,
}
impl Data {
    pub fn check_urls(&self) -> Result<()> {
        need(
            self.urls.len() <= 100 && (self.urls.is_empty() || self.kind == "project"),
            "project_url",
        )?;
        let mut ids = std::collections::BTreeSet::new();
        for l in &self.urls {
            need(
                good_id(&l.id)
                    && ids.insert(&l.id)
                    && !l.name.trim().is_empty()
                    && l.name.len() <= 240
                    && l.url.len() <= 2048
                    && matches!(
                        l.kind.as_str(),
                        "github" | "gitea" | "repository" | "article" | "issue" | "documentation"
                    ),
                "project_url",
            )?;
            let url = reqwest::Url::parse(&l.url).map_err(|_| "project_url")?;
            need(
                matches!(url.scheme(), "http" | "https")
                    && url.has_host()
                    && url.username().is_empty()
                    && url.password().is_none(),
                "project_url",
            )?;
        }
        Ok(())
    }
}
pub const STATES: &[&str] = &[
    "idea",
    "planned",
    "active",
    "paused",
    "completed",
    "discarded",
];
const FINDINGS: &[&str] = &[
    "finding",
    "research",
    "experiment",
    "decision",
    "evidence",
    "page",
];
const MAX_BYTES: usize = 1024 * 1024;
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Report {
    pub id: String,
    pub target: String,
    pub name: String,
    pub base64: String,
}
impl Report {
    fn validate(&self, skill: bool) -> Result<()> {
        need(
            good_id(&self.id)
                && !self.name.trim().is_empty()
                && self.name.len() <= 150
                && !self.name.starts_with('.')
                && !self
                    .name
                    .chars()
                    .any(|c| c.is_control() || r#"\/:*?"<>|"#.contains(c))
                && self.base64.len() <= MAX_BYTES.div_ceil(3) * 4,
            "report",
        )?;
        let raw = STANDARD.decode(&self.base64).map_err(|_| "report")?;
        need(!raw.is_empty() && raw.len() <= MAX_BYTES, "report")?;
        if skill {
            // Opaque download only. Never render, interpret or run it on the server.
            return need(
                self.name.trim() == self.name && !self.name.ends_with('.'),
                "report",
            );
        }
        let ext = self
            .name
            .rsplit_once('.')
            .map(|(_, x)| x.to_ascii_lowercase())
            .ok_or("report")?;
        need(
            match ext.as_str() {
                "pdf" => raw.starts_with(b"%PDF-"),
                "json" => serde_json::from_slice::<V>(&raw).is_ok(),
                "txt" | "md" | "csv" => !raw.contains(&0) && std::str::from_utf8(&raw).is_ok(),
                _ => false,
            },
            "report",
        )
    }
    fn meta(&self) -> V {
        json!({"id":self.id,"target":self.target,"name":self.name,"bytes":self.base64.len()/4*3-self.base64.bytes().rev().take_while(|c|*c==b'=').count()})
    }
}
impl Catalog {
    // Validate untrusted restore input once. Normal writes already validate
    // newly supplied blobs and only carry forward immutable report payloads.
    pub fn validate_stored_reports(&self) -> Result<()> {
        let mut size = 0usize;
        for r in self.reports.values() {
            r.validate(
                self.items
                    .get(&r.target)
                    .is_some_and(|o| o.data.kind == "runbook"),
            )?;
            size += r.base64.len();
            need(size <= 8 * MAX_BYTES, "report_limit")?;
            let target = self.items.get(&r.target).ok_or("report")?;
            need(
                !target.deleted
                    && (matches!(target.data.kind.as_str(), "project" | "runbook")
                        || FINDINGS.contains(&target.data.kind.as_str())),
                "report",
            )?;
        }
        Ok(())
    }
    pub fn validate_brief(&self, a: &Actor, d: &mut Data) -> Result<()> {
        if d.kind != "project" {
            return Ok(());
        }
        let old = self.items.get(&d.id);
        if old.is_some() {
            need(self.level(a, &d.id) >= 3, "forbidden")?;
        }
        if d.status.is_empty() && old.is_none() {
            d.status = "idea".into();
        }
        let same = old.is_some_and(|r| r.data.status == d.status);
        need(
            same || STATES.contains(&d.status.as_str()),
            "project_status",
        )?;
        let summary = d.fields.get("summary");
        // Preserve historical records on unrelated edits. New briefs need a real summary.
        need(
            summary.is_some_and(|x| !x.trim().is_empty() && x.chars().count() <= 500)
                || old.is_some_and(|r| r.data.fields.get("summary") == summary),
            "project_summary",
        )
    }
    pub fn can_report(&self, a: &Actor, i: &str, level: u8) -> bool {
        if self.level(a, i) < level {
            return false;
        }
        let d = &self.items[i].data;
        matches!(d.kind.as_str(), "project" | "runbook")
            || (FINDINGS.contains(&d.kind.as_str()) && self.level(a, &d.parent) > 0)
    }
    pub fn report_download(&self, a: &Actor, i: &str, rid: &str) -> Result<V> {
        need(self.can_report(a, i, 1), "missing")?;
        let r = self
            .reports
            .get(rid)
            .filter(|r| r.target == i)
            .ok_or("missing")?;
        Ok(json!(r))
    }
    pub fn report_list(&self, a: &Actor, i: &str) -> Vec<V> {
        if !self.can_report(a, i, 1) {
            return vec![];
        }
        self.reports
            .values()
            .filter(|r| r.target == i)
            .map(Report::meta)
            .collect()
    }
    pub fn add_report(&mut self, a: &Actor, r: Report) -> Result<()> {
        need(self.can_report(a, &r.target, 3), "forbidden")?;
        let skill = self.items[&r.target].data.kind == "runbook";
        r.validate(skill)?;
        if skill {
            need(
                !self.reports.values().any(|other| {
                    other.target == r.target && other.name.eq_ignore_ascii_case(&r.name)
                }),
                "collision",
            )?;
        }
        need(!self.reports.contains_key(&r.id), "collision")?;
        let total: usize = self.reports.values().map(|f| f.base64.len()).sum();
        need(total + r.base64.len() <= 8 * MAX_BYTES, "report_limit")?;
        self.event(
            a,
            "report.add",
            &r.target,
            self.items[&r.target].rev,
            r.meta(),
        );
        self.reports.insert(r.id.clone(), r);
        Ok(())
    }
    pub fn change_report(&mut self, a: &Actor, i: &str, v: &V) -> Result<V> {
        need(self.can_report(a, i, 3), "forbidden")?;
        need(
            ["data", "fields", "patch", "wiring", "assignments"]
                .iter()
                .all(|k| v.get(k).is_none())
                && (v.get("report").is_some() ^ v.get("remove_report").is_some()),
            "format",
        )?;
        let mut result = self.save(a, self.items[i].data.clone(), num(v, "rev"))?;
        if let Some(input) = v.get("report") {
            let rid = id();
            self.add_report(
                a,
                Report {
                    id: rid.clone(),
                    target: i.into(),
                    name: s(input, "name").to_owned(),
                    base64: s(input, "base64").to_owned(),
                },
            )?;
            result["report"] = self.reports[&rid].meta();
        } else {
            let rid = s(v, "remove_report");
            let r = self
                .reports
                .get(rid)
                .filter(|r| r.target == i)
                .ok_or("missing")?;
            self.event(a, "report.remove", i, self.items[i].rev, r.meta());
            self.reports.remove(rid);
        }
        Ok(result)
    }
    pub fn project_view(&self, a: &Actor, i: &str) -> V {
        let d = &self.items[i].data;
        if d.kind != "project" {
            return V::Null;
        }
        let mut sections = json!({
            "brief":{"id":i,"title":d.name,"summary":d.fields.get("summary"),"motivation":d.fields.get("motivation"),"goals":d.fields.get("goal"),"status":d.status,"tags":d.tags,"rev":self.items[i].rev},
            "goals":[],"tasks":[],"questions":[],"next_steps":[],"completed":[],"findings":[],"references":[],"source_code":[],"services":[],"infrastructure":[],"other":[],
            "reports":self.report_list(a,i)
        });
        let edges = self.links(a);
        let placement = crate::compute::Placement::visible(self, edges.iter().copied());
        for link in &d.urls {
            let section = if matches!(link.kind.as_str(), "github" | "gitea" | "repository") {
                "source_code"
            } else {
                "references"
            };
            sections[section].as_array_mut().unwrap().push(json!(link));
        }
        for (key, row) in &self.items {
            let child = &row.data;
            if child.parent != i || self.level(a, key) == 0 {
                continue;
            }
            let kind = child.kind.as_str();
            let section = match kind {
                "requirement" => "goals",
                "task" | "question" | "next_step"
                    if matches!(child.status.as_str(), "done" | "completed") =>
                {
                    "completed"
                }
                "task" => "tasks",
                "question" => "questions",
                "next_step" => "next_steps",
                "repository" => "source_code",
                "issue" | "article" => "references",
                k if FINDINGS.contains(&k) => "findings",
                _ => "other",
            };
            let mut item =
                json!({"id":key,"rev":row.rev,"kind":kind,"name":child.name,"status":child.status});
            if !child.text.is_empty() {
                item["text"] = json!(child.text);
            }
            if !child.tags.is_empty() {
                item["tags"] = json!(child.tags);
            }
            if !child.fields.is_empty() {
                item["fields"] = json!(child.fields);
            }
            if section == "findings" {
                item["reports"] = json!(self.report_list(a, key));
                item["tasks"] = json!(
                    edges
                        .iter()
                        .filter(|e| e.from == *key
                            && e.kind == "related_to"
                            && self.items[&e.to].data.kind == "task")
                        .map(|e| &e.to)
                        .collect::<Vec<_>>()
                );
            }
            sections[section].as_array_mut().unwrap().push(item);
        }
        for e in edges.iter().filter(|l| l.from == i || l.to == i) {
            let other = if e.from == i { &e.to } else { &e.from };
            let obj = &self.items[other];
            let section = match obj.data.kind.as_str() {
                "service" => "services",
                "host" | "system" | "device" | "network" | "site" | "interface" | "uplink" => {
                    "infrastructure"
                }
                "repository" => "source_code",
                _ => "references",
            };
            let mut item = json!({"id":other,"kind":obj.data.kind,"name":obj.data.name,"rev":obj.rev,
                "relation":e.kind,"link":e.id,"from":e.from,"type":obj.data.class()});
            if section == "services" {
                item["runs_on"] = json!(
                    placement
                        .direct(other)
                        .into_iter()
                        .map(|id| {
                            let target = &self.items[id].data;
                            json!({"id":id,"name":target.name,"type":target.class()})
                        })
                        .collect::<Vec<_>>()
                );
            }
            sections[section].as_array_mut().unwrap().push(item);
        }
        sections
    }
}
