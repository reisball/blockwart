//! Map a sanitized response onto the same Data and Nic records as the editor.
//! The source keeps ownership paths, not a second guest configuration.
use super::*;

type Locks = Map<String, String>;
#[derive(Default)]
pub(super) struct Projection(Map<String, (&'static str, V)>);
impl Projection {
    fn put(&mut self, group: &'static str, path: &str, value: V) {
        self.0.insert(path.into(), (group, value));
    }
    fn field(&mut self, group: &'static str, key: &str, value: impl ToString) {
        self.put(group, &format!("fields.{key}"), json!(value.to_string()));
    }
    fn configured(&mut self, group: &'static str, key: &str, value: &V) {
        if let Some(text) = value.as_str() {
            self.field(group, key, text)
        } else if let Some(flag) = value.as_bool() {
            self.field(group, key, flag)
        }
    }
    pub(super) fn system(sample: &compute::Sample) -> Self {
        let mut p = Self::default();
        p.put("identity", "compute.type", V::Null); // filled by the caller
        if !sample.state.is_empty() {
            p.put("state", "compute.state", json!(sample.state))
        }
        for r in &sample.resources {
            let group = match r.metric.as_str() {
                "cpu" => "cpu",
                "memory" => "memory",
                "storage" => "storage",
                _ => continue,
            };
            p.put(group, &format!("resources.{group}"), json!(r));
        }
        let config = &sample.config;
        if let Some(obj) = config["features"].as_object() {
            for (key, value) in obj {
                if key == "os_type" {
                    p.configured("os", "os", value);
                } else {
                    p.configured("features", key, value);
                }
            }
        }
        if let Some(devices) = config["devices"].as_array() {
            let entries: Vec<_> = devices
                .iter()
                .map(|dev| {
                    let mut parts = vec![s(dev, "slot")];
                    for key in ["path", "pci", "mapping"] {
                        if !s(dev, key).is_empty() {
                            parts.push(s(dev, key))
                        }
                    }
                    if dev["pcie"] == true {
                        parts.push("PCIe")
                    }
                    if dev["x-vga"] == true {
                        parts.push("VGA")
                    }
                    parts.join(" · ")
                })
                .collect();
            if !entries.is_empty() {
                p.field("devices", "passthrough", entries.join("\n"))
            }
        }
        if let Some(nic) = ports(sample).first() {
            let addr = ["ip", "ip6"].iter().map(|key| s(nic, key)).find(|ip| {
                ip.split('/')
                    .next()
                    .unwrap_or("")
                    .parse::<std::net::IpAddr>()
                    .is_ok()
            });
            if let Some(addr) = addr {
                p.field("network", "address", addr.split('/').next().unwrap());
                p.field("network", "address_mode", "static");
            } else if s(nic, "ip") == "dhcp" {
                p.field("network", "address_mode", "dynamic");
            }
        }
        if let Some(rows) = sample.reported_network["interfaces"].as_array() {
            let addresses: Vec<_> = rows
                .iter()
                .flat_map(|row| {
                    row["addresses"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(|addr| {
                            addr.as_str().map(|ip| format!("{} {ip}", s(row, "name")))
                        })
                })
                .collect();
            if !addresses.is_empty() {
                p.field("reported_ips", "reported_addresses", addresses.join("\n"))
            }
        }
        p
    }
    fn interface(port: &V) -> Self {
        let mut p = Self::default();
        p.put("network", "nic.type", json!("virtual"));
        for (attr, path) in [("mac", "nic.mac"), ("vlan", "nic.untagged")] {
            if let Some(v) = port.get(attr) {
                p.put("network", path, v.clone())
            }
        }
        let tags = s(port, "trunks").replace(';', ",");
        if !tags.is_empty()
            && crate::schema::vlan_ids(&tags)
                .is_ok_and(|set| !set.contains(&(port["vlan"].as_u64().unwrap_or(0) as u16)))
        {
            p.put("network", "nic.tagged", json!(tags));
        }
        let mut modes = std::collections::BTreeSet::new();
        let mut addresses = vec![];
        for k in ["ip", "ip6"] {
            match s(port, k) {
                "dhcp" => {
                    modes.insert("dhcp");
                }
                "auto" => {
                    modes.insert("slaac");
                }
                ip if ip.parse::<ipnet::IpNet>().is_ok() => {
                    addresses.push(ip);
                    modes.insert("static");
                }
                ip if ip.parse::<std::net::IpAddr>().is_ok() => {
                    p.field("network", k, ip);
                    modes.insert("static");
                }
                _ => (),
            }
        }
        if !addresses.is_empty() {
            p.put("network", "nic.addresses", json!(addresses))
        }
        if !modes.is_empty() {
            p.put(
                "network",
                "nic.assignment",
                json!(if modes.len() > 1 {
                    "mixed"
                } else {
                    modes.first().unwrap()
                }),
            )
        }
        for k in [
            "bridge",
            "model",
            "gw",
            "gw6",
            "firewall",
            "link_down",
            "origin",
            "type",
            "slot",
        ] {
            p.configured(
                "network",
                match k {
                    "type" => "adapter",
                    "origin" => "address_origin",
                    _ => k,
                },
                &port[k],
            )
        }
        p
    }
    fn preview(mut self, src: &Source, d: &Data) -> Vec<V> {
        if let Some(modes) = src.field_modes.get(&d.id) {
            self.0.retain(|path, _| !modes.contains_key(path));
        }
        self.replacements(d, src.locks.get(&d.id))
    }
    fn respect_modes(&mut self, modes: &mut Map<String, Locks>, i: &str) {
        if let Some(paths) = modes.get_mut(i) {
            // A missing value (including failed config reads) cannot clear an exception.
            self.0
                .retain(|path, _| paths.get(path).is_none_or(|mode| mode != "manual"));
            paths.retain(|path, mode| mode == "manual" || !self.0.contains_key(path));
            if paths.is_empty() {
                modes.remove(i);
            }
        }
    }
    fn replacements(&self, d: &Data, locks: Option<&Locks>) -> Vec<V> {
        let row = json!(d);
        self.0
            .iter()
            .filter_map(|(path, (_, value))| {
                let old = read(&row, path);
                (!locks.is_some_and(|l| l.contains_key(path))
                    && !old.is_null()
                    && old != ""
                    && old != "unknown"
                    && &old != value
                    && !value.is_null())
                .then(|| json!({"object":d.name,"path":path,"before":old,"after":value}))
            })
            .collect()
    }
    fn write(self, d: &mut Data, locks: &mut Locks, sample: &compute::Sample) -> Result<()> {
        let mut data = json!(d);
        // A successful configuration read can remove a previous setting. An
        // unavailable read cannot. Deselecting options releases ownership first.
        locks.retain(|path, group| {
            if self.0.contains_key(path) {
                return true;
            }
            if (matches!(group.as_str(), "network" | "features" | "devices" | "os")
                && sample.config["status"] == "configured")
                || (group == "reported_ips" && sample.reported_network["status"] == "reported")
            {
                let (section, key) = path.split_once('.').unwrap();
                data[section].as_object_mut().unwrap().remove(key);
                false
            } else {
                true
            }
        });
        for (path, (group, v)) in self.0 {
            let (section, key) = path.split_once('.').unwrap();
            if section == "resources" {
                // A metric is identified by scope and metric, never by its array position.
                let items = data["compute"]["resources"]
                    .as_array_mut()
                    .ok_or("resource")?;
                let mut slots = items
                    .iter_mut()
                    .filter(|r| r["metric"] == key && r["scope"] == v["scope"]);
                if let Some(slot) = slots.next() {
                    need(slots.next().is_none(), "resource")?;
                    *slot = v;
                } else {
                    items.push(v);
                }
                data["fields"]
                    .as_object_mut()
                    .unwrap()
                    .remove(legacy_field(key));
                locks.remove(&format!("fields.{}", legacy_field(key)));
            } else if !v.is_null() {
                data[section][key] = v;
            }
            locks.insert(path, group.into());
        }
        *d = parse(data)?;
        Ok(())
    }
}
fn legacy_field(metric: &str) -> &str {
    if metric == "storage" { "disk" } else { metric }
}

pub(super) fn read(row: &V, path: &str) -> V {
    let (a, b) = path.split_once('.').unwrap_or_default();
    if a != "resources" {
        return row[a][b].clone();
    }
    let scope = compute::primary_scope(s(&row["compute"], "type"), b);
    let mut values: Vec<&V> = row["compute"]["resources"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|r| r["metric"] == b && r["scope"] == scope)
        .collect();
    let old = &row["fields"][legacy_field(b)];
    if !old.is_null() && old != "" {
        values.push(old);
    }
    match values.as_slice() {
        [] => V::Null,
        [only] => (*only).clone(),
        _ => json!(values),
    }
}
fn ports(sample: &compute::Sample) -> &[V] {
    sample.config["interfaces"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default()
}
impl Source {
    pub(crate) fn controls_resource(&self, d: &Data, r: &compute::Resource) -> bool {
        r.scope == compute::primary_scope(d.class(), &r.metric)
            && self
                .locks
                .get(&d.id)
                .is_some_and(|paths| paths.contains_key(&format!("resources.{}", r.metric)))
    }
    fn measurements(&self, d: &Data) -> Vec<compute::Resource> {
        d.compute
            .iter()
            .flat_map(|t| &t.resources)
            .filter(|r| self.controls_resource(d, r))
            .cloned()
            .collect()
    }
    // Only the old importer wrote these locked, losslessly formatted quantities.
    // User-entered text, other measurements and disconnected objects stay untouched.
    pub(super) fn upgrade_quantities(
        &mut self,
        c: &mut Catalog,
        a: &Actor,
        i: &str,
    ) -> Result<bool> {
        let Some(locks) = self.locks.get(i) else {
            return Ok(false);
        };
        let Some(row) = c.items.get(i).filter(|r| !r.deleted) else {
            return Ok(false);
        };
        let mut d = row.data.clone();
        let mut sample = compute::Sample::default();
        for metric in ["cpu", "memory", "storage"] {
            let key = legacy_field(metric);
            if !locks.contains_key(&format!("fields.{key}")) {
                continue;
            }
            let Some((number, unit)) = d.fields.get(key).and_then(|v| v.split_once(' ')) else {
                continue;
            };
            let Ok(n) = number.parse::<f64>() else {
                continue;
            };
            let (unit, multiplier) = match (metric, unit) {
                ("cpu", "logical CPU") => ("logical_cpu", 1),
                ("cpu", "vCPU") => ("vcpu", 1),
                ("memory" | "storage", "GiB") => ("bytes", 1 << 30),
                ("memory" | "storage", "MiB") => ("bytes", 1 << 20),
                ("memory" | "storage", "KiB") => ("bytes", 1 << 10),
                ("memory" | "storage", "B") => ("bytes", 1),
                _ => continue,
            };
            let scope = compute::primary_scope(d.class(), metric);
            if !n.is_finite()
                || n < 0.
                || d.compute.as_ref().is_none_or(|t| {
                    t.resources
                        .iter()
                        .any(|r| r.metric == metric && r.scope == scope)
                })
            {
                continue;
            }
            sample.resources.push(compute::Resource::new(
                metric,
                scope,
                unit,
                n * multiplier as f64,
            ));
        }
        if sample.resources.is_empty() {
            return Ok(false);
        }
        let locks = self.locks.get_mut(i).unwrap();
        let mut projection = Projection::system(&sample);
        projection.0.remove("compute.type");
        projection.write(&mut d, locks, &sample)?;
        c.save(a, d, row.rev)?;
        if let Some((_, paths)) = self.changed.get_mut(i) {
            for path in paths {
                for r in &sample.resources {
                    if *path == format!("fields.{}", legacy_field(&r.metric)) {
                        *path = format!("resources.{}", r.metric)
                    }
                }
            }
        }
        Ok(true)
    }
    pub(super) fn project_previous(&self, c: &Catalog, i: &str) -> compute::Sample {
        let mut sample = self.samples.get(i).cloned().unwrap_or_default();
        if let Some(item) = c.items.get(i)
            && self.locks.contains_key(i)
        {
            sample.resources = self.measurements(&item.data);
            if self.locks[i].contains_key("compute.state")
                && let Some(t) = &item.data.compute
            {
                sample.state = t.state.clone();
            }
        }
        sample
    }
    pub(super) fn metadata(sample: &mut compute::Sample) {
        sample.resources.clear();
        sample.state.clear();
        for part in [&mut sample.config, &mut sample.reported_network] {
            if let Some(obj) = part.as_object_mut() {
                obj.retain(|k, _| k == "status");
            }
        }
    }
    pub(crate) fn owns(&self, id: &str) -> bool {
        self.managed.values().any(|i| i == id)
            || self
                .ports
                .values()
                .any(|ports| ports.values().any(|i| i == id))
    }
    pub(crate) fn check_write(&self, old: &Data, new: &Data) -> Result<()> {
        let paths = self
            .locks
            .get(&old.id)
            .into_iter()
            .flat_map(|m| m.keys())
            .chain(
                self.field_modes
                    .get(&old.id)
                    .into_iter()
                    .flatten()
                    .filter_map(|(path, mode)| (mode == "source").then_some(path)),
            );
        if self.locks.contains_key(&old.id) || self.field_modes.contains_key(&old.id) {
            let (old, new) = (json!(old), json!(new));
            for path in paths {
                need(read(&old, path) == read(&new, path), "source_locked")?;
            }
        }
        Ok(())
    }
    pub(super) fn replacements(
        &self,
        c: &Catalog,
        d: &Data,
        sample: &compute::Sample,
        bases: &mut Vec<V>,
    ) -> Vec<V> {
        let mut list = Projection::system(sample).preview(self, d);
        if let Some(ids) = self.ports.get(&d.id) {
            for port in ports(sample) {
                if let Some(item) = ids.get(s(port, "slot")).and_then(|i| c.items.get(i)) {
                    bases.push(json!([item.data.id, item.rev]));
                    list.extend(Projection::interface(port).preview(self, &item.data));
                }
            }
        }
        list
    }
    fn save_inventory(
        c: &mut Catalog,
        a: &Actor,
        d: Data,
        rev: u64,
        locks: &Locks,
        changes: &mut Map<String, (String, Vec<String>)>,
    ) -> Result<()> {
        let i = d.id.clone();
        let old = c.items.get(&i);
        if old.is_some_and(|o| o.data == d) {
            return Ok(());
        }
        let before = json!(old.map(|o| &o.data));
        let after = json!(d);
        let mut paths: Vec<_> = locks
            .keys()
            .filter(|k| read(&before, k) != read(&after, k))
            .cloned()
            .collect();
        if let Some(prev) = c
            .sources
            .get(s(&a.access, "source"))
            .and_then(|src| src.locks.get(&i))
        {
            paths.extend(
                prev.keys()
                    .filter(|k| !locks.contains_key(*k) && read(&before, k) != read(&after, k))
                    .cloned(),
            );
        }
        c.save(a, d, rev)?;
        if !paths.is_empty() {
            let at = c.items[&i].modified.clone();
            changes.insert(i, (at, paths));
        }
        Ok(())
    }
    pub(super) fn inventory(
        &mut self,
        c: &mut Catalog,
        a: &Actor,
        mut d: Data,
        rev: u64,
        sample: &compute::Sample,
    ) -> Result<()> {
        let i = d.id.clone();
        let mut projection = Projection::system(sample);
        if a.access["upgrade"] == true {
            // A previous release allowed local values alongside observations.
            // Never replace these without an explicit preview.
            for change in projection.replacements(&d, None) {
                projection.0.remove(s(&change, "path"));
            }
        }
        projection.respect_modes(&mut self.field_modes, &i);
        projection.write(&mut d, self.locks.entry(i.clone()).or_default(), sample)?;
        Self::save_inventory(c, a, d, rev, &self.locks[&i], &mut self.changed)?;
        if let Some(rows) = sample.config["interfaces"].as_array() {
            let ids = self.ports.entry(i.clone()).or_default();
            for (slot, id) in ids.iter() {
                if !rows.iter().any(|r| s(r, "slot") == slot) {
                    self.locks.remove(id);
                }
            }
            for row in rows {
                let slot = s(row, "slot");
                let key = ids.entry(slot.into()).or_insert_with(id).clone();
                let existing = c.items.get(&key);
                need(
                    existing.is_none_or(|o| {
                        !o.deleted && o.data.kind == "interface" && o.data.parent == i
                    }),
                    "conflict",
                )?;
                let mut nic = existing.map(|o| o.data.clone()).unwrap_or_else(|| Data {
                    id: key.clone(),
                    kind: "interface".into(),
                    parent: i.clone(),
                    status: "active".into(),
                    name: row["name"].as_str().unwrap_or(slot).into(),
                    nic: Some(crate::interfaces::Nic {
                        connection: "unknown".into(),
                        ..Default::default()
                    }),
                    ..Default::default()
                });
                let mut projection = Projection::interface(row);
                projection.respect_modes(&mut self.field_modes, &key);
                projection.write(&mut nic, self.locks.entry(key.clone()).or_default(), sample)?;
                Self::save_inventory(
                    c,
                    a,
                    nic,
                    existing.map_or(0, |o| o.rev),
                    &self.locks[&key],
                    &mut self.changed,
                )?;
            }
        }
        Ok(())
    }
    pub(super) fn release_options(&mut self, options: &Options) {
        self.field_modes.retain(|_, modes| {
            modes.retain(|path, mode| mode == "manual" || options.syncs_path(path));
            !modes.is_empty()
        });
        self.locks.retain(|_, locks| {
            if let Some(group) = locks.get_mut("fields.os") {
                *group = "os".into();
            }
            locks.retain(|_, group| match group.as_str() {
                "network" => options.network,
                "os" => options.os_enabled(),
                "features" => options.features,
                "reported_ips" => options.reported_ips,
                "devices" => options.devices,
                "identity" | "state" => true,
                k => options.resource(k),
            });
            !locks.is_empty()
        });
    }
}
