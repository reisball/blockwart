use crate::model::*;
use serde::{Deserialize, Serialize};
use serde_json::{Value as V, json};
use std::collections::BTreeSet;

#[derive(Clone, Debug, Serialize, Deserialize, Default, PartialEq)]
#[serde(default, deny_unknown_fields)]
pub struct Field {
    pub key: String,
    pub label: String,
    pub help: String,
    pub kind: String,
    pub role: String,
    pub widget: String,
    pub choices: Vec<String>,
    pub required: bool,
    pub rev: u64,
}
impl Field {
    pub fn validate(&self) -> Result<()> {
        need(
            self.key.starts_with("x_")
                && self.key.len() > 2
                && self.key.len() <= 50
                && self
                    .key
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_'),
            "field_key",
        )?;
        need(
            !self.label.trim().is_empty()
                && self.label.len() <= 90
                && self.help.len() <= 350
                && self.role.len() <= 60,
            "field",
        )?;
        need(
            KINDS.contains(&self.kind.as_str())
                || WORK.contains(&self.kind.as_str())
                || self.kind == "hardware",
            "kind",
        )?;
        need(
            matches!(
                self.widget.as_str(),
                "text" | "integer" | "boolean" | "select" | "vlans" | "ipv4" | "cidr" | "url"
            ),
            "widget",
        )?;
        if self.widget == "select" {
            need(
                !self.choices.is_empty()
                    && self.choices.len() <= 100
                    && self
                        .choices
                        .iter()
                        .all(|c| !c.trim().is_empty() && c.len() < 100)
                    && self.choices.iter().collect::<BTreeSet<_>>().len() == self.choices.len(),
                "choices",
            )?
        } else {
            need(self.choices.is_empty(), "choices")?
        }
        Ok(())
    }
    pub fn applies(&self, d: &Data) -> bool {
        (self.kind == d.kind
            || (self.kind == "hardware" && matches!(d.kind.as_str(), "device" | "network")))
            && (self.role.trim().is_empty()
                || d.fields
                    .get("role")
                    .is_some_and(|r| r.trim().to_lowercase() == self.role.trim().to_lowercase()))
    }
    fn check(&self, d: &Data) -> Result<()> {
        let raw = d.fields.get(&self.key).map(|s| s.trim()).unwrap_or("");
        if !self.applies(d) {
            return need(raw.is_empty(), "field_scope");
        }
        if raw.is_empty() {
            return need(!self.required, "required");
        }
        let valid = match self.widget.as_str() {
            "integer" => raw.parse::<i64>().is_ok(),
            "boolean" => matches!(raw, "true" | "false"),
            "select" => self.choices.iter().any(|c| c == raw),
            "ipv4" => raw.parse::<std::net::Ipv4Addr>().is_ok(),
            "cidr" => raw.parse::<ipnet::IpNet>().is_ok(),
            "url" => reqwest::Url::parse(raw).is_ok_and(|url| {
                url.has_host()
                    && matches!(url.scheme(), "http" | "https")
                    && url.password().is_none()
                    && url.username().is_empty()
            }),
            "vlans" => return vlan_ids(raw).map(|_| ()),
            "text" => true,
            _ => false,
        };
        need(valid, "field_value")
    }
}
pub fn vlan_ids(raw: &str) -> Result<BTreeSet<u16>> {
    let mut ids = BTreeSet::new();
    for part in raw.split(',') {
        let (low, high) = part.split_once('-').unwrap_or((part, part));
        let a = low.trim().parse::<u16>().map_err(|_| "vlans")?;
        let b = high.trim().parse::<u16>().map_err(|_| "vlans")?;
        need(a >= 1 && a <= b && b <= 4094, "vlans")?;
        for n in a..=b {
            need(ids.insert(n), "vlans")?
        }
    }
    Ok(ids)
}
impl Catalog {
    pub fn can_define(&self, a: &Actor) -> bool {
        self.admin(a) || (a.mode == "schema" && self.users[&a.uid].schema)
    }
    pub fn validate_fields(&self, d: &Data) -> Result<()> {
        for k in d.fields.keys().filter(|k| k.starts_with("x_")) {
            need(self.definitions.contains_key(k), "field_unknown")?
        }
        for f in self.definitions.values() {
            f.check(d)?
        }
        Ok(())
    }
    pub fn define(&mut self, a: &Actor, v: &V) -> Result<V> {
        need(self.can_define(a), "forbidden")?;
        let mut f: Field = parse(v["field"].clone())?;
        f.validate()?;
        let old = self.definitions.get(&f.key).cloned();
        let rev = old.as_ref().map(|p| p.rev).unwrap_or(0);
        need(f.rev == rev, "conflict")?;
        if !self.admin(a) {
            need(old.is_none() && !f.required, "forbidden")?
        }
        if let Some(ref p) = old {
            need(
                p.kind == f.kind && p.role == f.role && p.widget == f.widget,
                "immutable",
            )?;
        }
        let count = self
            .items
            .values()
            .filter(|r| !r.deleted && f.applies(&r.data) && self.level(a, &r.data.id) > 0)
            .count();
        let plan = hash(&json!([a.uid, self.epoch, f]).to_string());
        f.rev += 1;
        self.definitions.insert(f.key.clone(), f.clone());
        self.check()?;
        if v["preview"] != true {
            need(s(v, "plan") == plan, "conflict")?;
            self.event(
                a,
                "schema.define",
                "",
                f.rev,
                json!({"before":old,"after":f}),
            );
        }
        Ok(json!({"field":f,"visible":count,"plan":plan}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ranges() {
        assert_eq!(vlan_ids("1, 10,20-22,4094").unwrap().len(), 6);
        for x in [
            "0", "4095", "10,10", "2-1", "1-10,5", "", "1,", "a", "10-12-13",
        ] {
            assert!(vlan_ids(x).is_err(), "{x}")
        }
    }
}
