//! Inventory responsibility is contact information. Entry.owner continues to control access.
use super::*;
use std::collections::BTreeSet;

impl Data {
    pub fn inventory_item(&self) -> bool {
        matches!(
            self.kind.as_str(),
            "site"
                | "host"
                | "system"
                | "device"
                | "network"
                | "interface"
                | "service"
                | "uplink"
                | "component"
        )
    }
}

impl Catalog {
    pub fn check_responsible(&self, a: &Actor, d: &Data) -> Result<()> {
        let uid = &d.responsible_id;
        if uid.is_empty()
            || self
                .items
                .get(&d.id)
                .is_some_and(|old| old.data.responsible_id == *uid)
        {
            return Ok(());
        }
        // Use the same assignment boundary as work items. Only administrators can
        // enumerate other accounts. An editor can volunteer without a directory.
        need(
            d.inventory_item()
                && (self.admin(a) || *uid == a.uid)
                && self.users.get(uid).is_some_and(|u| u.active),
            "responsible",
        )
    }

    /// Propagate from all visible assignments one layer at a time. Children
    /// are resolved only after all equally near candidates have been seen.
    pub fn responsibilities(&self, a: &Actor, idx: &compute::Placement) -> Map<String, V> {
        let mut result = Map::new();
        if self
            .items
            .values()
            .all(|e| e.data.responsible_id.is_empty())
        {
            return result;
        }
        let mut children: Map<&str, BTreeSet<&str>> = Map::new();
        let mut layer = Map::new();
        for (i, e) in &self.items {
            let d = &e.data;
            if !d.inventory_item() || self.level(a, i) == 0 {
                continue;
            }
            if !d.responsible_id.is_empty() {
                layer.insert(i.as_str(), Some(d.responsible_id.as_str()));
            }
            // An invisible parent can never seed or forward a contact.
            if !d.parent.is_empty() {
                children.entry(&d.parent).or_default().insert(i);
            }
            for host in idx.direct(i) {
                children.entry(host).or_default().insert(i);
            }
        }
        let mut inherited = false;
        while !layer.is_empty() {
            for (&i, &uid) in &layer {
                let info = match uid.and_then(|id| self.users.get(id)) {
                    Some(u) => {
                        json!({"id":u.id,"name":u.name,"kind":u.kind,"active":u.active,"inherited":inherited})
                    }
                    None => json!({"ambiguous":true,"inherited":true}),
                };
                result.insert(i.to_owned(), info);
            }
            let mut next = Map::new();
            for (i, account) in layer {
                for &child in children.get(i).into_iter().flatten() {
                    if result.contains_key(child) {
                        continue;
                    }
                    next.entry(child)
                        .and_modify(|prior| {
                            if *prior != account {
                                *prior = None
                            }
                        })
                        .or_insert(account);
                }
            }
            layer = next;
            inherited = true;
        }
        result
    }
}
