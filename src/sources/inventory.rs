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
            match r.metric.as_str() {
                "cpu" => p.field(
                    "cpu",
                    "cpu",
                    format!(
                        "{} {}",
                        r.value,
                        if r.unit == "vcpu" {
                            "vCPU"
                        } else {
                            "logical CPU"
                        }
                    ),
                ),
                "memory" => p.field("memory", "memory", size(r.value)),
                "storage" => p.field("storage", "disk", size(r.value)),
                _ => (),
            }
        }
        let config = &sample.config;
        if let Some(obj) = config["features"].as_object() {
            for (key, value) in obj {
                p.configured("features", if key == "os_type" { "os" } else { key }, value);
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
                    && old != value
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
            if (matches!(group.as_str(), "network" | "features" | "devices")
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
            if !v.is_null() {
                data[section][key] = v;
            }
            locks.insert(path, group.into());
        }
        *d = parse(data)?;
        Ok(())
    }
}
fn read<'a>(row: &'a V, path: &str) -> &'a V {
    let (a, b) = path.split_once('.').unwrap_or_default();
    &row[a][b]
}
fn size(bytes: f64) -> String {
    for (n, unit) in [(30, "GiB"), (20, "MiB"), (10, "KiB")] {
        let multiple = (1u64 << n) as f64;
        if bytes >= multiple && bytes % multiple == 0.0 {
            return format!("{} {unit}", bytes / multiple);
        }
    }
    format!("{bytes} B")
}
fn ports(sample: &compute::Sample) -> &[V] {
    sample.config["interfaces"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default()
}
impl Source {
    // The typed resource API is a projection of the locked inventory fields.
    // Quantities written by size() are lossless, including non-integral GiB.
    pub(crate) fn measurements(&self, d: &Data) -> Vec<compute::Resource> {
        let Some(locks) = self.locks.get(&d.id) else {
            return vec![];
        };
        let platform = d.class() == "platform";
        let scope = if platform { "capacity" } else { "allocation" };
        [("cpu", "cpu"), ("memory", "memory"), ("disk", "storage")]
            .into_iter()
            .filter_map(|(key, metric)| {
                if !locks.contains_key(&format!("fields.{key}")) {
                    return None;
                }
                let (n, unit) = d.fields.get(key)?.split_once(' ')?;
                let n = n.parse::<f64>().ok()?;
                let (unit, multiple) = match unit {
                    "logical CPU" => ("logical_cpu", 1),
                    "vCPU" => ("vcpu", 1),
                    "GiB" => ("bytes", 1 << 30),
                    "MiB" => ("bytes", 1 << 20),
                    "KiB" => ("bytes", 1 << 10),
                    "B" => ("bytes", 1),
                    _ => return None,
                };
                let scope = if platform && key == "disk" {
                    "root_filesystem"
                } else {
                    scope
                };
                Some(compute::Resource::new(
                    metric,
                    scope,
                    unit,
                    n * multiple as f64,
                ))
            })
            .collect()
    }
    pub(super) fn project_previous(&self, c: &Catalog, i: &str) -> compute::Sample {
        let mut sample = self.samples.get(i).cloned().unwrap_or_default();
        if let Some(item) = c.items.get(i)
            && self.locks.contains_key(i)
        {
            sample.resources = self.measurements(&item.data);
            if let Some(t) = &item.data.compute {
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
        if let Some(locks) = self.locks.get(&old.id) {
            let (old, new) = (json!(old), json!(new));
            need(
                locks
                    .keys()
                    .all(|path| read(&old, path) == read(&new, path)),
                "source_locked",
            )?;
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
        let mut list = Projection::system(sample).replacements(d, self.locks.get(&d.id));
        if let Some(ids) = self.ports.get(&d.id) {
            for port in ports(sample) {
                if let Some(item) = ids.get(s(port, "slot")).and_then(|i| c.items.get(i)) {
                    bases.push(json!([item.data.id, item.rev]));
                    list.extend(
                        Projection::interface(port)
                            .replacements(&item.data, self.locks.get(&item.data.id)),
                    );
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
                Projection::interface(row).write(
                    &mut nic,
                    self.locks.entry(key.clone()).or_default(),
                    sample,
                )?;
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
        self.locks.retain(|_, locks| {
            locks.retain(|_, group| match group.as_str() {
                "network" => options.network,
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
