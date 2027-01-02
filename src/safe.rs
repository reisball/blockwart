use super::*;
use chacha20poly1305::{
    KeyInit, XChaCha20Poly1305, XNonce,
    aead::{Aead, Payload},
};
use rand::RngCore;
use serde::{Deserialize, Serialize};
use zeroize::Zeroizing;
type Key = Zeroizing<[u8; 32]>;

#[derive(Serialize, Deserialize, Clone, Default)]
pub struct Safe {
    #[serde(default)]
    pub areas: Map<String, Area>,
    salt: [u8; 16],
    check: Option<Sealed>,
    pub records: Map<String, Record>,
}
#[derive(Serialize, Deserialize, Clone)]
struct Sealed {
    nonce: [u8; 24],
    bytes: Vec<u8>,
}
#[derive(Serialize, Deserialize, Clone)]
pub struct Area {
    pub id: String,
    pub name: String,
    pub rev: u64,
    pub members: Map<String, String>,
}
#[derive(Serialize, Deserialize, Clone)]
pub struct Record {
    #[serde(default)]
    pub area: String,
    pub id: String,
    pub target: String,
    pub label: String,
    pub principal: String,
    pub manager: String,
    pub rev: u64,
    changed: String,
    body: Sealed,
}
impl Record {
    fn aad(&self) -> String {
        json!([
            "blockwart.local.v1",
            self.id,
            self.area,
            self.target,
            self.label,
            self.principal,
            self.manager,
            self.rev,
            self.changed
        ])
        .to_string()
    }

    pub fn assigned(&self, uid: &str, c: &Catalog) -> bool {
        if self.area.is_empty() {
            self.principal == uid && !c.users[uid].personal.is_empty()
        } else {
            c.safe
                .areas
                .get(&self.area)
                .is_some_and(|area| area.members.contains_key(uid))
        }
    }
    fn visible(&self, a: &Actor, c: &Catalog) -> bool {
        let delegated = self.area.is_empty()
            && self.manager != self.principal
            && self.manager == a.uid
            && c.admin(a);
        (delegated || self.assigned(&a.uid, c)) && c.level(a, &self.target) > 0
    }
    fn editable(&self, a: &Actor, c: &Catalog) -> bool {
        if matches!(a.mode.as_str(), "read" | "schema") || !self.visible(a, c) {
            return false;
        }
        if self.area.is_empty() {
            (self.principal == a.uid && c.users[&a.uid].personal == "write")
                || (self.manager == a.uid && self.principal != a.uid && c.admin(a))
        } else {
            c.safe.areas[&self.area]
                .members
                .get(&a.uid)
                .is_some_and(|l| l == "write")
        }
    }
}
fn derive(pass: &str, salt: &[u8; 16]) -> Result<Key> {
    need((16..=512).contains(&pass.len()), "passphrase")?;
    let mut k = Zeroizing::new([0u8; 32]);
    let params = argon2::Params::new(65536, 3, 1, Some(32)).map_err(|_| "safe")?;
    argon2::Argon2::new(argon2::Algorithm::Argon2id, argon2::Version::V0x13, params)
        .hash_password_into(pass.as_bytes(), salt, &mut k[..])
        .map_err(|_| "safe")?;
    Ok(k)
}
fn encrypt(key: &Key, aad: &str, value: &[u8]) -> Result<Sealed> {
    let mut nonce = [0u8; 24];
    rand::rngs::OsRng.fill_bytes(&mut nonce);
    let cipher = XChaCha20Poly1305::new_from_slice(&key[..]).map_err(|_| "safe")?;
    let bytes = cipher
        .encrypt(
            &XNonce::from(nonce),
            Payload {
                msg: value,
                aad: aad.as_bytes(),
            },
        )
        .map_err(|_| "safe")?;
    Ok(Sealed { nonce, bytes })
}
fn decrypt(key: &Key, aad: &str, sealed: &Sealed) -> Result<Zeroizing<Vec<u8>>> {
    let cipher = XChaCha20Poly1305::new_from_slice(&key[..]).map_err(|_| "safe")?;
    cipher
        .decrypt(
            &XNonce::from(sealed.nonce),
            Payload {
                msg: &sealed.bytes,
                aad: aad.as_bytes(),
            },
        )
        .map(Zeroizing::new)
        .map_err(|_| "safe")
}
impl Server {
    // The target ID participates in authenticated encryption. Require normal wallet write
    // rights and re-seal changed records only on the transactional apply path.
    pub(super) fn move_wallet_entries(
        &self,
        a: &Actor,
        c: &mut Catalog,
        from: &str,
        to: &str,
        apply: bool,
    ) -> Result<usize> {
        let mut count = 0;
        for r in c.safe.records.values_mut().filter(|r| r.target == from) {
            need(r.editable(a, &self.catalog), "adoption_wallet")?;
            if apply {
                let key = self.safe_key.as_ref().ok_or("locked")?;
                let bytes = decrypt(key, &r.aad(), &r.body)?;
                r.target = to.into();
                r.rev += 1;
                r.changed = now();
                r.body = encrypt(key, &r.aad(), &bytes)?;
            }
            count += 1;
        }
        Ok(count)
    }
    pub(super) fn source_header(
        &self,
        owner: &str,
        entry: &str,
        target: &str,
    ) -> Result<reqwest::header::HeaderValue> {
        let r = self
            .catalog
            .safe
            .records
            .get(entry)
            .filter(|r| {
                r.target == target
                    && r.area.is_empty()
                    && r.principal == owner
                    && r.manager == owner
                    && r.assigned(owner, &self.catalog)
            })
            .ok_or("forbidden")?;
        let key = self.safe_key.as_ref().ok_or("locked")?;
        let bytes = decrypt(key, &r.aad(), &r.body)?;
        let value = std::str::from_utf8(&bytes).map_err(|_| "safe")?.trim();
        let body = value.strip_prefix("PVEAPIToken=").unwrap_or(value);
        let (prefix, secret) = body.split_once('=').ok_or("source_token")?;
        need(
            prefix.contains('@')
                && prefix.contains('!')
                && !secret.is_empty()
                && !body.chars().any(|c| c.is_whitespace() || c.is_control()),
            "source_token",
        )?;
        let auth = Zeroizing::new(format!("PVEAPIToken={body}"));
        let mut h = reqwest::header::HeaderValue::from_str(&auth).map_err(|_| "source_token")?;
        h.set_sensitive(true);
        Ok(h)
    }
    pub(super) async fn safe_action(&mut self, a: &Actor, v: &V) -> Result<V> {
        need(
            (a.session || a.access["safe"] == true) && v["preview"] != true,
            "forbidden",
        )?;
        let mode = s(v, "mode");

        if mode == "area" {
            let mut c = self.catalog.clone();
            need(c.admin(a), "forbidden")?;
            let old = s(v, "area");
            let key = if old.is_empty() { id() } else { old.to_owned() };
            let rev = if old.is_empty() {
                0
            } else {
                c.safe.areas.get(old).ok_or("missing")?.rev
            };
            need(v["rev"].as_u64() == Some(rev), "conflict")?;
            let name = s(v, "name").trim();
            let members: Map<String, String> = parse(v["members"].clone())?;
            need(
                !name.is_empty() && name.len() <= 90 && members.values().any(|r| r == "write"),
                "grant",
            )?;
            need(
                !c.safe
                    .areas
                    .values()
                    .any(|w| w.id != key && w.name.to_lowercase() == name.to_lowercase()),
                "duplicate",
            )?;
            let before = c.safe.areas.get(&key).map(|w| w.members.clone());
            c.safe.areas.insert(
                key.clone(),
                Area {
                    id: key.clone(),
                    name: name.into(),
                    rev: rev + 1,
                    members: members.clone(),
                },
            );
            c.check()?;
            c.event(
                a,
                "safe.area",
                "",
                0,
                json!({"area":key,"rev":rev+1,"before":before,"members":members}),
            );
            self.commit(c).await?;
            return Ok(json!({"area":key,"rev":rev+1}));
        }
        if mode == "list" {
            let c = &self.catalog;
            let areas:Vec<_>=c.safe.areas.values().filter(|w|c.admin(a)||w.members.contains_key(&a.uid)).map(|w|json!({"area":w.id,"name":w.name,"rev":w.rev,"right":w.members.get(&a.uid),"members":if c.admin(a){json!(w.members)}else{V::Null}})).collect();
            let entries:Vec<_>=c.safe.records.values().filter(|r|r.visible(a,c) && (s(v,"id").is_empty()||r.target==s(v,"id"))).map(|r|{
                json!({"entry":r.id,"id":r.target,"label":r.label,"rev":r.rev,"changed":r.changed,"principal":if r.area.is_empty(){&c.users[&r.principal].name}else{&c.safe.areas[&r.area].name},"area":r.area,"manager":c.users[&r.manager].name,"mine":r.assigned(&a.uid,c),"editable":r.editable(a,c)})
            }).collect();
            return Ok(
                json!({"initialized":c.safe.check.is_some(),"locked":self.safe_key.is_none(),"entries":entries,"areas":areas,"personal":c.users[&a.uid].personal}),
            );
        }
        let mut c = self.catalog.clone();
        if matches!(mode, "initialize" | "unlock" | "lock") {
            need(
                c.admin(a) && (a.session || v["confirmed"] == true),
                "forbidden",
            )?;
            let key = if mode == "lock" {
                None
            } else {
                let fresh = c.safe.check.is_none();
                need(
                    fresh == (mode == "initialize") && self.safe_key.is_none(),
                    "conflict",
                )?;
                if fresh {
                    rand::rngs::OsRng.fill_bytes(&mut c.safe.salt);
                }
                let key = derive(s(v, "passphrase"), &c.safe.salt)?;
                if let Some(check) = &c.safe.check {
                    if decrypt(&key, "check-v1", check).is_err() {
                        c.event(a, "safe.unlock_failed", "", 0, V::Null);
                        self.commit(c).await?;
                        return Err("passphrase");
                    }
                } else {
                    c.safe.check = Some(encrypt(&key, "check-v1", b"Blockwart")?);
                }
                Some(key)
            };
            c.event(a, &format!("safe.{mode}"), "", 0, V::Null);
            self.commit(c).await?;
            self.catalog.safe_locked = key.is_none();
            // Even a quick lock/unlock invalidates a provider request already in flight.
            self.safe_epoch += 1;
            self.safe_key = key;
            return Ok(json!({"ok":true}));
        }
        let key = self.safe_key.as_ref().ok_or("locked")?;
        let entry = s(v, "entry");
        let target = s(v, "id");
        need(c.level(a, target) > 0, "missing")?;
        let old = c
            .safe
            .records
            .get(entry)
            .filter(|r| r.target == target && r.visible(a, &c))
            .cloned();
        if !entry.is_empty() && old.is_none() {
            c.event(a, "safe.denied", target, 0, V::Null);
            self.commit(c).await?;
            return Err("missing");
        }
        if mode == "read" {
            let r = old.ok_or("missing")?;
            let bytes = decrypt(key, &r.aad(), &r.body)?;
            let value = std::str::from_utf8(&bytes).map_err(|_| "safe")?.to_owned();
            c.event(
                a,
                "safe.read",
                target,
                0,
                json!({"entry":entry,"version":r.rev}),
            );
            self.commit(c).await?;
            return Ok(json!({"value":value,"rev":r.rev}));
        }
        need(
            matches!(mode, "write" | "delete")
                && !matches!(a.mode.as_str(), "read" | "schema")
                && old.as_ref().is_none_or(|r| r.editable(a, &c)),
            "forbidden",
        )?;
        let rev = old.as_ref().map(|r| r.rev).unwrap_or(0);
        need(v["rev"].as_u64() == Some(rev), "conflict")?;
        let record_id = if entry.is_empty() {
            id()
        } else {
            entry.to_owned()
        };
        if mode == "delete" {
            need(old.is_some() && v["confirmed"] == true, "config")?;
            need(
                !c.sources.values().any(|s| s.entry == entry),
                "source_in_use",
            )?;
            c.safe.records.remove(entry);
        } else {
            let area = v["area"]
                .as_str()
                .unwrap_or_else(|| old.as_ref().map(|r| r.area.as_str()).unwrap_or_default());
            need(old.as_ref().is_none_or(|r| r.area == area), "immutable")?;
            let uid = if !area.is_empty() {
                need(
                    c.safe
                        .areas
                        .get(area)
                        .and_then(|w| w.members.get(&a.uid))
                        .is_some_and(|r| r == "write"),
                    "forbidden",
                )?;
                &a.uid
            } else {
                let uid = if s(v, "principal").is_empty() {
                    old.as_ref().map(|r| r.principal.as_str()).unwrap_or(&a.uid)
                } else {
                    s(v, "principal")
                };
                need(old.as_ref().is_none_or(|r| r.principal == uid), "immutable")?;
                need(
                    (uid == a.uid && c.users[uid].personal == "write")
                        || (uid != a.uid && c.admin(a)),
                    "forbidden",
                )?;
                need(
                    c.users
                        .get(uid)
                        .is_some_and(|u| u.active && !u.personal.is_empty())
                        && c.level(
                            &Actor {
                                uid: uid.into(),
                                ..a.clone()
                            },
                            target,
                        ) > 0,
                    "grant",
                )?;
                uid
            };
            let label = s(v, "label").trim();
            let value = s(v, "value");
            need(
                (1..=90).contains(&label.len()) && (1..=64000).contains(&value.len()),
                "field",
            )?;
            need(
                !c.safe.records.values().any(|r| {
                    r.target == target
                        && r.area == area
                        && (!area.is_empty() || r.principal == uid)
                        && r.label == label
                        && r.id != entry
                }),
                "duplicate",
            )?;
            let mut r = Record {
                id: record_id.clone(),
                target: target.into(),
                label: label.into(),
                principal: uid.into(),
                area: area.into(),
                manager: old
                    .as_ref()
                    .map(|r| r.manager.clone())
                    .unwrap_or_else(|| a.uid.clone()),
                rev: rev + 1,
                changed: now(),
                body: Sealed {
                    nonce: [0; 24],
                    bytes: vec![],
                },
            };
            r.body = encrypt(key, &r.aad(), value.as_bytes())?;
            c.safe.records.insert(record_id.clone(), r);
        }
        c.event(
            a,
            &format!("safe.{mode}"),
            target,
            0,
            json!({"entry":record_id,"version":rev+1}),
        );
        self.commit(c).await?;
        Ok(json!({"entry":record_id,"rev":rev+1}))
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn check_integrity() {
        let key = Zeroizing::new([1u8; 32]);
        let mut sealed = encrypt(&key, "object-a", b"temporary").unwrap();
        assert_eq!(
            &decrypt(&key, "object-a", &sealed).unwrap()[..],
            b"temporary"
        );
        assert!(decrypt(&key, "object-b", &sealed).is_err());
        sealed.bytes[0] ^= 1;
        assert!(decrypt(&key, "object-a", &sealed).is_err());
    }
}
