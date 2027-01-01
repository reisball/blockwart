//! Inventory facts only. Resolve ownership and links after access filtering.
use crate::model::*;
use ipnet::IpNet;
use serde::{Deserialize, Serialize};
use serde_json::{Value as V, json};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

pub const TYPES: &[&str] = &[
    "unknown",
    "physical",
    "virtual",
    "bridge",
    "switch_port",
    "vlan",
    "tunnel",
];
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Nic {
    #[serde(rename = "type")]
    pub typ: String,
    pub mac: Option<String>,
    pub addresses: Option<Vec<String>>,
    pub assignment: String,
    pub tagged: Option<String>,
    pub untagged: Option<Untagged>,
    pub pvid: Option<u16>,
    pub connection: String,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(untagged)]
pub enum Untagged {
    Vlan(u16),
    Mode(String),
}
impl Data {
    pub fn check_interface(&self) -> Result<()> {
        need(
            (self.kind == "interface") == self.nic.is_some(),
            "interface",
        )?;
        if matches!(self.kind.as_str(), "interface" | "uplink") {
            need(self.endpoints.is_empty(), "endpoint")?;
        }
        let Some(n) = &self.nic else { return Ok(()) };
        need(
            TYPES.contains(&n.typ.as_str())
                && matches!(
                    n.assignment.as_str(),
                    "" | "unknown" | "none" | "dhcp" | "reserved" | "static" | "slaac" | "mixed"
                )
                && matches!(n.connection.as_str(), "" | "unknown" | "unused"),
            "interface",
        )?;
        if let Some(mac) = n.mac.as_deref().filter(|s| !s.is_empty()) {
            need(
                mac.split(':').count() == 6
                    && mac
                        .split(':')
                        .all(|p| p.len() == 2 && p.bytes().all(|b| b.is_ascii_hexdigit())),
                "mac",
            )?;
        }
        if let Some(addresses) = &n.addresses {
            let mut seen = BTreeSet::new();
            need(
                addresses.len() <= 64 && (n.assignment != "none" || addresses.is_empty()),
                "address",
            )?;
            for raw in addresses {
                let addr = raw.parse::<IpNet>().map_err(|_| "address")?;
                need(seen.insert(addr.addr()), "address")?;
            }
        }
        let tags = match n.tagged.as_deref().filter(|s| !s.is_empty()) {
            Some(s) => crate::schema::vlan_ids(s)?,
            None => BTreeSet::new(),
        };
        match &n.untagged {
            Some(Untagged::Vlan(id)) => {
                need((1..=4094).contains(id) && !tags.contains(id), "vlans")?
            }
            Some(Untagged::Mode(mode)) => need(matches!(mode.as_str(), "plain" | "none"), "vlans")?,
            None => (),
        }
        need(n.pvid.is_none_or(|id| (1..=4094).contains(&id)), "vlans")?;
        Ok(())
    }
}

impl Catalog {
    // A small convenience layer over link. Omitted keys preserve all existing
    // metadata. Never replace an invisible or ambiguous set of outgoing links.
    pub fn wire(&mut self, a: &Actor, i: &str, w: &V, rev: u64) -> Result<()> {
        let options = w.as_object().ok_or("format")?;
        let nic = self.items[i].data.kind == "interface";
        need(nic || self.items[i].data.kind == "network", "edge")?;
        let mut add = vec![];
        let mut remove = vec![];
        for (kind, val) in options {
            if kind == "base" {
                continue;
            }
            let to = val.as_str().ok_or("format")?;
            need(
                match kind.as_str() {
                    "member_of" | "attached_to" => nic,
                    "gateway" => true,
                    "uplinks_to" => {
                        !nic && (to.is_empty()
                            || (self.level(a, to) > 0 && self.items[to].data.kind == "uplink"))
                    }
                    _ => false,
                },
                "edge",
            )?;
            let mut old = self
                .edges
                .values()
                .filter(|l| l.from == i && &l.kind == kind);
            if let Some(e) = old.next() {
                need(self.level(a, &e.to) > 0 && old.next().is_none(), "conflict")?;
                if e.to == to {
                    continue;
                }
                remove.push(e.id.clone());
            }
            if !to.is_empty() {
                add.push(json!({"from":i,"to":to,"kind":kind}));
            }
        }
        let base = self.link_hash(a, i);
        need(rev == 0 || s(w, "base") == base, "conflict")?;
        self.mutate(
            a,
            "link",
            &json!({"bases":{(i):base},"remove":remove,"add":add}),
        )?;
        Ok(())
    }
    pub fn topology(&self, a: &Actor, i: &str) -> V {
        let mut out: BTreeMap<&str, Vec<&Edge>> = BTreeMap::new();
        let mut incoming: BTreeMap<&str, Vec<&Edge>> = BTreeMap::new();
        for edge in self.links(a) {
            out.entry(&edge.from).or_default().push(edge);
            incoming.entry(&edge.to).or_default().push(edge);
        }
        let brief = |key: &str| {
            let d = &self.items[key].data;
            json!({"id":key,"name":d.name,"kind":d.kind})
        };
        let targets = |key: &str, kind: &str| {
            out.get(key)
                .into_iter()
                .flatten()
                .filter(|e| e.kind == kind)
                .map(|e| brief(&e.to))
                .collect::<Vec<_>>()
        };
        let routes = |key: &str| {
            out.get(key)
                .into_iter()
                .flatten()
                .filter(|e| matches!(e.kind.as_str(), "routes_to" | "routes_via"))
                .map(|e| json!({"target":brief(&e.to),"prefix":e.prefix,"kind":e.kind}))
                .collect::<Vec<_>>()
        };
        let member = |key: &str| {
            let d = &self.items[key].data;
            let mut v = brief(key);
            v["nic"] = json!(d.nic);
            v["owner"] = if self.level(a, &d.parent) > 0 {
                brief(&d.parent)
            } else {
                V::Null
            };
            v
        };
        let site = self.items[i].data.kind == "site";
        let mut networks = vec![];
        let mut interfaces = vec![];
        let mut uplinks = vec![];
        for (key, entry) in &self.items {
            let d = &entry.data;
            if (key != i && d.parent != i) || self.level(a, key) == 0 {
                continue;
            }
            match d.kind.as_str() {
                "network" if key == i || site => {
                    let members = incoming
                        .get(key.as_str())
                        .into_iter()
                        .flatten()
                        .filter(|e| e.kind == "member_of" && self.items[&e.from].data.nic.is_some())
                        .map(|e| member(&e.from))
                        .collect::<Vec<_>>();
                    let uplinks: Vec<_> = targets(key, "uplinks_to")
                        .into_iter()
                        .filter(|t| t["kind"] == "uplink")
                        .collect();
                    networks.push(json!({
                       "id":key, "name":d.name, "prefix":d.fields.get("prefix"),
                       "gateways":targets(key,"gateway"), "uplinks":uplinks, "members":members
                    }));
                }
                "uplink" => uplinks.push(json!({"id":key,"name":d.name,"isp":d.fields.get("isp")})),
                "interface" => {
                    let mut row = member(key);
                    row["networks"] = json!(targets(key, "member_of"));
                    row["gateways"] = json!(targets(key, "gateway"));
                    row["routes"] = json!(routes(key));
                    let mut queue = VecDeque::from([(key.as_str(), 0)]);
                    let mut seen = BTreeSet::from([key.as_str()]);
                    let mut path = vec![];
                    let mut ambiguous = false;
                    let mut limited = false;
                    'walk: while let Some((cur, depth)) = queue.pop_front() {
                        let mut count = 0;
                        for e in out
                            .get(cur)
                            .into_iter()
                            .flatten()
                            .filter(|l| l.kind == "attached_to")
                        {
                            if path.len() == 32 {
                                limited = true;
                                break 'walk;
                            }
                            count += 1;
                            let fresh = seen.insert(&e.to);
                            ambiguous |= count > 1 || !fresh;
                            let mut hop = brief(&e.to);
                            if let Some(peer) = &self.items[&e.to].data.nic {
                                hop["type"] = json!(peer.typ);
                                hop["tagged"] = json!(peer.tagged);
                                hop["untagged"] = json!(peer.untagged);
                                hop["pvid"] = json!(peer.pvid);
                            }
                            hop["from"] = json!(cur);
                            hop["depth"] = json!(depth + 1);
                            path.push(hop);
                            if fresh {
                                queue.push_back((&e.to, depth + 1));
                            }
                        }
                    }
                    row["path"] = json!(path);
                    row["ambiguous"] = json!(ambiguous);
                    row["limited"] = json!(limited);
                    row["attached"] = json!(
                        incoming
                            .get(key.as_str())
                            .into_iter()
                            .flatten()
                            .filter(|e| e.kind == "attached_to")
                            .map(|e| brief(&e.from))
                            .collect::<Vec<_>>()
                    );
                    interfaces.push(row);
                }
                _ => (),
            }
        }
        let incoming_tunnels = incoming
            .get(i)
            .into_iter()
            .flatten()
            .filter(|e| e.kind == "tunnel_to")
            .map(|e| brief(&e.from))
            .collect::<Vec<_>>();
        json!({"networks":networks,"interfaces":interfaces,"uplinks":uplinks,
               "routes":routes(i),"tunnels":targets(i,"tunnel_to"),"incoming_tunnels":incoming_tunnels})
    }
}
