//! Explicit reconciliation is never invoked by scheduled refreshes.
use super::*;

fn append_distinct<T: Clone + PartialEq>(into: &mut Vec<T>, from: &[T]) {
    for v in from {
        if !into.contains(v) {
            into.push(v.clone());
        }
    }
}

// Never arbitrarily choose between two operator-supplied values.
fn combine(into: &mut Data, old: &Data, src: &Source) -> Result<()> {
    for (k, v) in &old.fields {
        if IMPORTED_FIELDS.contains(&k.as_str()) || v.is_empty() {
            continue;
        }
        let current = into.fields.entry(k.clone()).or_default();
        if current.is_empty() {
            *current = v.clone()
        } else if current != v {
            need(
                src.locks
                    .get(&old.id)
                    .is_some_and(|locks| locks.contains_key(&format!("fields.{k}"))),
                "adoption_fields",
            )?;
        }
    }
    if !old.text.is_empty() && old.text != into.text {
        if !into.text.is_empty() {
            into.text.push_str("\n\n")
        }
        into.text.push_str(&old.text);
    }
    for ep in &old.endpoints {
        need(
            !into.endpoints.iter().any(|e| e.id == ep.id && e != ep),
            "adoption_fields",
        )?;
    }
    append_distinct(&mut into.endpoints, &old.endpoints);
    append_distinct(&mut into.urls, &old.urls);
    append_distinct(&mut into.tags, &old.tags);
    if let Some(t) = &old.compute {
        let d = into.compute.get_or_insert_with(Default::default);
        for (dest, value) in [
            (&mut d.product, &t.product),
            (&mut d.technology, &t.technology),
        ] {
            if dest.is_empty() {
                *dest = value.clone()
            } else if !value.is_empty()
                && dest != value
                && !matches!(value.as_str(), "QEMU" | "LXC")
            {
                return Err("adoption_fields");
            }
        }
        append_distinct(&mut d.resources, &t.resources);
    }
    Ok(())
}

fn access(c: &Catalog, i: &str, inherited: bool) -> Vec<u8> {
    c.users
        .keys()
        .map(|uid| {
            let actor = Actor {
                uid: uid.clone(),
                mode: "manage".into(),
                session: false,
                access: V::Null,
            };
            c.access_level(&actor, i, inherited)
        })
        .collect()
}

fn review_stamp(c: &Catalog) -> String {
    // Do not include audit events (preview itself is audited), values, locators or passwords.
    let items: Vec<_> = c.items.iter().map(|(i, r)| (i, r.rev)).collect();
    let accounts: Vec<_> = c.users.iter().map(|(i, r)| (i, r.rev, r.active)).collect();
    let refs: Vec<_> = c
        .references
        .iter()
        .map(|(i, r)| (i, r.rev, &r.target))
        .collect();
    let safe: Vec<_> = c
        .safe
        .records
        .iter()
        .map(|(i, r)| (i, r.rev, &r.target))
        .collect();
    let areas: Vec<_> = c.safe.areas.iter().map(|(i, r)| (i, r.rev)).collect();
    hash(&json!([items, accounts, refs, safe, areas, c.edges, c.schedules]).to_string())
}

impl Server {
    pub(super) fn adoption_plan(
        &self,
        a: &Actor,
        c: &mut Catalog,
        src: &mut Source,
        b: &Batch,
        bindings: &Map<String, String>,
        apply: bool,
    ) -> Result<V> {
        need(
            !src.review && (1..=16).contains(&bindings.len()),
            "adoption_identity",
        )?;
        let mut decisions = vec![];
        let mut actor = a.clone();
        actor.access["kind"] = json!("source");
        actor.access["source"] = json!(src.id);
        actor.access["adopting"] = json!(true);
        for (key, to) in bindings {
            let resource = b.items.get(key).ok_or("adoption_identity")?;
            let number = key.split_once('/').ok_or("adoption_identity")?.1;
            need(
                resource.kind != "node"
                    && !b.items.keys().chain(src.managed.keys()).any(|k| {
                        k != key
                            && !k.starts_with("node/")
                            && k.split_once('/').is_some_and(|(_, n)| n == number)
                    }),
                "adoption_identity",
            )?;
            let manual = c
                .items
                .get(to)
                .filter(|r| !r.deleted)
                .ok_or("conflict")?
                .clone();
            need(
                c.level(a, to) == 4 && c.level(a, &src.target) == 4,
                "forbidden",
            )?;
            need(
                manual.data.kind == "system"
                    && manual.data.status != "archived"
                    && (manual.data.class() == "unknown"
                        || manual.data.class() == resource.profile.class)
                    && !src.owns(to)
                    && !c.sources.values().any(|s| s.owns(to))
                    && !c.last_samples.contains_key(to)
                    && !c.edges.contains_key(&format!("pve-{to}"))
                    && !c
                        .events
                        .iter()
                        .any(|e| e.action == "source.adopt" && e.detail["archived"] == *to),
                "adoption_identity",
            )?;
            let previous = src.managed.get(key).cloned();
            let mut decision = json!({"source":src.id,"key":key,"survivor":to,"archived":previous,"parent":manual.data.parent,"access":"unchanged","links":[],"children":[],"references":0,"wallet_entries":0,"schedules":[]});
            let rights = access(c, to, false);
            if let Some(from) = previous.as_ref() {
                let old = c
                    .items
                    .get(from)
                    .filter(|e| !e.deleted)
                    .ok_or("conflict")?
                    .clone();
                need(c.level(a, from) == 4, "forbidden")?;
                need(
                    old.data.status != "archived"
                        && old.data.class() == resource.profile.class
                        && !old.data.fields.contains_key("pve_missing")
                        && src.samples.get(from).is_some_and(|s| !s.missing)
                        && !c.sources.values().any(|s| s.id != src.id && s.owns(from)),
                    "adoption_identity",
                )?;
                need(
                    rights == access(c, from, false)
                        && access(c, to, true) == access(c, from, true),
                    "adoption_access",
                )?;
                let mut d = manual.data.clone();
                combine(&mut d, &old.data, src)?;
                let saved = c.schedules.get(to).cloned().unwrap_or_default();
                let observations = c.observations.get(to).cloned().unwrap_or(json!({}));
                if d != manual.data {
                    c.save(&actor, d, manual.rev)?;
                }
                // An existing approval cannot be reset or repurposed by combining fields.
                need(
                    saved == c.schedules.get(to).cloned().unwrap_or_default(),
                    "adoption_fields",
                )?;
                let plans = c.schedules.remove(from).unwrap_or_default();
                decision["schedules"] = json!(plans.keys().collect::<Vec<_>>());
                for (field, plan) in plans {
                    need(
                        !saved.contains_key(&field)
                            && c.checks(to)
                                .get(&field)
                                .is_some_and(|p| p["url"] == plan["url"]),
                        "adoption_fields",
                    )?;
                    c.schedules
                        .entry(to.clone())
                        .or_default()
                        .insert(field, plan);
                }
                if let Some(obs) = c.observations.remove(from) {
                    for (field, value) in obs.as_object().ok_or("format")? {
                        need(observations.get(field).is_none(), "adoption_fields")?;
                        c.observations.entry(to.clone()).or_insert(json!({}))[field] =
                            value.clone();
                    }
                }
                let mut references = 0;
                for r in c.references.values_mut().filter(|r| r.target == *from) {
                    r.target = to.clone();
                    r.rev += 1;
                    references += 1;
                }
                decision["references"] = json!(references);
                decision["wallet_entries"] =
                    json!(self.move_wallet_entries(a, c, from, to, apply)?);
                let children: Vec<_> = c
                    .items
                    .values()
                    .filter(|e| !e.deleted && e.data.parent == *from)
                    .cloned()
                    .collect();
                for child in children {
                    let mut data = child.data;
                    need(
                        data.id != *to && c.level(a, &data.id) == 4,
                        "adoption_identity",
                    )?;
                    decision["children"]
                        .as_array_mut()
                        .unwrap()
                        .push(json!(data.id));
                    data.parent = to.clone();
                    c.save(&actor, data, child.rev)?;
                }
                let links: Vec<_> = c
                    .edges
                    .values()
                    .filter(|e| e.from == *from || e.to == *from)
                    .cloned()
                    .collect();
                for mut edge in links {
                    need(
                        c.level(a, &edge.from) == 4 && c.level(a, &edge.to) == 4,
                        "forbidden",
                    )?;
                    let placement = edge.id == format!("pve-{from}");
                    let pinned = edge.source_rev != 0 || edge.target_rev != 0;
                    decision["links"].as_array_mut().unwrap().push(json!({"id":edge.id,"from":edge.from,"to":edge.to,"kind":edge.kind,"action":if pinned{"keep_revision"}else if placement{"refresh"}else{"redirect"}}));
                    if pinned {
                        continue;
                    }
                    c.edges.remove(&edge.id);
                    c.event(&actor, "unlink", &edge.from, 0, json!(edge));
                    if placement {
                        continue;
                    }
                    if edge.from == *from {
                        edge.from = to.clone()
                    }
                    if edge.to == *from {
                        edge.to = to.clone()
                    }
                    need(edge.from != edge.to, "adoption_fields")?;
                    c.event(&actor, "link", &edge.from, 0, json!(edge));
                    c.edges.insert(edge.id.clone(), edge);
                }
                let mut archived = old.data;
                archived.status = "archived".into();
                c.save(&actor, archived, old.rev)?;
                // Preserve stable interface IDs and per-port ownership. Rebuild guest
                // ownership from the next projection so local replacements are visible.
                if let Some(ports) = src.ports.remove(from) {
                    src.ports.insert(to.clone(), ports);
                }
                src.samples.remove(from);
                src.changed.remove(from);
                src.fingerprints.remove(from);
                src.locks.remove(from);
                if let Some(modes) = src.field_modes.remove(from) {
                    src.field_modes.insert(to.clone(), modes);
                }
            } else {
                need(
                    rights
                        .iter()
                        .zip(access(c, &src.target, true))
                        .all(|(m, t)| *m <= t),
                    "adoption_access",
                )?;
            }
            src.managed.insert(key.clone(), to.clone());
            c.event(
                &actor,
                "source.adopt",
                to,
                c.items[to].rev,
                decision.clone(),
            );
            decisions.push(decision);
        }
        let mut plan = src.plan(c, b)?;
        need(
            !plan["rows"]
                .as_array()
                .unwrap()
                .iter()
                .any(|r| r["conflict"] == true),
            "ambiguous_placement",
        )?;
        plan["plan"] = json!(hash(
            &json!([a.uid, plan["plan"], review_stamp(&self.catalog), decisions]).to_string()
        ));
        plan["adoptions"] = json!(decisions);
        Ok(plan)
    }
}
