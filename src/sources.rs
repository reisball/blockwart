mod adoption;
mod inventory;
#[cfg(test)]
mod schedule_test;

#[cfg(not(test))]
use chrono::Utc;
#[cfg(test)]
use schedule_test::clock;

#[cfg(not(test))]
fn clock() -> chrono::DateTime<Utc> {
    Utc::now()
}
use super::*;
use crate::proxmox::Options;
use serde::{Deserialize, Serialize};
use std::time::Duration;

const IMPORTED_FIELDS: &[&str] = &[
    "pve_name",
    "pve_id",
    "pve_status",
    "pve_cpu",
    "pve_ram",
    "pve_disk",
    "pve_missing",
    "pve_version",
];

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Source {
    pub id: String,
    pub target: String,
    pub entry: String,
    pub seconds: u64,
    pub managed: Map<String, String>,
    provider: String,
    name: String,
    base: String,
    ca: String,
    owner: String,
    binding: String,
    node_hosts: Map<String, String>,
    options: Options,
    samples: Map<String, compute::Sample>,
    // object -> owned path -> selection group
    locks: Map<String, Map<String, String>>,
    // Manual paths survive provider refreshes. A requested return stays pending until a value arrives.
    field_modes: Map<String, Map<String, String>>,
    ports: Map<String, Map<String, String>>,
    fingerprints: Map<String, String>,
    changed: Map<String, (String, Vec<String>)>,
    paused: bool,
    review: bool,
    rev: u64,
    next: u64,
    success: String,
    attempt: String,
    error: String,
    version: String,
    pending: usize,
}
#[derive(Clone, Serialize)]
struct Resource {
    profile: compute::Compute,
    sample: compute::Sample,
    kind: String,
    name: String,
    node: String,
}
#[derive(Serialize)]
struct Batch {
    version: String,
    items: Map<String, Resource>,
}
#[derive(Clone)]
struct Request {
    options: Options,
    client: reqwest::Client,
    base: String,
    header: reqwest::header::HeaderValue,
}
impl Request {
    async fn read(&self, path: &str) -> Result<V> {
        let response = self
            .client
            .get(format!("{}/api2/json/{path}", self.base))
            .header(reqwest::header::AUTHORIZATION, self.header.clone())
            .send()
            .await
            .map_err(|_| "source_network")?;
        need(response.status().is_success(), "source_http")?;
        let mut v = jobs::limited(response).await?;
        need(!v["data"].is_null(), "source_format")?;
        Ok(v["data"].take())
    }
    async fn enrich(&self, items: &mut Map<String, Resource>) {
        if !self.options.detailed() && !self.options.reported_ips {
            return;
        }
        let mut pending = vec![];
        for (key, item) in items.iter_mut().filter(|(_, r)| r.kind != "node") {
            // Both path segments have been validated by fetch. No user-supplied URL.
            let node = item.node.trim_start_matches("node/");
            let lxc = item.kind == "lxc";
            if self.options.detailed() {
                pending.push((
                    key.clone(),
                    format!("nodes/{node}/{key}/config?current=1"),
                    lxc,
                    false,
                ));
                item.sample.config = json!({"status":"unavailable"});
            }
            if self.options.reported_ips {
                if item.sample.state == "running" {
                    let suffix = if lxc {
                        "interfaces"
                    } else {
                        "agent/network-get-interfaces"
                    };
                    pending.push((
                        key.clone(),
                        format!("nodes/{node}/{key}/{suffix}"),
                        lxc,
                        true,
                    ));
                    item.sample.reported_network = json!({"status":"unavailable"});
                } else {
                    item.sample.reported_network = json!({"status":"not_running"});
                }
            }
        }
        let mut tasks = tokio::task::JoinSet::new();
        // Limit both concurrent requests and total time, including manual preview.
        let _ = tokio::time::timeout(Duration::from_secs(8), async {
            let mut queue = pending.into_iter();
            loop {
                while tasks.len() < 4 {
                    let Some((id, path, lxc, reported)) = queue.next() else {
                        break;
                    };
                    let req = self.clone();
                    tasks.spawn(async move {
                        let value = req.read(&path).await.ok().map(|v| {
                            if reported {
                                proxmox::reported_network(&v, lxc)
                            } else {
                                req.options.project(&v, lxc)
                            }
                        });
                        (id, value, reported)
                    });
                }
                let Some(result) = tasks.join_next().await else {
                    break;
                };
                if let Ok((id, Some(data), reported)) = result {
                    let obs = &mut items.get_mut(&id).unwrap().sample;
                    if reported {
                        obs.reported_network = data;
                    } else {
                        obs.config = data;
                    }
                }
            }
        })
        .await;
    }
    async fn fetch(&self) -> Result<Batch> {
        let ver = self.read("version").await?;
        let version = s(&ver, "version");
        need(!version.is_empty() && version.len() < 80, "source_format")?;
        let data = self.read("cluster/resources").await?;
        let rows = data.as_array().ok_or("source_format")?;
        need(rows.len() <= 10000, "size")?;
        let mut items = Map::new();
        for r in rows {
            let typ = s(r, "type");
            if !matches!(typ, "qemu" | "lxc" | "node")
                || r["template"] == 1
                || r["template"] == true
            {
                continue;
            }
            let node = s(r, "node");
            need(good_id(node), "source_format")?;
            let key = if typ == "node" {
                format!("node/{node}")
            } else {
                let vmid = num(r, "vmid");
                need(vmid > 0, "source_format")?;
                format!("{typ}/{vmid}")
            };
            let name = if typ == "node" {
                node.to_owned()
            } else if !s(r, "name").is_empty() {
                s(r, "name").to_owned()
            } else {
                key.clone()
            };
            need(
                !name.is_empty()
                    && name.len() <= 200
                    && !s(r, "status").is_empty()
                    && s(r, "status").len() <= 200,
                "source_format",
            )?;
            let is_node = typ == "node";
            let (class, technology) = match typ {
                "node" => ("platform", "KVM"),
                "lxc" => ("system_container", "LXC"),
                _ => ("vm", "QEMU"),
            };
            let profile = compute::Compute {
                class: class.into(),
                technology: technology.into(),

                function: if is_node { "virtualization" } else { "" }.into(),
                ..Default::default()
            };
            let state = s(r, "status");
            let mut sample = compute::Sample {
                external_id: key.clone(),
                reported_name: if self.options.show_name {
                    name.clone()
                } else {
                    String::new()
                },
                state: if compute::STATES.contains(&state) {
                    state
                } else {
                    "unknown"
                }
                .into(),
                ..Default::default()
            };
            let scope = if is_node { "capacity" } else { "allocation" };
            for (attr, metric, scope, unit) in [
                (
                    "maxcpu",
                    "cpu",
                    scope,
                    if is_node { "logical_cpu" } else { "vcpu" },
                ),
                ("maxmem", "memory", scope, "bytes"),
                (
                    "maxdisk",
                    "storage",
                    if is_node { "root_filesystem" } else { scope },
                    "bytes",
                ),
            ] {
                if self.options.resource(metric)
                    && let Some(n) = r[attr].as_f64().filter(|n| *n >= 0.0)
                {
                    sample
                        .resources
                        .push(compute::Resource::new(metric, scope, unit, n));
                }
            }
            let item = Resource {
                profile,
                sample,
                kind: typ.into(),
                name,
                node: format!("node/{node}"),
            };
            need(items.insert(key, item).is_none(), "duplicate")?;
        }
        need(
            items.values().any(|r| r.kind == "node")
                && items.values().all(|r| items.contains_key(&r.node)),
            "source_nodes",
        )?;
        self.enrich(&mut items).await;
        Ok(Batch {
            version: version.into(),
            items,
        })
    }
}
// A configured interval and the ability to run are independent. Never infer a
// retry deadline from the last success or turn next=0 into a date in 1970.
#[derive(Serialize)]
struct Schedule {
    enabled: bool,
    blocked_reason: Option<&'static str>,
    due_at: Option<u64>,
    due: bool,
    overdue: bool,
}

impl Schedule {
    fn ready(&self) -> bool {
        self.due && self.blocked_reason.is_none()
    }
}

impl Source {
    fn schedule(&self, locked: bool, at: u64) -> Schedule {
        let enabled = self.seconds > 0;
        let due_at = (enabled && self.next != 0).then_some(self.next);
        let due = enabled && self.next <= at;
        Schedule {
            enabled,
            blocked_reason: (enabled && locked).then_some("safe_locked"),
            due_at,
            due,
            overdue: due && due_at.is_some(),
        }
    }

    fn principal(&self) -> &str {
        if self.binding.is_empty() {
            &self.owner
        } else {
            &self.binding
        }
    }
    pub(super) fn sample(&self, i: &str) -> Option<(&str, &compute::Sample, &str)> {
        let sample = self.samples.get(i)?;
        let timestamp = clock().timestamp();
        let age = chrono::DateTime::parse_from_rfc3339(&sample.observed_at)
            .map_or(i64::MAX, |at| timestamp - at.timestamp());
        let freshness = if self.paused {
            "paused"
        } else if sample.missing {
            "missing"
        } else if self.review
            || self.schedule(false, timestamp as u64).overdue
            || !self.error.is_empty()
            || age
                > if self.seconds == 0 {
                    86400
                } else {
                    self.seconds as i64 + 60
                }
        {
            "stale"
        } else {
            "observed"
        };
        Some((&self.provider, sample, freshness))
    }
    fn placement(&self, c: &Catalog, r: &Resource) -> Option<String> {
        if r.kind != "node" {
            return self.managed.get(&r.node).cloned();
        }
        if c.items
            .get(&self.target)
            .is_some_and(|o| o.data.kind == "host")
        {
            return Some(self.target.clone());
        }
        self.node_hosts
            .get(r.node.trim_start_matches("node/"))
            .cloned()
    }
    fn actor(&self) -> Actor {
        Actor {
            uid: self.principal().into(),
            mode: "manage".into(),
            session: false,
            access: json!({"kind":"source","label":self.name}),
        }
    }
    fn summary(&self, a: &Actor, locked: bool, at: u64) -> V {
        let mut out = json!({"id":self.id,"provider":self.provider,"name":self.name,"target":self.target,"rev":self.rev,"seconds":self.seconds,"success":self.success,"attempt":self.attempt,"error":self.error,"version":self.version,"pending":self.pending,"count":self.managed.len(),"own":a.uid==self.owner});
        out["schedule"] = json!(self.schedule(locked, at));
        out["options"] = json!(self.options);
        out["paused"] = json!(self.paused);
        out["unavailable"] = json!(
            self.samples
                .values()
                .filter(|s| !s.missing && s.config["status"] == "unavailable")
                .count()
        );
        out["ip_unavailable"] = json!(
            self.samples
                .values()
                .filter(|s| !s.missing && s.reported_network["status"] == "unavailable")
                .count()
        );
        out["base"] = json!(self.base);
        out["creator"] = json!(self.owner);
        out["ca"] = json!(self.ca);
        out["node_hosts"] = json!(self.node_hosts);
        out["review"] = json!(self.review);
        out
    }
    fn request(&self, srv: &Server) -> Result<Request> {
        need(self.provider == "proxmox", "config")?;
        need(
            srv.catalog
                .users
                .get(self.principal())
                .is_some_and(|u| u.active && u.role == "admin"),
            "forbidden",
        )?;
        let url = reqwest::Url::parse(&self.base).map_err(|_| "source_url")?;
        need(
            url.scheme() == "https"
                && url.has_host()
                && url.username().is_empty()
                && url.password().is_none()
                && url.path() == "/"
                && url.query().is_none()
                && url.fragment().is_none(),
            "source_url",
        )?;
        let mut builder = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(5))
            .user_agent("Blockwart-Local");
        if !self.ca.trim().is_empty() {
            need(
                self.ca.len() <= 32000
                    && self.ca.trim().starts_with("-----BEGIN CERTIFICATE-----")
                    && self.ca.trim().ends_with("-----END CERTIFICATE-----")
                    && self
                        .ca
                        .trim()
                        .trim_start_matches("-----BEGIN CERTIFICATE-----")
                        .trim_end_matches("-----END CERTIFICATE-----")
                        .chars()
                        .all(|c| c.is_ascii_alphanumeric() || "+/= \n\r".contains(c)),
                "source_ca",
            )?;
            builder = builder.add_root_certificate(
                reqwest::Certificate::from_pem(self.ca.as_bytes()).map_err(|_| "source_ca")?,
            );
        }
        Ok(Request {
            options: self.options.clone(),
            base: url.origin().ascii_serialization(),
            header: srv.source_header(self.principal(), &self.entry, &self.target)?,
            client: builder.build().map_err(|_| "network")?,
        })
    }
    fn plan(&self, c: &Catalog, b: &Batch) -> Result<V> {
        let anchor = &c
            .items
            .get(&self.target)
            .filter(|r| !r.deleted)
            .ok_or("missing")?
            .data;
        need(
            anchor.kind == "site" || b.items.values().filter(|r| r.kind == "node").count() == 1,
            "source_anchor",
        )?;
        for host in self.node_hosts.values() {
            need(
                c.items
                    .get(host)
                    .is_some_and(|r| !r.deleted && r.data.kind == "host"),
                "source_anchor",
            )?;
        }
        let mut rows = vec![];
        let mut bases = vec![];
        for (k, r) in &b.items {
            let mut action = "new";
            let to = self.placement(c, r);
            let mut previous = None;
            let mut conflict = false;
            let mut replace = vec![];
            if let Some(i) = self.managed.get(k) {
                let o = c.items.get(i).ok_or("missing")?;
                bases.push(json!([i, o.rev, c.link_hash(&self.actor(), i)]));
                let old = &o.data.fields;
                replace = self.replacements(c, &o.data, &r.sample, &mut bases);
                previous = c.edges.get(&format!("pve-{i}")).map(|e| e.to.clone());
                let moved = previous != to || (r.kind != "node" && to.is_none());
                conflict = o.deleted
                    || o.data.kind != "system"
                    || !matches!(o.data.class(), "unknown") && o.data.class() != r.profile.class
                    || c.edges
                        .values()
                        .filter(|e| e.id != format!("pve-{i}"))
                        .filter_map(compute::placement_edge)
                        .any(|(child, parent)| child == i && Some(parent) != to.as_deref());
                action = if conflict {
                    "conflict"
                } else if old.contains_key("pve_missing")
                    || self.samples.get(i).is_some_and(|s| s.missing)
                {
                    "returned"
                } else if o.data.class() == "unknown" {
                    "classify"
                } else if moved
                    || IMPORTED_FIELDS.iter().any(|key| old.contains_key(*key))
                    || !replace.is_empty()
                    || self.fingerprints.get(i) != Some(&hash(&json!(r.sample).to_string()))
                {
                    "update"
                } else {
                    "same"
                };
            }
            rows.push(json!({"key":k,"action":action,"name":r.name,"node":r.node,"type":r.profile.class,"previous":previous,"to":to,"review_identity":action=="returned"||self.review,"conflict":conflict,"replace":replace,"sample":r.sample,"id":self.managed.get(k)}));
        }
        for (k, i) in &self.managed {
            if !b.items.contains_key(k) {
                let o = c.items.get(i).ok_or("missing")?;
                bases.push(json!([i, o.rev]));
                rows.push(json!({"key":k,"name":o.data.name,"id":i,"action":if o.data.fields.contains_key("pve_missing") || self.samples.get(i).is_some_and(|s|s.missing){"same"}else{"missing"}}))
            }
        }
        Ok(
            json!({"plan":hash(&json!([self.id,self.rev,b,bases,c.safe.records.get(&self.entry).map(|r|r.rev)]).to_string()),"version":b.version,"rows":rows}),
        )
    }
    fn merge(&mut self, c: &mut Catalog, b: Batch, plan: &V, caller: Option<&Actor>) -> Result<()> {
        let auto = caller.is_none();
        let mut actor = caller.cloned().unwrap_or_else(|| self.actor());
        actor.access["kind"] = json!("source");
        actor.access["source"] = json!(self.id);
        let stamp = clock();
        let at = stamp.to_rfc3339_opts(chrono::SecondsFormat::Micros, true);
        need(!self.review || !auto, "source_review")?;
        self.pending = 0;
        for node_pass in [true, false] {
            for row in plan["rows"].as_array().ok_or("format")? {
                let key = s(row, "key");
                let is_node = key.starts_with("node/");
                if is_node != node_pass {
                    continue;
                }
                let action = s(row, "action");
                need(action != "conflict", "ambiguous_placement")?;
                if auto
                    && (matches!(action, "new" | "returned" | "classify")
                        || row["replace"].as_array().is_some_and(|x| !x.is_empty())
                        || b.items
                            .get(key)
                            .is_some_and(|r| !self.managed.contains_key(&r.node)))
                {
                    self.pending += 1;
                    continue;
                }
                let i = self.managed.entry(key.into()).or_insert_with(id).clone();
                let previous = self.project_previous(c, &i);
                if let Some(r) = b.items.get(key) {
                    let mut sample = r.sample.clone();
                    self.fingerprints
                        .insert(i.clone(), hash(&json!(sample).to_string()));
                    Self::metadata(&mut sample);
                    sample.observed_at = at.clone();
                    self.samples.insert(i.clone(), sample);
                } else if action == "missing" {
                    let obs = self.samples.entry(i.clone()).or_default();
                    obs.external_id = key.into();
                    obs.missing = true;
                    obs.missing_since = at.clone();
                }
                if action == "same" {
                    continue;
                }
                let existing = c.items.get(&i);
                let rev = existing.map(|o| o.rev).unwrap_or(0);
                let mut d = existing.map(|o| o.data.clone()).unwrap_or_else(|| Data {
                    id: i.clone(),
                    kind: "system".into(),
                    status: "active".into(),
                    parent: self.target.clone(),
                    ..Default::default()
                });
                if let Some(r) = b.items.get(key) {
                    if rev == 0 {
                        d.name = r.name.clone();
                    }
                    if d.class() == "unknown" {
                        let t = d.compute.get_or_insert_with(Default::default);
                        t.class = r.profile.class.clone();
                        if t.technology.is_empty() {
                            t.technology = r.profile.technology.clone();
                        }
                        if t.function.is_empty() {
                            t.function = r.profile.function.clone();
                        }
                    }
                    for key in IMPORTED_FIELDS {
                        d.fields.remove(*key);
                    }
                    let to = self.placement(c, r);
                    if to.is_none()
                        && let Some(prev) = c.edges.remove(&format!("pve-{i}"))
                    {
                        need(prev.from == i && prev.source == "Proxmox", "collision")?;
                        c.event(&actor, "unlink", &i, 0, json!(prev));
                    }
                    if let Some(to) = to {
                        let eid = format!("pve-{i}");
                        let next = Edge {
                            id: eid.clone(),
                            from: i.clone(),
                            to,
                            kind: "runs_on".into(),
                            source: "Proxmox".into(),
                            ..Default::default()
                        };
                        if c.edges.get(&eid) != Some(&next) {
                            if let Some(prev) = c.edges.get(&eid).cloned() {
                                need(prev.from == i && prev.source == "Proxmox", "collision")?;
                                c.event(&actor, "unlink", &i, 0, json!(prev));
                            }
                            c.event(&actor, "link", &i, 0, json!(next));
                            c.edges.insert(eid, next);
                        }
                    }
                }
                if let Some(r) = b.items.get(key) {
                    self.inventory(c, &actor, d, rev, &r.sample)?;
                }
                let projected = self.project_previous(c, &i);
                let current = &projected;
                let mut changes = Map::new();
                for metric in ["cpu", "memory", "storage"] {
                    let value = |obs: &compute::Sample| {
                        obs.resources
                            .iter()
                            .find(|r| r.metric == metric)
                            .map(|r| r.value)
                    };
                    if value(&previous) != value(current) {
                        changes.insert(
                            format!("resources.{metric}"),
                            json!({"before":value(&previous),"after":value(current)}),
                        );
                    }
                }
                for (field, old, new) in [
                    ("state", json!(previous.state), json!(current.state)),
                    ("missing", json!(previous.missing), json!(current.missing)),
                    (
                        "reported_name",
                        json!(previous.reported_name),
                        json!(current.reported_name),
                    ),
                ] {
                    if old != new {
                        changes.insert(format!("sync.{field}"), json!({"before":old,"after":new}));
                    }
                }
                // Do not duplicate network identifiers or device paths in immutable history.
                let config_changed = previous.config != current.config;
                let addresses_changed = previous.reported_network != current.reported_network;
                if !changes.is_empty() || config_changed || addresses_changed {
                    c.event(
                        &actor,
                        "observation",
                        &i,
                        0,
                        json!({"config_changed":config_changed,"addresses_changed":addresses_changed}),
                    );
                    c.events.last_mut().unwrap().changes = changes;
                }
            }
        }
        self.paused = false;
        self.review = false;
        self.success = at;
        self.attempt = self.success.clone();
        self.error.clear();
        self.version = b.version;
        self.rev += 1;
        self.next = stamp.timestamp() as u64 + self.seconds;
        c.event(
            &actor,
            if auto { "source.sync" } else { "source.import" },
            &self.target,
            0,
            json!({"count":self.managed.len(),"pending":self.pending,"version":self.version}),
        );
        c.sources.insert(self.id.clone(), self.clone());
        c.check()
    }
}
impl Catalog {
    // Upgrade the old sanitized samples offline, once. No external API or safe access.
    pub fn fill_inventory(&mut self) -> Result<bool> {
        let mut changed = false;
        for (key, mut src) in self.sources.clone() {
            let mut actor = src.actor();
            if !self.admin(&actor) {
                continue;
            }
            actor.access["source"] = json!(src.id);
            actor.access["upgrade"] = json!(true);
            for i in src.locks.keys().cloned().collect::<Vec<_>>() {
                changed |= src.upgrade_quantities(self, &actor, &i)?;
            }
            for (i, sample) in src.samples.clone() {
                if sample.state.is_empty()
                    && sample.resources.is_empty()
                    && sample.config.get("interfaces").is_none()
                    && sample.reported_network.get("interfaces").is_none()
                {
                    continue;
                }
                let Some(row) = self
                    .items
                    .get(&i)
                    .filter(|r| !r.deleted && r.data.compute.is_some())
                else {
                    continue;
                };
                src.inventory(self, &actor, row.data.clone(), row.rev, &sample)?;
                Source::metadata(src.samples.get_mut(&i).unwrap());
                changed = true;
            }
            self.sources.insert(key, src);
        }
        Ok(changed)
    }
    pub fn provider_facts(&self, a: &Actor, i: &str) -> V {
        if self.level(a, i) == 0 {
            return V::Null;
        }
        let mut out = json!({});
        let mut observation = None;
        for src in self.sources.values() {
            if let Some(paths) = src.field_modes.get(i) {
                out["provider"] = json!(src.provider);
                out["managed"] = json!(!src.paused);
                let unavailable: Vec<_> = paths
                    .keys()
                    .filter(|k| src.paused || !src.options.syncs_path(k))
                    .collect();
                if !unavailable.is_empty() {
                    out["disabled"] = json!(unavailable);
                }
                for (key, mode) in [("overridden", "manual"), ("resuming", "source")] {
                    let keys: Vec<_> = paths
                        .iter()
                        .filter_map(|(k, m)| (m == mode).then_some(k))
                        .collect();
                    if !keys.is_empty() {
                        out[key] = json!(keys);
                    }
                }
            }
            if let Some(locks) = src.locks.get(i) {
                out["provider"] = json!(src.provider);
                if let Some((at, fields)) = src.changed.get(i) {
                    out["updated_at"] = json!(at);
                    out["changed"] = json!(fields);
                }
                out["locked"] = json!(locks.keys().collect::<Vec<_>>());
                out["managed"] = json!(true);
            }
            let sample = src.samples.get(i);
            let key = sample
                .map(|s| s.external_id.as_str())
                .filter(|k| !k.is_empty())
                .or_else(|| {
                    src.managed
                        .iter()
                        .find(|(_, id)| id.as_str() == i)
                        .map(|(key, _)| key.as_str())
                });
            let Some(key) = key else { continue };
            out["managed"] = json!(!src.paused);
            if src.options.show_id {
                out["external_id"] = json!(key)
            }
            if !src.options.label.is_empty() {
                out["label"] = json!(src.options.label)
            }
            observation = sample;
            break;
        }
        if out.get("managed").is_none() {
            if let Some((_, sample)) = self.last_samples.get(i) {
                out["managed"] = json!(false);
                if !sample.external_id.is_empty() {
                    out["external_id"] = json!(sample.external_id)
                }
                observation = Some(sample);
            } else {
                return V::Null;
            }
        }
        if let Some(obs) = observation {
            if !obs.reported_name.is_empty() {
                out["reported_name"] = json!(obs.reported_name)
            }
            if !obs.missing_since.is_empty() {
                out["missing_since"] = json!(obs.missing_since)
            }
            if !obs.reported_network.is_null() {
                out["reported_network"] = obs.reported_network.clone()
            }
            if !obs.config.is_null() {
                out["config"] = obs.config.clone()
            }
        }
        out
    }
}
/// Manual callers fetch without the catalog mutex. The normal command path authenticates
/// again before applying the batch and rechecks the credential, source revision and plan.
pub(super) struct Fetched {
    credential_rev: u64,
    result: Result<Batch>,
}
pub(super) async fn fetch(state: &App, token: &str, v: &V, via_mcp: bool) -> Result<Fetched> {
    static MANUAL: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);
    let (request, credential_rev) = {
        let srv = state.lock().await;
        let a = srv.auth(token)?;
        need(!via_mcp || !a.session, "forbidden")?;
        srv.authorize_source(&a, v)?;
        let src = srv.catalog.sources.get(s(v, "id")).ok_or("missing")?;
        need(src.rev == num(v, "rev"), "conflict")?;
        let req = src.request(&srv)?;
        (req, srv.catalog.safe.records[&src.entry].rev)
    };
    let _slot = MANUAL.try_acquire().map_err(|_| "limit")?;
    Ok(Fetched {
        credential_rev,
        result: request.fetch().await,
    })
}
pub(super) fn remote(v: &V) -> bool {
    matches!(s(v, "mode"), "preview" | "apply")
}

impl Server {
    fn authorize_source(&self, a: &Actor, v: &V) -> Result<()> {
        need(
            self.catalog.admin(a)
                && (a.session || a.access["safe"] == true)
                && v["preview"] != true,
            "forbidden",
        )
    }
    pub(super) async fn source_action(
        &mut self,
        a: &Actor,
        v: &V,
        fetched: Option<Result<Fetched>>,
    ) -> Result<V> {
        self.authorize_source(a, v)?;
        let locked = self.safe_key.is_none();
        let mode = s(v, "mode");
        if mode == "list" {
            let at = clock().timestamp() as u64;
            return Ok(
                json!({"safe_locked":locked,"sources":self.catalog.sources.values().map(|src|src.summary(a,locked,at)).collect::<Vec<_>>()}),
            );
        }
        let mut c = self.catalog.clone();
        if matches!(mode, "register" | "configure") {
            let name = s(v, "name").trim();
            let raw = s(v, "base").trim();
            let url = reqwest::Url::parse(raw).map_err(|_| "source_url")?;
            need(
                url.scheme() == "https"
                    && url.has_host()
                    && url.username().is_empty()
                    && url.password().is_none()
                    && url.path() == "/"
                    && url.query().is_none()
                    && url.fragment().is_none(),
                "source_url",
            )?;
            let base = url.origin().ascii_serialization();
            let editing = mode == "configure";
            let mut src = if editing {
                let old = c.sources.get(s(v, "id")).cloned().ok_or("missing")?;
                need(old.rev == num(v, "rev"), "conflict")?;
                old
            } else {
                Source {
                    id: id(),
                    owner: a.uid.clone(),
                    provider: "proxmox".into(),
                    ..Default::default()
                }
            };
            let target = s(v, "target");
            need(
                v["confirmed"] == true
                    && s(v, "provider") == "proxmox"
                    && (1..=90).contains(&name.len())
                    && c.items.get(target).is_some_and(|r| {
                        !r.deleted && matches!(r.data.kind.as_str(), "host" | "site")
                    }),
                "config",
            )?;
            need(
                !c.sources.values().any(|r| {
                    src.id != r.id
                        && (reqwest::Url::parse(&r.base).is_ok_and(|u| u.origin() == url.origin())
                            || r.name.eq_ignore_ascii_case(name))
                }),
                "duplicate",
            )?;
            let ca = s(v, "ca").trim();
            let mappings: Map<String, String> = if v["node_hosts"].is_null() {
                src.node_hosts.clone()
            } else {
                parse(v["node_hosts"].clone())?
            };
            need(
                mappings.len() <= 1000
                    && mappings.iter().all(|(node, i)| {
                        good_id(node)
                            && c.items[target].data.kind == "site"
                            && c.items
                                .get(i)
                                .is_some_and(|o| !o.deleted && o.data.kind == "host")
                    }),
                "source_anchor",
            )?;
            if !editing && c.disconnected.contains_key(&hash(&base)) {
                need(v["confirm_new_source"] == true, "source_reuse")?;
            }
            let changed = src.target != target || src.base != base || src.ca.trim() != ca;
            let rebind = !editing || v["rebind"] == true;
            need(!changed || rebind, "rebind_required")?;
            if rebind {
                need(!s(v, "entry").is_empty(), "config")?;
                src.binding = a.uid.clone();
                src.entry = s(v, "entry").into();
            } else {
                need(s(v, "entry").is_empty(), "config")?;
            }
            if editing && (changed || src.node_hosts != mappings) {
                src.review = true;
                src.seconds = 0;
            }
            if let Some(input) = v.get("options") {
                let mut merged = json!(src.options);
                for (k, value) in input.as_object().ok_or("config")? {
                    merged[k] = value.clone()
                }
                let mut options: Options = parse(merged)?;
                options.label = options.label.trim().into();
                need(
                    options.label.len() <= 90 && !options.label.chars().any(char::is_control),
                    "config",
                )?;
                for sample in src.samples.values_mut() {
                    options.restrict(sample)
                }
                if json!(src.options) != json!(options) {
                    src.fingerprints.clear();
                }
                src.release_options(&options);
                src.options = options;
            }
            src.node_hosts = mappings;
            src.base = base;
            src.ca = ca.into();
            src.target = target.into();
            src.name = name.into();
            src.rev += 1;
            if rebind {
                src.request(self)?;
            }
            c.event(
                a,
                if editing {
                    "source.configure"
                } else {
                    "source.register"
                },
                target,
                0,
                json!({"id":src.id,"rebound":rebind,"review":src.review,"options":src.options}),
            );
            c.sources.insert(src.id.clone(), src.clone());
            self.commit(c).await?;
            return Ok(src.summary(a, locked, clock().timestamp() as u64));
        }
        let mut src = c.sources.get(s(v, "id")).cloned().ok_or("missing")?;
        need(src.rev == num(v, "rev"), "conflict")?;
        if mode == "disconnect" {
            need(v["confirmed"] == true, "config")?;
            c.sources.remove(&src.id);
            c.disconnected.insert(hash(&src.base), src.id.clone());
            for (id, sample) in &src.samples {
                let mut retained = sample.clone();
                if !src.options.show_id {
                    retained.external_id.clear()
                }
                c.last_samples
                    .insert(id.clone(), (src.provider.clone(), retained));
            }
            c.event(a, "source.disconnect", &src.target, 0, json!({"id":src.id}));
            self.commit(c).await?;
            return Ok(json!({"ok":true}));
        }

        if mode == "schedule" {
            let seconds = v["seconds"].as_u64().ok_or("config")?;
            need(
                seconds == 0
                    || (!src.review
                        && !src.managed.is_empty()
                        && v["confirmed"] == true
                        && (300..=604800).contains(&seconds)),
                "config",
            )?;
            if seconds == 0 {
                src.paused = true;
                src.locks.clear();
                src.field_modes.retain(|_, m| {
                    m.retain(|_, v| v == "manual");
                    !m.is_empty()
                });
                src.fingerprints.clear();
            } else {
                need(!src.paused, "source_review")?;
            }
            src.seconds = seconds;
            src.next = 0;
            src.rev += 1;
            c.event(
                a,
                "source.schedule",
                &src.target,
                0,
                json!({"id":src.id,"seconds":seconds}),
            );
            c.sources.insert(src.id.clone(), src.clone());
            self.commit(c).await?;
            return Ok(src.summary(a, locked, clock().timestamp() as u64));
        }
        let fetched = fetched.ok_or("config")??;
        src.request(self)?;
        need(
            c.safe
                .records
                .get(&src.entry)
                .is_some_and(|r| r.rev == fetched.credential_rev),
            "conflict",
        )?;
        let b = match fetched.result {
            Ok(b) => b,
            Err(error) => {
                src.error = error.into();
                src.attempt = clock().to_rfc3339_opts(chrono::SecondsFormat::Micros, true);
                src.rev += 1;
                c.event(
                    a,
                    "source.error",
                    &src.target,
                    0,
                    json!({"id":src.id,"code":error}),
                );
                c.sources.insert(src.id.clone(), src);
                self.commit(c).await?;
                return Err(error);
            }
        };
        let plan = if let Some(value) = v.get("adopt") {
            let bindings: Map<String, String> = parse(value.clone())?;
            need(mode == "preview" || v["confirmed"] == true, "config")?;
            self.adoption_plan(a, &mut c, &mut src, &b, &bindings, mode == "apply")?
        } else {
            src.plan(&c, &b)?
        };
        if mode == "preview" {
            // Reviewed adoption operates entirely on a draft. Only record the preview here.
            if plan.get("adoptions").is_some() {
                let mut simulated = c.clone();
                src.merge(&mut simulated, b, &plan, Some(a))?;
                simulated.validate_new_placements(&self.catalog)?;
                c = self.catalog.clone();
            }
            c.event(a, "source.preview", &src.target, 0, json!({"id":src.id}));
            self.commit(c).await?;
            return Ok(plan);
        }
        need(s(&plan, "plan") == s(v, "plan"), "conflict")?;
        src.merge(&mut c, b, &plan, Some(a))?;
        c.validate_new_placements(&self.catalog)?;
        self.commit(c).await?;
        Ok(src.summary(a, locked, clock().timestamp() as u64))
    }
}
pub(super) fn scheduler(state: App) {
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(3)).await;
            let ids: Vec<_> = {
                let srv = state.lock().await;
                let locked = srv.safe_key.is_none();
                let at = clock().timestamp() as u64;
                srv.catalog
                    .sources
                    .values()
                    .filter(|s| s.schedule(locked, at).ready())
                    .map(|s| (s.id.clone(), s.rev))
                    .collect()
            };
            for (key, selected_rev) in ids {
                let (mut src, request, revision, safe_epoch) = {
                    let srv = state.lock().await;
                    let Some(src) = srv.catalog.sources.get(&key) else {
                        continue;
                    };
                    if src.rev != selected_rev
                        || !src
                            .schedule(srv.safe_key.is_none(), clock().timestamp() as u64)
                            .ready()
                    {
                        continue;
                    }
                    (
                        src.clone(),
                        src.request(&srv),
                        srv.catalog.safe.records.get(&src.entry).map(|r| r.rev),
                        srv.safe_epoch,
                    )
                };
                let result = match request {
                    Ok(req) => req.fetch().await,
                    Err(e) => Err(e),
                };
                let mut srv = state.lock().await;
                if srv.safe_key.is_none()
                    || safe_epoch != srv.safe_epoch
                    || srv
                        .catalog
                        .sources
                        .get(&key)
                        .is_none_or(|s| s.rev != src.rev)
                    || srv.catalog.safe.records.get(&src.entry).map(|r| r.rev) != revision
                {
                    continue;
                }
                let mut c = srv.catalog.clone();
                let outcome = result.and_then(|b| {
                    src.request(&srv)?;
                    let p = src.plan(&c, &b)?;
                    src.merge(&mut c, b, &p, None)?;
                    c.validate_new_placements(&srv.catalog)
                });
                if let Err(e) = outcome {
                    c = srv.catalog.clone();
                    let s = c.sources.get_mut(&key).unwrap();
                    let stamp = clock();
                    s.attempt = stamp.to_rfc3339_opts(chrono::SecondsFormat::Micros, true);
                    s.error = e.into();
                    s.next = stamp.timestamp() as u64 + s.seconds;
                    s.rev += 1;
                    c.event(
                        &src.actor(),
                        "source.error",
                        &src.target,
                        0,
                        json!({"code":e}),
                    );
                }
                if srv.commit(c).await.is_err() {
                    eprintln!("source storage error")
                }
            }
        }
    });
}

impl Catalog {
    // The catalog draft, object edit and audit record commit as one transaction.
    pub(crate) fn change_sync_fields(
        &mut self,
        a: &Actor,
        d: &Data,
        rev: u64,
        input: &V,
    ) -> Result<Map<String, V>> {
        let i = &d.id;
        need(self.level(a, i) >= 3, "forbidden")?;
        let old = &self.items[i];
        need(rev == old.rev, "conflict")?;
        let commands: Map<String, String> = parse(input.clone())?;
        need(
            !commands.is_empty() && commands.len() <= 64,
            "source_locked",
        )?;
        let src = self
            .sources
            .values_mut()
            .find(|src| src.owns(i))
            .ok_or("source_locked")?;
        let locks = src.locks.entry(i.clone()).or_default();
        let modes = src.field_modes.entry(i.clone()).or_default();
        let (before, after) = (json!(old.data), json!(d));
        let mut policy = Map::new();
        for (path, mode) in commands {
            need(
                !matches!(path.as_str(), "compute.type" | "fields.slot"),
                "source_locked",
            )?;
            let prev = inventory::read(&before, &path);
            let next = inventory::read(&after, &path);
            match mode.as_str() {
                "manual" => {
                    need(
                        locks.remove(&path).is_some()
                            || modes.get(&path).is_some_and(|v| v == "source"),
                        "source_locked",
                    )?;
                }
                "source" => {
                    need(
                        !src.paused
                            && src.options.syncs_path(&path)
                            && prev == next
                            && modes.get(&path).is_some_and(|v| v == "manual"),
                        "source_locked",
                    )?;
                }
                _ => return Err("source_locked"),
            }
            policy.insert(
                path.clone(),
                json!({"before":prev,"after":next,"sync":mode}),
            );
            modes.insert(path, mode);
        }
        let owner = src
            .ports
            .iter()
            .find(|(_, ports)| ports.values().any(|id| id == i))
            .map(|(owner, _)| owner)
            .unwrap_or(i);
        src.fingerprints.remove(owner);
        src.rev += 1;
        Ok(policy)
    }
}
