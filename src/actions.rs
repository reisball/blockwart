use crate::model::*;
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use serde_json::{Value as V, json};
use std::collections::BTreeSet;

pub fn encode(pass: &str) -> Result<String> {
    // Count Unicode characters for the minimum; retain the existing UTF-8 byte limit.
    need(pass.len() <= 256 && pass.chars().count() >= 8, "password")?;
    let salt = SaltString::generate(&mut rand::rngs::OsRng);
    Argon2::default()
        .hash_password(pass.as_bytes(), &salt)
        .map(|p| p.to_string())
        .map_err(|_| "password")
}
pub fn matches_password(pass: &str, encoded: &str) -> bool {
    PasswordHash::new(encoded).is_ok_and(|h| {
        Argon2::default()
            .verify_password(pass.as_bytes(), &h)
            .is_ok()
    })
}
impl Catalog {
    pub fn accounts(&self, a: &Actor, args: &V) -> Result<V> {
        need(self.admin(a), "forbidden")?;
        let q = s(args, "q").to_lowercase();
        let id = s(args, "id");
        let limit = match num(args, "limit") {
            0 => usize::MAX,
            n => n.min(200) as usize,
        };
        let users: Vec<_> = self
            .users
            .values()
            .filter(|u| (id.is_empty() || u.id==id) && (q.is_empty() || u.name.to_lowercase().contains(&q)))
            .skip(num(args,"offset") as usize)
            .take(limit)
            .map(|u| {
                if args["compact"]==true {
                    return json!({"id":u.id,"name":u.name,"kind":u.kind,"role":u.role,"active":u.active,"rev":u.rev});
                }
                let mut v = json!(u);
                v.as_object_mut().unwrap().remove("password");
                v["tokens"] = json!(
                    self.tokens
                        .values()
                        .filter(|t| t.uid == u.id)
                        .map(|t| {
                            let mut p = json!(t);
                            p.as_object_mut().unwrap().remove("digest");
                            p
                        })
                        .collect::<Vec<_>>()
                );
                v
            })
            .collect();
        Ok(json!(users))
    }
    pub fn account(&mut self, a: &Actor, v: &V, setup: bool) -> Result<V> {
        need(setup || (self.admin(a)), "forbidden")?;
        let mut uid = s(v, "id").to_string();
        let new = uid.is_empty();
        if new {
            uid = id()
        }
        let old = self.users.get(&uid).cloned().unwrap_or_default();
        need(new || (old.rev > 0 && old.rev == num(v, "rev")), "conflict")?;
        let name = s(v, "name").trim().to_owned();
        need(
            !name.is_empty()
                && name.len() <= 90
                && !self
                    .users
                    .values()
                    .any(|u| u.id != uid && u.name.to_lowercase() == name.to_lowercase()),
            "name",
        )?;
        let kind = if setup { "human" } else { s(v, "kind") };
        need(
            matches!(kind, "human" | "agent") && (new || kind == old.kind),
            "kind",
        )?;
        let role = if setup { "admin" } else { s(v, "role") };
        need(
            matches!(role, "admin" | "editor" | "reader" | "scoped"),
            "role",
        )?;
        let vault = if setup { "manage" } else { s(v, "vault") };
        need(
            matches!(vault, "" | "read" | "manage")
                && (kind == "human" || role == "admin" || vault.is_empty()),
            "vault",
        )?;
        let grants: Vec<Grant> = if v["grants"].is_null() {
            vec![]
        } else {
            parse(v["grants"].clone())?
        };
        let mut scope = BTreeSet::new();
        for g in &grants {
            need(
                matches!(g.level.as_str(), "read" | "edit" | "comment" | "manage")
                    && self.items.get(&g.target).is_some_and(|r| !r.deleted)
                    && scope.insert((&g.target, g.tree)),
                "grant",
            )?
        }
        let changed_pass = !s(v, "password").is_empty();
        let password = if kind == "agent" {
            String::new()
        } else if new || changed_pass {
            encode(s(v, "password"))?
        } else {
            old.password
        };
        let active = setup || v["active"].as_bool().unwrap_or(true);
        let personal = if setup {
            "write"
        } else {
            v.get("personal")
                .and_then(V::as_str)
                .unwrap_or(if new && kind == "human" {
                    "write"
                } else {
                    &old.personal
                })
        };
        need(matches!(personal, "" | "read" | "write"), "grant")?;
        let u = Account {
            personal: personal.to_string(),
            id: uid.clone(),
            name,
            kind: kind.into(),
            role: role.into(),
            active,
            grants,
            rev: old.rev + 1,
            password,
            create: v["create"].as_bool().unwrap_or(false),
            vault: vault.into(),
            schema: v["schema"] == true,
        };
        if role != "admin" {
            self.tokens.retain(|_, t| t.uid != uid || t.mode != "full")
        }
        if !u.schema {
            self.tokens
                .retain(|_, t| t.uid != uid || t.mode != "schema")
        }
        self.users.insert(uid.clone(), u.clone());
        need(
            self.users
                .values()
                .any(|p| p.active && p.kind == "human" && p.role == "admin"),
            "last_admin",
        )?;
        if !active || changed_pass {
            self.tokens.retain(|_, t| t.uid != uid)
        }
        let actor = if setup {
            Actor {
                uid: uid.clone(),
                mode: "manage".into(),
                session: true,
                access: json!({"kind":"setup"}),
            }
        } else {
            a.clone()
        };
        self.event(&actor,if new{"account.create"}else{"account.update"},&uid,u.rev,json!({"name":u.name,"role":u.role,"active":active,"grants":u.grants,"create":u.create,"vault":vault,"personal":personal,"schema":u.schema,"password_reset":changed_pass}));
        let mut answer = json!({"id":uid,"rev":u.rev});
        if !v["token"].is_null() {
            answer["token"] = self.token(&actor, &uid, &v["token"])?
        }
        Ok(answer)
    }
    pub fn token(&mut self, a: &Actor, uid: &str, v: &V) -> Result<V> {
        need(self.admin(a), "forbidden")?;
        let u = self.users.get(uid).ok_or("missing")?;
        need(u.active, "inactive")?;
        let agent = u.kind == "agent";
        let full = u.role == "admin";
        let schema = u.schema;
        let old = s(v, "old");
        if v["adjust"] == true && v["revoke"] != true {
            let t = self
                .tokens
                .get_mut(old)
                .filter(|t| {
                    t.uid == uid && (t.expires == 0 || t.expires > chrono::Utc::now().timestamp())
                })
                .ok_or("missing")?;
            need(v["rev"].as_u64() == Some(t.rev), "conflict")?;
            let mode = s(v, "mode");
            need(
                matches!(mode, "read" | "write")
                    || (mode == "full" && full && v["confirmed"] == true)
                    || (mode == "schema" && schema),
                "token",
            )?;
            let before = json!({"mode":t.mode,"safe":t.safe});
            t.mode = mode.into();
            t.safe = v["safe"] == true && mode != "schema";
            t.rev += 1;
            let after = json!({"mode":t.mode,"safe":t.safe});
            let rev = t.rev;
            self.event(
                a,
                "account.adjust",
                uid,
                0,
                json!({"id":old,"before":before,"after":after}),
            );
            return Ok(json!({"id":old,"rev":rev}));
        }
        if !old.is_empty() {
            need(
                self.tokens.get(old).is_some_and(|t| t.uid == uid),
                "missing",
            )?;
            self.tokens.remove(old);
            self.event(a, "account.revoke", uid, 0, json!({"id":old}));
            if v["revoke"] == true {
                return Ok(json!({"revoked":true}));
            }
        }
        let label = s(v, "label").trim();
        let mode = s(v, "mode");
        let days = if v["permanent"] == true {
            0
        } else {
            num(v, "days")
        };
        need(
            !label.is_empty()
                && label.len() <= 80
                && (matches!(mode, "read" | "write")
                    || (mode == "full" && full && v["confirmed"] == true)
                    || (mode == "schema" && schema))
                && ((1..=365).contains(&days) || (v["permanent"] == true && agent)),
            "token",
        )?;
        let raw = format!("bw_{}", random());
        let tid = id();
        let t = Token {
            id: tid.clone(),
            uid: uid.into(),
            digest: hash(&raw),
            safe: v["safe"] == true && mode != "schema",
            label: label.into(),
            mode: mode.into(),
            issued: now(),
            rev: 1,
            expires: if days == 0 {
                0
            } else {
                chrono::Utc::now().timestamp() + days as i64 * 86400
            },
        };
        self.tokens.insert(tid.clone(), t);
        self.event(
            a,
            "account.issue",
            uid,
            0,
            json!({"id":tid,"label":label,"mode":mode,"days":days,"safe":v["safe"]==true && mode!="schema"}),
        );
        Ok(json!({"value":raw,"id":tid}))
    }
    pub(crate) fn save(&mut self, a: &Actor, mut d: Data, rev: u64) -> Result<V> {
        if d.id.is_empty() {
            d.id = id()
        }
        let i = d.id.clone();
        let existing = self.items.get(&i);
        if let Some(old) = existing {
            need(self.level(a, &i) >= 3, "forbidden")?;
            need(old.rev == rev, "conflict")?;
            if a.access["kind"] != "source" {
                for src in self.sources.values() {
                    src.check_write(&old.data, &d)?;
                }
                if self
                    .sources
                    .values()
                    .any(|src| src.managed.values().any(|x| x == &i))
                {
                    need(
                        !d.fields.keys().chain(old.data.fields.keys()).any(|k| {
                            k.starts_with("pve_") && d.fields.get(k) != old.data.fields.get(k)
                        }),
                        "immutable",
                    )?;
                }
            }
            need(
                old.data.kind == d.kind && d.kind != "chronicle",
                "immutable",
            )?;
            if self.level(a, &old.data.parent) == 0 && d.parent.is_empty() {
                d.parent = old.data.parent.clone()
            }
            if d.parent != old.data.parent {
                if !d.parent.is_empty() {
                    need(self.level(a, &d.parent) > 0, "parent_unavailable")?;
                }
                need(
                    d.kind != "interface"
                        || a.access["kind"] == "source" && a.access["adopting"] == true,
                    "immutable",
                )?;
                need(self.admin(a), "forbidden")?
            }
        } else {
            need(rev == 0, "conflict")?;
            if d.parent.is_empty() {
                need(self.can_create(a), "forbidden")?;
            } else {
                need(self.level(a, &d.parent) >= 3, "parent_unavailable")?
            }
        }
        self.check_responsible(a, &d)?;
        self.validate_work(a, &mut d)?;
        let owner = existing.map(|e| e.owner.clone()).unwrap_or(a.uid.clone());
        let changes = crate::activity::changes(existing.map(|e| &e.data), &d);
        for (key, fields) in [
            ("monitor", ["monitor", "provider"]),
            ("release_url", ["release_url", "repository"]),
        ] {
            if existing.is_some_and(|e| {
                fields
                    .iter()
                    .any(|k| e.data.fields.get(*k) != d.fields.get(*k))
            }) {
                if let Some(obs) = self
                    .observations
                    .get_mut(&i)
                    .and_then(|o| o.as_object_mut())
                {
                    obs.remove(key);
                    obs.remove(&format!("{key}_attempt"));
                }
                if let Some(plans) = self.schedules.get_mut(&i) {
                    plans.remove(key);
                }
            }
        }
        let action = if existing.is_some() {
            "update"
        } else {
            "create"
        };
        self.items.insert(
            i.clone(),
            Entry {
                rev: rev + 1,
                data: d.clone(),
                owner,
                modified: now(),
                deleted: false,
            },
        );
        self.event(a, action, &i, rev + 1, json!(d));
        if let Some(e) = self.events.last_mut() {
            e.changes = changes;
        }
        Ok(json!({"id":i,"rev":rev+1}))
    }
    fn import(&mut self, a: &Actor, v: &V) -> Result<V> {
        need(self.admin(a), "forbidden")?;
        let file = &crate::formats::file(v)?;
        need(
            file.is_object()
                && file.as_object().unwrap().keys().all(|k| {
                    matches!(
                        k.as_str(),
                        "format" | "items" | "edges" | "versions" | "definitions" | "reports"
                    )
                })
                && file["format"] == "blockwart/1",
            "format",
        )?;
        let mut new_fields = vec![];
        if !file["definitions"].is_null() {
            let defs: Vec<crate::schema::Field> = parse(file["definitions"].clone())?;
            for f in defs {
                f.validate()?;
                if let Some(old) = self.definitions.get(&f.key) {
                    need(*old == f, "collision")?;
                    continue;
                }
                self.definitions.insert(f.key.clone(), f.clone());
                new_fields.push(f.clone());
                self.event(a, "schema.import", "", f.rev, json!(f));
            }
        }
        let mut rows: Vec<Data> = parse(file["items"].clone())?;
        let links: Vec<Edge> = if file["edges"].is_null() {
            vec![]
        } else {
            parse(file["edges"].clone())?
        };
        need(
            (!rows.is_empty() || !new_fields.is_empty()) && rows.len() <= 10000,
            "size",
        )?;
        let prior: Vec<Data> = if file["versions"].is_null() {
            vec![]
        } else {
            parse(file["versions"].clone())?
        };
        let version_count = prior.len();
        let mut versions = std::collections::BTreeMap::new();
        for previous in prior {
            previous.validate()?;
            versions
                .entry(previous.id.clone())
                .or_insert_with(Vec::new)
                .push(previous);
        }
        let mut new = Vec::new();
        let mut changed = Vec::new();
        let mut skipped = 0;
        let mut keys = BTreeSet::new();
        let digest = hash(&json!([self.epoch, file, v["update"], a.uid]).to_string());
        for d in &rows {
            d.validate()?;
            need(keys.insert(d.id.clone()), "duplicate")?
        }
        while !rows.is_empty() {
            let n = rows.len();
            let mut pending = Vec::new();
            for d in rows {
                if !d.parent.is_empty() && !self.items.contains_key(&d.parent) {
                    pending.push(d);
                    continue;
                }
                let mut base = 0;
                let earlier = versions.remove(&d.id).unwrap_or_default();
                if let Some(old) = self.items.get(&d.id) {
                    if !earlier.is_empty() {
                        let known: Vec<_> = self
                            .events
                            .iter()
                            .filter(|e| {
                                e.target == d.id && matches!(e.action.as_str(), "create" | "update")
                            })
                            .map(|e| e.detail.clone())
                            .collect();
                        need(
                            known
                                .starts_with(&earlier.iter().map(|p| json!(p)).collect::<Vec<_>>()),
                            "collision",
                        )?;
                    }
                    need(!old.deleted, "deleted")?;
                    if old.data == d {
                        skipped += 1;
                        continue;
                    }
                    need(v["update"] == true, "collision")?;
                    base = old.rev;
                    changed.push(json!({"id":d.id,"before":old.data,"after":d}))
                } else {
                    new.push(json!({"id":d.id,"name":d.name,"kind":d.kind}));
                    for older in earlier {
                        need(older.kind == d.kind && older.kind != "chronicle", "kind")?;
                        self.save(a, older, base)?;
                        base += 1;
                    }
                }
                self.save(a, d, base)?;
            }
            need(pending.len() < n, "parent")?;
            rows = pending;
        }
        need(versions.is_empty(), "revision")?;
        let mut reports = vec![];
        if !file["reports"].is_null() {
            let files: Vec<crate::projects::Report> = parse(file["reports"].clone())?;
            let mut ids = BTreeSet::new();
            for r in files {
                need(ids.insert(r.id.clone()), "duplicate")?;
                if let Some(old) = self.reports.get(&r.id) {
                    need(*old == r, "collision")?;
                    skipped += 1;
                    continue;
                }
                reports.push(json!({"name":r.name,"target":r.target}));
                self.add_report(a, r)?;
            }
        }
        let mut seen = BTreeSet::new();
        let mut added = vec![];
        for l in links {
            need(seen.insert(l.id.clone()), "duplicate")?;
            if let Some(old) = self.edges.get(&l.id) {
                need(old == &l, "collision")?;
                skipped += 1;
                continue;
            }
            self.event(a, "link", &l.from, 0, json!(l));
            added.push(l.clone());
            self.edges.insert(l.id.clone(), l);
        }
        self.check()?;
        if v["apply"] == true {
            need(s(v, "plan") == digest, "conflict")?
        }
        Ok(
            json!({"new":new,"reports":reports,"changed":changed,"skipped":skipped,"edges":added,"definitions":new_fields,"versions":version_count,"plan":digest}),
        )
    }
    pub fn mutate(&mut self, a: &Actor, op: &str, v: &V) -> Result<V> {
        if op == "reference" {
            return self.reference(a, v);
        }
        if op == "define_field" {
            return self.define(a, v);
        }
        if op == "account" {
            return self.account(a, v, false);
        }
        if op == "token" {
            return self.token(a, s(v, "id"), v);
        }
        if op == "password" {
            need(
                a.session && matches_password(s(v, "current"), &self.users[&a.uid].password),
                "forbidden",
            )?;
            let u = self.users.get_mut(&a.uid).unwrap();
            u.password = encode(s(v, "password"))?;
            u.rev += 1;
            self.tokens.retain(|_, t| t.uid != a.uid);
            self.event(a, "account.password", &a.uid, 0, V::Null);
            return Ok(json!({"ok":true}));
        }
        if op == "import" {
            let cursor = self.events.len();
            let result = self.import(a, v)?;
            for e in &mut self.events[cursor..] {
                e.imported = true;
            }
            return Ok(result);
        }
        let i = s(v, "id");
        let answer = match op {
            "save_object" if v.get("report").is_some() || v.get("remove_report").is_some() => {
                self.change_report(a, i, v)?
            }
            "save_object" => {
                let mut d: Data = if v.get("fields").is_some()
                    || v.get("patch").is_some()
                    || (v.get("sync_fields").is_some() && v.get("data").is_none())
                {
                    need(
                        v.get("data").is_none() && self.level(a, i) >= 3,
                        "forbidden",
                    )?;
                    let mut data = self.items[i].data.clone();
                    if let Some(patch) = v.get("patch") {
                        let obj = patch.as_object().filter(|p| !p.is_empty()).ok_or("field")?;
                        for (k, value) in obj {
                            match k.as_str() {
                                "name" => data.name = parse(value.clone())?,
                                "responsible_id" => data.responsible_id = parse(value.clone())?,
                                "tags" => data.tags = parse(value.clone())?,
                                "status" => data.status = parse(value.clone())?,
                                "text" => data.text = parse(value.clone())?,
                                "urls" => data.urls = parse(value.clone())?,
                                _ => return Err("field"),
                            }
                        }
                    }
                    if let Some(patch) = v.get("fields") {
                        let patch = patch.as_object().filter(|p| !p.is_empty()).ok_or("field")?;
                        for (k, value) in patch {
                            if value.is_null() {
                                data.fields.remove(k);
                            } else {
                                data.fields
                                    .insert(k.clone(), value.as_str().ok_or("field")?.into());
                            }
                        }
                    }
                    need(
                        data != self.items[i].data
                            || self.items[i].rev != num(v, "rev")
                            || v.get("sync_fields").is_some(),
                        "unchanged",
                    )?;
                    data
                } else {
                    parse(v["data"].clone())?
                };
                self.validate_brief(a, &mut d)?;
                let policy = if let Some(modes) = v.get("sync_fields") {
                    Some(self.change_sync_fields(a, &d, num(v, "rev"), modes)?)
                } else {
                    None
                };
                let result = self.save(a, d, num(v, "rev"))?;
                if let Some(policy) = policy {
                    let event = self.events.last_mut().unwrap();
                    for (path, delta) in policy {
                        event.changes.insert(path, delta);
                    }
                }
                if let Some(assignments) = v.get("assignments") {
                    self.assign_runbook(a, s(&result, "id"), assignments, num(v, "rev"))?;
                }
                if let Some(w) = v.get("wiring") {
                    self.wire(a, s(&result, "id"), w, num(v, "rev"))?;
                }
                result
            }
            "comment" => {
                need(self.level(a, i) >= 2, "forbidden")?;
                let body = s(v, "text").trim();
                need(!body.is_empty() && body.len() < 64000, "text")?;
                self.event(a, "comment", i, 0, json!({"text":body}));
                json!({"ok":true})
            }
            "retire" => {
                need(self.admin(a), "forbidden")?;
                need(
                    !self
                        .sources
                        .values()
                        .any(|src| src.owns(i) || src.target == i),
                    "source_in_use",
                )?;
                let r = self.items.get_mut(i).ok_or("missing")?;
                need(r.rev == num(v, "rev") && !r.deleted, "conflict")?;
                need(
                    !self.safe.records.values().any(|e| e.target == i),
                    "safe_in_use",
                )?;
                need(
                    r.data.kind != "interface"
                        || !self.edges.values().any(|e| e.from == i || e.to == i),
                    "interface_in_use",
                )?;
                self.reports.retain(|_, r| r.target != i);
                r.deleted = true;
                self.schedules.remove(i);
                self.references.retain(|_, r| r.target != i);
                r.rev += 1;
                let rev = r.rev;
                self.edges.retain(|_, e| e.from != i && e.to != i);
                for u in self.users.values_mut() {
                    u.grants.retain(|g| g.target != i)
                }
                self.event(a, "retire", i, rev, V::Null);
                json!({"ok":true})
            }
            "link" => {
                let additions: Vec<Edge> = parse(v["add"].clone())?;
                let removals: Vec<String> = parse(v["remove"].clone())?;
                let previous = self.clone();
                let mut touched = BTreeSet::new();
                for x in removals {
                    let l = self.edges.remove(&x).ok_or("missing")?;
                    need(
                        self.level(a, &l.from) >= 3
                            && self.level(a, &l.to) > 0
                            && (l.kind != "hosts" || self.level(a, &l.to) >= 3)
                            && !self.sources.values().any(|src| {
                                src.managed.values().any(|i| l.id == format!("pve-{i}"))
                            }),
                        "forbidden",
                    )?;
                    self.event(a, "unlink", &l.from, 0, json!(l));
                    touched.insert(l.from);
                }
                for mut l in additions {
                    need(
                        self.level(a, &l.from) >= 3
                            && self.level(a, &l.to) > 0
                            && (l.kind != "hosts" || self.level(a, &l.to) >= 3)
                            && !self.sources.values().any(|src| {
                                src.managed.values().any(|i| l.id == format!("pve-{i}"))
                            }),
                        "forbidden",
                    )?;
                    if l.id.is_empty() {
                        l.id = id()
                    }
                    need(!self.edges.contains_key(&l.id), "collision")?;
                    if matches!(l.kind.as_str(), "informed_by" | "evidence_for" | "cites") {
                        need(
                            l.source_rev == self.items[&l.from].rev
                                && l.target_rev == self.items[&l.to].rev,
                            "conflict",
                        )?
                    }
                    self.event(a, "link", &l.from, 0, json!(l));
                    touched.insert(l.from.clone());
                    self.edges.insert(l.id.clone(), l);
                }
                for k in touched {
                    need(s(&v["bases"], &k) == previous.link_hash(a, &k), "conflict")?
                }
                json!({"ok":true})
            }
            _ => return Err("unknown"),
        };
        self.check()?;
        Ok(answer)
    }
    pub fn link_hash(&self, a: &Actor, i: &str) -> String {
        hash(
            &json!(
                self.links(a)
                    .into_iter()
                    .filter(|l| l.from == i)
                    .collect::<Vec<_>>()
            )
            .to_string(),
        )
    }
}
