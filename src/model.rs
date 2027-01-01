use ipnet::IpNet;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use serde_json::{Value as V, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap as Map, BTreeSet as Set};
pub type Result<T> = std::result::Result<T, &'static str>;
pub fn now() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros, true)
}
pub fn random() -> String {
    let mut b = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut b);
    b.iter().map(|n| format!("{n:02x}")).collect()
}
pub fn id() -> String {
    random()[..24].to_owned()
}
pub fn hash(s: &str) -> String {
    format!("{:x}", Sha256::digest(s.as_bytes()))
}
pub fn s<'a>(v: &'a V, k: &str) -> &'a str {
    v[k].as_str().unwrap_or("")
}
pub fn num(v: &V, k: &str) -> u64 {
    v[k].as_u64().unwrap_or(0)
}
pub fn need(ok: bool, msg: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(msg) }
}
pub fn parse<T: serde::de::DeserializeOwned>(v: V) -> Result<T> {
    serde_json::from_value(v).map_err(|_| "format")
}
pub fn good_id(i: &str) -> bool {
    !i.is_empty()
        && i.len() <= 96
        && i.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_-.".contains(&c))
        && i != "."
        && i != ".."
}
#[derive(Serialize, Deserialize, Clone, Default, PartialEq, Debug)]
#[serde(default, deny_unknown_fields)]
pub struct Endpoint {
    #[serde(skip_serializing_if = "String::is_empty")]
    pub kind: String,
    pub id: String,
    pub scope: String,
    pub uri: String,
}
impl Endpoint {
    pub fn access_type(&self, url: &reqwest::Url) -> String {
        if !self.kind.is_empty() {
            return self.kind.clone();
        }
        match url.scheme() {
            "http" | "https" => "Web".into(),
            other => other.to_ascii_uppercase(),
        }
    }
    pub fn port(url: &reqwest::Url) -> Option<u16> {
        url.port_or_known_default().or_else(|| match url.scheme() {
            "ssh" | "sftp" => Some(22),
            "rdp" => Some(3389),
            "mqtt" => Some(1883),
            "mqtts" => Some(8883),
            "vnc" => Some(5900),
            "smb" => Some(445),
            _ => None,
        })
    }
}
#[derive(Serialize, Deserialize, Clone, Default, PartialEq, Debug)]
#[serde(default, deny_unknown_fields)]
pub struct Data {
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub urls: Vec<crate::projects::WebLink>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub nic: Option<crate::interfaces::Nic>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub compute: Option<crate::compute::Compute>,
    pub id: String,
    pub kind: String,
    pub name: String,
    pub parent: String,
    pub status: String,
    pub text: String,
    pub tags: Vec<String>,
    pub fields: Map<String, String>,
    pub endpoints: Vec<Endpoint>,
}
pub const WORK: &[&str] = &[
    "task",
    "next_step",
    "finding",
    "article",
    "research",
    "requirement",
    "question",
    "decision",
    "experiment",
    "evidence",
    "repository",
    "chronicle",
    "issue",
    "page",
    "blocker",
];
pub const KINDS: &[&str] = &[
    "site",
    "host",
    "device",
    "network",
    "uplink",
    "interface",
    "system",
    "service",
    "credential",
    "project",
    "runbook",
    "document",
    "component",
];
impl Data {
    pub fn validate(&self) -> Result<()> {
        self.check_compute()?;
        self.check_interface()?;
        self.check_urls()?;
        need(
            good_id(&self.id)
                && !self.name.trim().is_empty()
                && self.name.len() <= 240
                && self.text.len() <= 1_000_000,
            "invalid_item",
        )?;
        need(
            KINDS.contains(&self.kind.as_str()) || WORK.contains(&self.kind.as_str()),
            "kind",
        )?;
        need(
            self.fields.len() <= 100
                && self.fields.iter().all(|(k, v)| {
                    good_id(k)
                        && v.len() < 64000
                        && ![
                            "password",
                            "secret",
                            "token",
                            "apikey",
                            "privatekey",
                            "api_key",
                        ]
                        .contains(&k.to_lowercase().as_str())
                }),
            "field",
        )?;
        if let Some(mode) = self.fields.get("address_mode") {
            need(
                matches!(mode.as_str(), "dynamic" | "reserved" | "static" | "unknown"),
                "field",
            )?;
        }
        if let Some(date) = self.fields.get("installed_at") {
            need(
                chrono::NaiveDate::parse_from_str(date, "%Y-%m-%d").is_ok(),
                "field",
            )?;
        }
        let mut ids = Set::new();
        for ep in &self.endpoints {
            need(
                good_id(&ep.id)
                    && ep.kind.len() <= 64
                    && ep.kind.trim() == ep.kind
                    && !ep.kind.chars().any(char::is_control)
                    && ids.insert(&ep.id)
                    && ["public", "internal", "local", "vpn", "lan", "unknown"]
                        .contains(&ep.scope.as_str()),
                "endpoint",
            )?;
            let url = reqwest::Url::parse(&ep.uri).map_err(|_| "endpoint")?;
            need(
                url.has_host() && url.username().is_empty() && url.password().is_none(),
                "endpoint",
            )?;
        }
        Ok(())
    }
}
#[derive(Serialize, Deserialize, Clone, Default, PartialEq, Debug)]
#[serde(default, deny_unknown_fields)]
pub struct Edge {
    pub id: String,
    pub from: String,
    pub to: String,
    pub kind: String,
    pub note: String,
    pub rewrite: String,
    pub tls: String,
    pub auth: String,
    pub protocol: String,
    pub interface: String,
    pub remote_interface: String,
    pub source: String,
    pub verified_at: String,
    pub prefix: String,
    pub public: String,
    pub internal: String,
    pub source_rev: u64,
    pub target_rev: u64,
}
#[derive(Serialize, Deserialize, Clone, Default)]
pub struct Entry {
    pub data: Data,
    pub owner: String,
    pub rev: u64,
    pub deleted: bool,
    pub modified: String,
}
#[derive(Serialize, Deserialize, Clone, Default)]
pub struct Event {
    pub at: String,
    pub actor: String,
    #[serde(default)]
    pub actor_name: String,
    #[serde(default)]
    pub access: V,
    #[serde(default)]
    pub changes: Map<String, V>,
    #[serde(default)]
    pub imported: bool,
    pub action: String,
    pub target: String,
    pub rev: u64,
    pub detail: V,
}
#[derive(Serialize, Deserialize, Clone, Default, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    pub target: String,
    pub level: String,
    pub tree: bool,
}
#[derive(Serialize, Deserialize, Clone, Default)]
pub struct Account {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub role: String,
    pub active: bool,
    pub password: String,
    pub grants: Vec<Grant>,
    pub rev: u64,
    pub create: bool,
    pub vault: String,
    #[serde(default)]
    pub schema: bool,
    #[serde(default)]
    pub personal: String,
}
#[derive(Serialize, Deserialize, Clone, Default)]
pub struct Token {
    pub id: String,
    pub uid: String,
    pub label: String,
    pub mode: String,
    pub digest: String,
    #[serde(default)]
    pub safe: bool,
    #[serde(default)]
    pub rev: u64,
    pub issued: String,
    pub expires: i64,
}
#[derive(Serialize, Deserialize, Clone, Default)]
pub struct Catalog {
    pub version: u64,
    pub epoch: u64,
    #[serde(default)]
    pub definitions: Map<String, crate::schema::Field>,
    pub users: Map<String, Account>,
    pub tokens: Map<String, Token>,
    pub items: Map<String, Entry>,
    #[serde(default)]
    pub reports: Map<String, crate::projects::Report>,
    pub edges: Map<String, Edge>,
    pub events: Vec<Event>,
    pub observations: Map<String, V>,
    #[serde(default)]
    pub sources: Map<String, crate::sources::Source>,
    #[serde(default)]
    pub disconnected: Map<String, String>,
    #[serde(default)]
    pub last_samples: Map<String, (String, crate::compute::Sample)>,
    #[serde(skip)]
    pub safe_locked: bool,
    #[serde(default)]
    pub safe: crate::safe::Safe,
    #[serde(default)]
    pub references: Map<String, crate::references::Reference>,
    #[serde(default)]
    pub schedules: Map<String, Map<String, V>>,
    pub receipts: Map<String, (String, V)>,
}
#[derive(Clone)]
pub struct Actor {
    pub uid: String,
    pub mode: String,
    pub session: bool,
    pub access: V,
}
impl Catalog {
    pub fn admin(&self, a: &Actor) -> bool {
        self.users[&a.uid].role == "admin" && matches!(a.mode.as_str(), "manage" | "full")
    }
    pub fn can_create(&self, a: &Actor) -> bool {
        let u = &self.users[&a.uid];
        !matches!(a.mode.as_str(), "read" | "schema")
            && (u.create || ["admin", "editor"].contains(&u.role.as_str()))
    }
    pub fn level(&self, a: &Actor, i: &str) -> u8 {
        let Some(e) = self.items.get(i) else { return 0 };
        if e.deleted {
            return 0;
        }
        let u = &self.users[&a.uid];
        let mut n = match u.role.as_str() {
            "admin" => 4,
            "editor" => 3,
            "reader" => 1,
            _ => 0,
        };
        if e.owner == a.uid {
            n = 4
        }
        if n < 4 {
            let mut p = i;
            for _ in 0..=self.items.len() {
                for g in &u.grants {
                    if g.target == p && (p == i || g.tree) {
                        n = n.max(match g.level.as_str() {
                            "edit" => 3,
                            "manage" => 4,
                            "comment" => 2,
                            "read" => 1,
                            _ => 0,
                        })
                    }
                }
                let Some(r) = self.items.get(p) else { break };
                if r.data.parent.is_empty() {
                    break;
                }
                p = &r.data.parent;
            }
        }
        n.min(match a.mode.as_str() {
            "read" | "schema" => 1,
            "write" if u.role == "admin" => 3,
            _ => 4,
        })
    }
    pub fn event(&mut self, a: &Actor, action: &str, target: &str, rev: u64, detail: V) {
        self.events.push(Event {
            at: now(),
            actor: a.uid.clone(),
            actor_name: self
                .users
                .get(&a.uid)
                .map(|u| u.name.clone())
                .unwrap_or_default(),
            access: a.access.clone(),
            changes: Map::new(),
            imported: false,
            action: action.into(),
            target: target.into(),
            rev,
            detail,
        })
    }
    pub fn check(&self) -> Result<()> {
        need(self.version == 1, "version")?;
        for (k, w) in &self.safe.areas {
            need(
                k == &w.id
                    && good_id(k)
                    && !w.name.is_empty()
                    && w.members.iter().all(|(uid, right)| {
                        self.users.contains_key(uid) && matches!(right.as_str(), "read" | "write")
                    }),
                "safe",
            )?;
        }
        for (k, r) in &self.safe.records {
            need(
                r.area.is_empty() || self.safe.areas.contains_key(&r.area),
                "safe",
            )?;
            need(
                k == &r.id
                    && good_id(k)
                    && self.users.contains_key(&r.manager)
                    && self.users.contains_key(&r.principal)
                    && self.items.get(&r.target).is_some_and(|o| !o.deleted),
                "safe",
            )?;
        }
        for (k, r) in &self.references {
            need(
                k == &r.id
                    && r.valid()
                    && self.users.contains_key(&r.principal)
                    && self.items.get(&r.target).is_some_and(|o| !o.deleted),
                "reference",
            )?;
        }
        for (k, f) in &self.definitions {
            need(k == &f.key && f.rev > 0, "field")?;
            f.validate()?
        }
        for (key, r) in &self.reports {
            need(
                key == &r.id && self.items.get(&r.target).is_some_and(|e| !e.deleted),
                "report",
            )?;
        }
        for (key, e) in &self.items {
            if e.deleted {
                continue;
            }
            let d = &e.data;
            d.validate()?;
            if matches!(d.kind.as_str(), "interface" | "uplink") {
                let owner = &self.items.get(&d.parent).ok_or("parent")?.data.kind;
                need(
                    if d.kind == "uplink" {
                        owner == "site"
                    } else {
                        matches!(owner.as_str(), "host" | "device" | "system")
                    },
                    "parent",
                )?;
            }
            self.validate_fields(d)?;
            need(
                &d.id == key && self.users.contains_key(&e.owner),
                "invalid_item",
            )?;
            let mut p = d.parent.as_str();
            let mut ancestors = Set::new();
            while !p.is_empty() {
                need(ancestors.insert(p) && ancestors.len() <= 100, "cycle")?;
                let r = self.items.get(p).filter(|r| !r.deleted).ok_or("parent")?;
                if WORK.contains(&d.kind.as_str()) && p == d.parent {
                    need(r.data.kind == "project", "project")?
                }
                p = &r.data.parent;
            }
            if WORK.contains(&d.kind.as_str()) {
                need(!d.parent.is_empty(), "project")?
            }
        }
        let mut memberships = Set::new();
        for (key, l) in &self.edges {
            need(good_id(&l.id) && &l.id == key && l.from != l.to, "edge")?;
            let f = self
                .items
                .get(&l.from)
                .filter(|r| !r.deleted)
                .ok_or("edge")?;
            let t = self.items.get(&l.to).filter(|r| !r.deleted).ok_or("edge")?;
            need(
                [
                    "hosts",
                    "attached_to",
                    "uplinks_to",
                    "member_of",
                    "gateway",
                    "reserved_by",
                    "routes_via",
                    "related_to",
                    "uses",
                    "depends_on",
                    "supports",
                    "feeds",
                    "exposes",
                    "documents",
                    "operations_runbook_for",
                    "applies_to",
                    "blocked_by",
                    "evidence_for",
                    "implements",
                    "informed_by",
                    "precedes",
                    "supersedes",
                    "cites",
                    "via",
                    "runs_on",
                    "tunnel_to",
                    "routes_to",
                    "peers_with",
                    "registered_with",
                    "passed_through_to",
                    "integrated_with",
                    "communicates_via",
                ]
                .contains(&l.kind.as_str()),
                "edge",
            )?;
            if matches!(l.kind.as_str(), "member_of" | "attached_to") {
                need(
                    !f.data
                        .nic
                        .as_ref()
                        .is_some_and(|n| n.connection == "unused")
                        && !t
                            .data
                            .nic
                            .as_ref()
                            .is_some_and(|n| n.connection == "unused"),
                    "unused",
                )?;
            }
            match l.kind.as_str() {
                "routes_via" | "routes_to" => {
                    need(l.prefix.parse::<IpNet>().is_ok(), "prefix")?;
                    need(l.kind != "routes_to" || t.data.kind == "network", "edge")?
                }
                "member_of" => need(
                    t.data.kind == "network"
                        && (f.data.kind != "interface" || memberships.insert(&l.from)),
                    "edge",
                )?,
                "gateway" => need(
                    matches!(f.data.kind.as_str(), "network" | "interface")
                        && matches!(
                            t.data.kind.as_str(),
                            "device" | "host" | "system" | "interface"
                        ),
                    "edge",
                )?,
                "attached_to" if f.data.nic.is_some() || t.data.nic.is_some() => {
                    need(f.data.nic.is_some() && t.data.nic.is_some(), "edge")?
                }
                "uplinks_to" if t.data.kind == "uplink" => need(
                    matches!(
                        f.data.kind.as_str(),
                        "network" | "host" | "system" | "device" | "interface"
                    ),
                    "edge",
                )?,
                "operations_runbook_for" => need(
                    f.data.kind == "runbook"
                        && ["service", "system", "host"].contains(&t.data.kind.as_str()),
                    "edge",
                )?,
                "via" => need(
                    f.data.kind == "service"
                        && f.data
                            .endpoints
                            .iter()
                            .any(|e| e.id == l.public && e.scope == "public")
                        && f.data.endpoints.iter().any(|e| {
                            e.id == l.internal
                                && ["internal", "lan", "local", "vpn"].contains(&e.scope.as_str())
                        }),
                    "pair",
                )?,
                "evidence_for" => need(
                    t.data.kind == "requirement"
                        && f.data.kind == "evidence"
                        && !l.note.trim().is_empty(),
                    "evidence",
                )?,
                _ => (),
            }
            if matches!(l.kind.as_str(), "cites" | "evidence_for" | "informed_by") {
                need(l.source_rev > 0 && l.target_rev > 0, "revision")?
            }
            need(l.source_rev <= f.rev && l.target_rev <= t.rev, "revision")?;
        }
        Ok(())
    }
    pub fn visible_one(&self, a: &Actor, i: &str) -> Option<V> {
        let r = self.items.get(i)?;
        let level = self.level(a, i);
        if level == 0 {
            return None;
        }
        let mut d = r.data.clone();
        if self.level(a, &d.parent) == 0 {
            d.parent.clear()
        }
        Some(
            json!({"data":d,"rev":r.rev,"level":level,"modified":r.modified,"observations":self.observations.get(i),"checks": self.checks(i),"sync":self.provider_facts(a,i)}),
        )
    }
    pub fn visible(&self, a: &Actor) -> Map<String, V> {
        self.items
            .keys()
            .filter_map(|i| self.visible_one(a, i).map(|r| (i.clone(), r)))
            .collect()
    }
    pub fn links(&self, a: &Actor) -> Vec<&Edge> {
        self.edges
            .values()
            .filter(|l| self.level(a, &l.from) > 0 && self.level(a, &l.to) > 0)
            .collect()
    }
    pub fn history<'a>(
        &'a self,
        a: &'a Actor,
        i: &'a str,
        audit: bool,
    ) -> impl Iterator<Item = V> + 'a {
        self.events
            .iter()
            .rev()
            .filter(move |e| {
                if audit {
                    self.admin(a) && (i.is_empty() || i == e.target)
                } else {
                    self.level(a, &e.target) > 0 && (i.is_empty() || i == e.target)
                }
            })
            .filter_map(move |e| {
                if !audit
                    && (e.action.starts_with("account.")
                        || e.action.starts_with("vault.")
                        || e.action.starts_with("schema.")
                        || e.action.starts_with("reference.")
                        || e.action.starts_with("source.")
                        || e.action.starts_with("safe."))
                {
                    return None;
                }
                let mut v = json!(e);
                if !audit {
                    if e.access["kind"] == "source" && !self.admin(a) {
                        v["access"] = json!({"kind":"source"});
                    }
                    if e.action.starts_with("report.") && !self.can_report(a, &e.target, 1) {
                        return None;
                    }
                    if e.action == "link" || e.action == "unlink" {
                        let other = s(&e.detail, "to");
                        if self.level(a, other) == 0 {
                            return None;
                        }
                    }
                    if let Some(parent) = v["detail"]["parent"].as_str() {
                        if self.level(a, parent) == 0 {
                            v["detail"]["parent"] = json!("")
                        }
                    }
                }
                v["actor_id"] = json!(e.actor);
                v["actor"] = json!(self.event_name(e));
                Some(v)
            })
    }
    pub fn trace(&self, a: &Actor, v: &V) -> Result<V> {
        if !s(v, "to").is_empty() {
            return self.shortest(a, v);
        }
        let root = s(v, "id");
        need(self.level(a, root) > 0, "missing")?;
        let edges = self.links(a);
        if !s(v, "ip").is_empty() {
            let ip = s(v, "ip")
                .parse::<std::net::IpAddr>()
                .map_err(|_| "prefix")?;
            let routes: Vec<_> = edges
                .iter()
                .filter_map(|l| {
                    if !matches!(l.kind.as_str(), "routes_via" | "routes_to") || l.from != root {
                        return None;
                    }
                    let net = l.prefix.parse::<IpNet>().ok()?;
                    net.contains(&ip).then_some((net.prefix_len(), l))
                })
                .collect();
            let longest = routes.iter().map(|x| x.0).max();
            return Ok(
                json!({"routes":routes.iter().filter(|x|Some(x.0)==longest).map(|x|x.1).collect::<Vec<_>>()}),
            );
        }
        let graph = self.graph(a);
        Ok(self.walk(
            &graph,
            root,
            num(v, "depth").clamp(1, 8),
            60,
            s(v, "kind"),
            s(v, "direction"),
        ))
    }
}
