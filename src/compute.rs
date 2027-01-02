//! Provider-neutral execution identity, observations and permission-filtered placement.
use super::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet as Set, VecDeque};

pub const TYPES: &[&str] = &[
    "physical_host",
    "platform",
    "vm",
    "system_container",
    "application_container",
    "service",
    "unknown",
];
pub const STATES: &[&str] = &[
    "running",
    "stopped",
    "paused",
    "suspended",
    "offline",
    "online",
    "unknown",
];
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Compute {
    #[serde(rename = "type")]
    pub class: String,
    pub technology: String,
    pub product: String,
    pub function: String,
    pub state: String,
    pub observed_at: String,
    pub resources: Vec<Resource>,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Default)]
#[serde(deny_unknown_fields)]
pub struct Resource {
    pub metric: String,
    pub scope: String,
    pub unit: String,
    pub value: f64,
    #[serde(default)]
    pub observed_at: String,
}
pub fn primary_scope(class: &str, metric: &str) -> &'static str {
    match (class, metric) {
        ("platform", "storage") => "root_filesystem",
        ("platform", _) => "capacity",
        ("physical_host", _) => "installed",
        _ => "allocation",
    }
}
impl Resource {
    pub fn new(metric: &str, scope: &str, unit: &str, value: f64) -> Self {
        Self {
            metric: metric.into(),
            scope: scope.into(),
            unit: unit.into(),
            value,
            ..Default::default()
        }
    }
}
#[derive(Default, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Sample {
    pub state: String,
    pub resources: Vec<Resource>,
    pub observed_at: String,
    pub missing: bool,
    pub missing_since: String,
    pub external_id: String,
    pub reported_name: String,
    pub config: V,
    pub reported_network: V,
}
fn date(value: &str) -> bool {
    value.is_empty() || chrono::DateTime::parse_from_rfc3339(value).is_ok()
}
impl Data {
    pub fn class(&self) -> &str {
        match self.kind.as_str() {
            "host" => "physical_host",
            "service" => "service",
            "system" => self
                .compute
                .as_ref()
                .map(|c| c.class.as_str())
                .filter(|s| !s.is_empty())
                .unwrap_or("unknown"),
            _ => "",
        }
    }
    pub fn check_compute(&self) -> Result<()> {
        let Some(c) = &self.compute else {
            return Ok(());
        };
        let typ = self.class();
        need(
            TYPES.contains(&typ)
                && (c.class.is_empty() || c.class == typ)
                && !(self.kind == "system" && matches!(typ, "physical_host" | "service"))
                && (c.state.is_empty() || STATES.contains(&c.state.as_str()))
                && date(&c.observed_at)
                && c.technology.len() <= 96
                && c.product.len() <= 120
                && (c.function.is_empty()
                    || (typ == "platform"
                        && matches!(
                            c.function.as_str(),
                            "virtualization" | "container_runtime" | "other"
                        )))
                && c.resources.len() <= 64,
            "compute",
        )?;
        for r in &c.resources {
            let unit = match r.metric.as_str() {
                "memory" | "storage" => r.unit == "bytes" || r.unit == "GiB",
                "cpu" => matches!(
                    r.unit.as_str(),
                    "logical_cpu" | "vcpu" | "cores" | "count" | "percent"
                ),
                _ => false,
            };
            let scope = match r.scope.as_str() {
                "installed" => typ == "physical_host",
                "capacity" | "root_filesystem" | "datastore" => typ == "platform",
                "allocation" => matches!(typ, "vm" | "system_container" | "application_container"),
                "usage" => true,
                _ => false,
            };
            need(
                scope
                    && unit
                    && (!matches!(r.scope.as_str(), "root_filesystem" | "datastore")
                        || r.metric == "storage")
                    && (r.unit != "percent" || (r.scope == "usage" && r.value <= 100.))
                    && date(&r.observed_at)
                    && r.value.is_finite()
                    && r.value >= 0.,
                "resource",
            )?;
        }
        Ok(())
    }
}
pub fn placement_edge(e: &Edge) -> Option<(&str, &str)> {
    match e.kind.as_str() {
        "runs_on" => Some((&e.from, &e.to)),
        "hosts" => Some((&e.to, &e.from)),
        _ => None,
    }
}
#[derive(Default)]
pub struct Placement {
    pub up: Map<String, Set<String>>,
    down: Map<String, Set<String>>,
}
impl Placement {
    pub fn visible<'a>(c: &Catalog, links: impl IntoIterator<Item = &'a Edge>) -> Self {
        Self::new(links.into_iter().filter(|e| {
            placement_edge(e).is_some_and(|(child, parent)| {
                matches!(c.items[child].data.kind.as_str(), "service" | "system")
                    && matches!(c.items[parent].data.kind.as_str(), "host" | "system")
            })
        }))
    }
    pub fn new<'a>(links: impl IntoIterator<Item = &'a Edge>) -> Self {
        let mut index = Self::default();
        for (child, parent) in links.into_iter().filter_map(placement_edge) {
            index
                .up
                .entry(child.into())
                .or_default()
                .insert(parent.into());
            index
                .down
                .entry(parent.into())
                .or_default()
                .insert(child.into());
        }
        index
    }
    pub fn direct(&self, i: &str) -> Vec<&str> {
        self.up
            .get(i)
            .into_iter()
            .flatten()
            .map(String::as_str)
            .collect()
    }
    pub fn below(&self, c: &Catalog, i: &str, recursive: bool) -> Set<String> {
        let mut keys = Set::new();
        let mut pending = VecDeque::from([i.to_owned()]);
        while let Some(k) = pending.pop_front() {
            for next in self.down.get(&k).into_iter().flatten() {
                if self.status(c, next) == "ambiguous" {
                    continue;
                }
                if next != i && keys.insert(next.clone()) && recursive {
                    pending.push_back(next.clone())
                }
            }
        }
        keys
    }
    pub fn status(&self, c: &Catalog, i: &str) -> &'static str {
        match self.up.get(i).map_or(0, Set::len) {
            0 => "unknown",
            1 => "confirmed",
            _ if c.items[i].data.kind == "service" => "multiple",
            _ => "ambiguous",
        }
    }
    // Return a bounded, deduplicated BFS tree with explicit predecessor and distance.
    fn walk(&self, c: &Catalog, i: &str, reverse: bool) -> V {
        let links = if reverse { &self.down } else { &self.up };
        let mut seen = Set::from([i.to_owned()]);
        let mut todo = VecDeque::from([(i.to_owned(), 0usize)]);
        let mut rows = vec![];
        let mut limited = false;
        'nodes: while let Some((cur, depth)) = todo.pop_front() {
            for next in links.get(&cur).into_iter().flatten() {
                if !seen.insert(next.clone()) {
                    continue;
                }
                if rows.len() == 64 {
                    limited = true;
                    break 'nodes;
                }
                let d = &c.items[next].data;
                rows.push(
                    json!({"id":next,"name":d.name,"type":d.class(),"via":cur,"depth":depth+1,
                    "placement":self.status(c,next)}),
                );
                todo.push_back((next.clone(), depth + 1));
            }
        }
        json!({"rows":rows,"limited":limited,"direct_count":links.get(i).map_or(0,Set::len)})
    }
}
impl Catalog {
    pub fn validate_new_placements(&self, previous: &Catalog) -> Result<()> {
        let idx = Placement::new(self.edges.values());
        for e in self.edges.values() {
            let Some((child, parent)) = placement_edge(e) else {
                continue;
            };
            let class = |c: &Self, i: &str| c.items.get(i).map(|d| d.data.class().to_owned());
            if previous.edges.get(&e.id) == Some(e)
                && class(self, child) == class(previous, child)
                && class(self, parent) == class(previous, parent)
            {
                continue;
            }
            let (src, dst) = (
                self.items.get(child).ok_or("edge")?.data.class(),
                self.items.get(parent).ok_or("edge")?.data.class(),
            );
            need(
                !matches!(src, "" | "physical_host") && !matches!(dst, "" | "service"),
                "placement",
            )?;
            if src == "vm" {
                need(
                    matches!(dst, "platform" | "physical_host" | "unknown"),
                    "placement",
                )?;
            }
            if matches!(
                src,
                "vm" | "system_container" | "application_container" | "platform"
            ) {
                need(idx.direct(child).len() == 1, "ambiguous_placement")?;
            }
            // Only new relationships can introduce a cycle. Old contradictions remain readable.
            let mut queue = vec![parent];
            let mut seen = Set::new();
            while let Some(next) = queue.pop() {
                need(next != child, "cycle")?;
                if seen.insert(next) {
                    queue.extend(idx.direct(next));
                }
            }
        }
        Ok(())
    }
    fn sample(&self, i: &str) -> Option<(&str, &Sample, &str)> {
        self.sources
            .values()
            .find_map(|src| {
                src.sample(i).map(|(provider, obs, fresh)| {
                    (
                        provider,
                        obs,
                        if self.safe_locked && src.seconds > 0 && fresh == "observed" {
                            "paused"
                        } else {
                            fresh
                        },
                    )
                })
            })
            .or_else(|| {
                self.last_samples
                    .get(i)
                    .map(|(provider, sample)| (provider.as_str(), sample, "disconnected"))
            })
    }
    pub fn summary_compute(&self, idx: &Placement, i: &str) -> V {
        let d = &self.items[i].data;
        if d.class().is_empty() {
            return V::Null;
        }
        let mut row = json!({"type":d.class(),"state":"unknown","source":"manual","placement":idx.status(self,i),"direct":idx.direct(i).into_iter().take(64).collect::<Vec<_>>(),"limited":idx.up.get(i).is_some_and(|set|set.len()>64)});
        if let Some(t) = &d.compute {
            for (key, value) in [
                ("technology", &t.technology),
                ("function", &t.function),
                ("product", &t.product),
                ("state", &t.state),
                ("observed_at", &t.observed_at),
            ] {
                if !value.is_empty() {
                    row[key] = json!(value)
                }
            }
        }
        if let Some((source, obs, fresh)) = self.sample(i) {
            row["source"] = json!(source);
            if !matches!(fresh, "paused" | "disconnected") && !obs.state.is_empty() {
                row["state"] = json!(obs.state);
            }
            row["observed_at"] = json!(obs.observed_at);
            row["freshness"] = json!(fresh);
        }
        row
    }
    fn resources(&self, i: &str) -> Vec<V> {
        let mut facts = vec![];
        let mut collect = |rs: &[Resource], source: &str, when: &str| {
            for r in rs {
                let mut fact = json!(r);
                fact["subject"] = json!(i);
                fact["source"] = json!(source);
                let at = if !r.observed_at.is_empty() {
                    r.observed_at.as_str()
                } else {
                    when
                };
                fact["observed_at"] = if at.is_empty() { V::Null } else { json!(at) };
                facts.push(fact);
            }
        };
        let d = &self.items[i].data;
        if let Some(t) = &d.compute {
            let source = self
                .sources
                .values()
                .find_map(|src| src.sample(i).map(|s| (src, s)));
            for r in &t.resources {
                if let Some((_, (provider, sample, _))) =
                    source.filter(|(src, _)| src.controls_resource(d, r))
                {
                    collect(std::slice::from_ref(r), provider, &sample.observed_at)
                } else {
                    collect(std::slice::from_ref(r), "manual", &t.observed_at)
                }
            }
        }
        facts
    }
    pub fn compute_view(&self, a: &Actor, i: &str) -> V {
        let idx = Placement::visible(self, self.links(a));
        let mut row = self.summary_compute(&idx, i);
        if row.is_null() {
            return row;
        }
        let parent = &self.items[i].data.parent;
        if self.level(a, parent) > 0 {
            row["group"] = json!(parent);
        }
        row["up"] = idx.walk(self, i, false);
        row["down"] = idx.walk(self, i, true);
        let mut facts = self.resources(i);
        if self.items[i].data.kind == "host" {
            for node in idx.down.get(i).into_iter().flatten() {
                if self.items[node].data.class() == "platform"
                    && idx.status(self, node) == "confirmed"
                {
                    facts.extend(self.resources(node).into_iter().filter(|v| {
                        matches!(s(v, "scope"), "capacity" | "datastore" | "root_filesystem")
                    }));
                }
            }
        }
        for fact in &mut facts {
            if s(fact, "source") != "manual"
                && let Some((_, _, fresh)) = self.sample(s(fact, "subject"))
            {
                fact["freshness"] = json!(fresh);
            }
        }
        row["resources"] = json!(facts);
        row
    }
}
