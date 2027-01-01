use super::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reference {
    pub id: String,
    pub target: String,
    pub principal: String,
    pub store: String,
    pub method: String,
    pub locator: String,
    pub rev: u64,
}
impl Reference {
    pub fn valid(&self) -> bool {
        good_id(&self.id)
            && self.rev > 0
            && matches!(
                self.store.as_str(),
                "credential_safe" | "vaultwarden" | "openbao" | "other"
            )
            && matches!(
                self.method.as_str(),
                "ssh_public_key" | "certificate" | "login" | "api" | "other"
            )
            && (1..=240).contains(&self.locator.len())
            && self
                .locator
                .chars()
                .all(|c| c.is_alphanumeric() || " _./-".contains(c))
            && !self.locator.contains("PRIVATE KEY")
            && !self.locator.starts_with("bw_")
            && !self.locator.starts_with("ssh-")
            && !self.locator.contains("..")
    }
}
impl Catalog {
    pub fn access(&self, a: &Actor, i: &str, detail: bool) -> V {
        let mut own = vec![];
        let mut others = BTreeSet::new();
        let manages = self.level(a, i) >= 4;
        if self.level(a, i) > 0 && a.mode != "schema" {
            for r in self.references.values().filter(|r| r.target == i) {
                if r.principal == a.uid {
                    own.push(r)
                } else if manages && let Some(u) = self.users.get(&r.principal) {
                    others.insert(u.name.as_str());
                }
            }
        }
        let mut local = vec![];
        if self.level(a, i) > 0 && a.mode != "schema" {
            for r in self.safe.records.values().filter(|r| r.target == i) {
                if r.assigned(&a.uid, self) {
                    local.push(json!({"store":"local","id":r.id,"label":r.label,"rev":r.rev}));
                }
                if manages {
                    for u in self
                        .users
                        .values()
                        .filter(|u| u.active && u.id != a.uid && r.assigned(&u.id, self))
                    {
                        if self.level(
                            &Actor {
                                uid: u.id.clone(),
                                ..a.clone()
                            },
                            i,
                        ) > 0
                        {
                            others.insert(u.name.as_str());
                        }
                    }
                }
            }
        }
        let mut out = json!({"documented":!own.is_empty()||!local.is_empty(),"others":others});
        if detail {
            out["local"] = json!(local);
        }
        if detail {
            out["own"] = json!(own);
        }
        out
    }
    pub fn reference(&mut self, a: &Actor, v: &V) -> Result<V> {
        let target = s(v, "id");
        need(
            self.level(a, target) >= 3
                && v.as_object().is_some_and(|obj| {
                    obj.keys().all(|k| {
                        matches!(
                            k.as_str(),
                            "id" | "key"
                                | "principal"
                                | "reference"
                                | "rev"
                                | "remove"
                                | "store"
                                | "method"
                                | "locator"
                                | "preview"
                        )
                    })
                }),
            "forbidden",
        )?;
        let uid = v["principal"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or(&a.uid);
        let rid = s(v, "reference");
        let new = rid.is_empty();
        need(uid == a.uid || (new && self.admin(a)), "forbidden")?;
        need(
            self.users.get(uid).is_some_and(|u| u.active)
                && self.level(
                    &Actor {
                        uid: uid.to_owned(),
                        ..a.clone()
                    },
                    target,
                ) > 0,
            "grant",
        )?;
        let rev = num(v, "rev");
        if !new {
            let current = self
                .references
                .get(rid)
                .filter(|r| r.target == target && r.principal == a.uid)
                .ok_or("missing")?;
            need(current.rev == rev, "conflict")?;
        } else {
            need(rev == 0 && v["remove"] != true, "conflict")?;
        }
        let key = if new { id() } else { rid.to_string() };
        let action = if v["remove"] == true {
            self.references.remove(&key);
            "reference.remove"
        } else {
            let r = Reference {
                id: key.clone(),
                target: target.into(),
                principal: uid.into(),
                store: s(v, "store").into(),
                method: s(v, "method").into(),
                locator: s(v, "locator").trim().into(),
                rev: rev + 1,
            };
            need(r.valid(), "reference")?;
            need(
                !self.references.values().any(|e| {
                    e.id != key
                        && e.principal == uid
                        && e.target == target
                        && e.method == r.method
                        && e.store == r.store
                        && e.locator == r.locator
                }),
                "duplicate",
            )?;
            self.references.insert(key.clone(), r);
            if new {
                "reference.add"
            } else {
                "reference.update"
            }
        };
        self.event(a, action, target, 0, json!({"principal":uid}));
        Ok(json!({"id":target,"rev":rev+1,"reference":if uid==a.uid{json!(key)}else{V::Null}}))
    }
    pub fn infrastructure(&self, a: &Actor, i: &str) -> V {
        let d = &self.items[i].data;
        let mut links = vec![];
        for l in self.links(a).into_iter().filter(|l| {
            (l.from == i || l.to == i)
                && matches!(
                    l.kind.as_str(),
                    "reserved_by"
                        | "tunnel_to"
                        | "member_of"
                        | "gateway"
                        | "uplinks_to"
                        | "routes_via"
                        | "routes_to"
                        | "registered_with"
                )
        }) {
            let other = if l.from == i { &l.to } else { &l.from };
            let event =
                self.events.iter().rev().find(|e| {
                    e.action == "link" && e.target == l.from && s(&e.detail, "id") == l.id
                });
            links.push(json!({"relation":l.kind,"from":l.from,"to":l.to,"other":self.brief(other),"protocol":l.protocol,"verified_at":l.verified_at,"recorded_at":event.map(|e|&e.at),"by":event.map(|e|self.event_name(e)),"imported":event.map(|e|e.imported)}));
        }
        let created = self
            .events
            .iter()
            .find(|e| e.action == "create" && e.target == i);
        json!({"created_at":created.map(|e|&e.at),"created_by":created.map(|e|self.event_name(e)),"imported":created.map(|e|e.imported),"installed_at":d.fields.get("installed_at"),"address":d.fields.get("address"),"address_mode":d.fields.get("address_mode"),"connections":links})
    }
}
