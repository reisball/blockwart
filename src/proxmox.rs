//! Proxmox configuration is untrusted and may contain passwords, keys and arguments.
//! Project only named, validated values at the HTTP boundary.
use super::*;
use serde::{Deserialize, Serialize};
use std::net::IpAddr;

#[derive(Clone, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Options {
    pub label: String,
    pub show_id: bool,
    pub show_name: bool,
    pub cpu: bool,
    pub memory: bool,
    pub storage: bool,
    pub network: bool,
    pub reported_ips: bool,
    pub features: bool,
    pub os: Option<bool>,
    pub devices: bool,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            label: String::new(),
            show_id: true,
            show_name: false,
            cpu: true,
            memory: true,
            storage: true,
            network: false,
            reported_ips: false,
            features: false,
            os: None,
            devices: false,
        }
    }
}

impl Options {
    pub fn resource(&self, metric: &str) -> bool {
        match metric {
            "cpu" => self.cpu,
            "memory" => self.memory,
            "storage" => self.storage,
            _ => false,
        }
    }
    pub fn os_enabled(&self) -> bool {
        self.os.unwrap_or(self.features)
    }
    pub fn syncs_path(&self, path: &str) -> bool {
        match path {
            "compute.state" | "compute.type" => true,
            "fields.os" => self.os_enabled(),
            "fields.reported_addresses" => self.reported_ips,
            "fields.passthrough" => self.devices,
            "fields.on_boot" | "fields.privileged" | "fields.guest_agent" | "fields.nesting"
            | "fields.keyctl" | "fields.fuse" => self.features,
            _ => path
                .strip_prefix("resources.")
                .map_or(self.network, |key| self.resource(key)),
        }
    }
    pub fn detailed(&self) -> bool {
        self.network || self.features || self.devices || self.os_enabled()
    }
    pub fn restrict(&self, sample: &mut compute::Sample) {
        sample.resources.retain(|r| self.resource(&r.metric));
        if !self.reported_ips {
            sample.reported_network = V::Null;
        }
        if !self.show_name {
            sample.reported_name.clear()
        }
        if let Some(map) = sample.config.as_object_mut() {
            if let Some(f) = map.get_mut("features").and_then(V::as_object_mut) {
                f.retain(|k, _| {
                    if k == "os_type" {
                        self.os_enabled()
                    } else {
                        self.features
                    }
                });
            }
            map.retain(|key, _| match key.as_str() {
                "interfaces" => self.network,
                "features" => self.features || self.os_enabled(),
                "devices" => self.devices,
                "status" => self.detailed(),
                _ => false,
            });
            if !self.detailed() || (map.len() <= 1 && sample.config["status"] != "unavailable") {
                sample.config = V::Null
            }
        }
    }
    pub fn project(&self, v: &V, lxc: bool) -> V {
        let Some(raw) = v.as_object().filter(|o| !o.is_empty()) else {
            return json!({"status":"unavailable"});
        };
        let mut out = json!({"status":"configured"});
        if self.network {
            let mut rows = Map::new();
            for key in raw.keys() {
                let Some(n) =
                    number(key, "net").or_else(|| if lxc { None } else { number(key, "ipconfig") })
                else {
                    continue;
                };
                rows.entry(n).or_insert_with(|| interface(v, n, lxc));
            }
            out["interfaces"] = json!(rows.into_values().collect::<Vec<_>>());
        }
        let mut f = json!({});
        if self.os_enabled() && good_id(s(v, "ostype")) {
            f["os_type"] = json!(s(v, "ostype"));
        }
        if self.features {
            if let Some(b) = boolean(&v["onboot"], false) {
                f["on_boot"] = json!(b);
            }
            if lxc {
                if let Some(b) = boolean(&v["unprivileged"], false) {
                    f["privileged"] = json!(!b);
                }
                let flags = properties(s(v, "features"));
                for key in ["nesting", "keyctl", "fuse"] {
                    if let Some(b) = boolean(&json!(flags.get(key)), false) {
                        f[key] = json!(b)
                    }
                }
            } else {
                let agent = &v["agent"];
                let flags = properties(agent.as_str().unwrap_or_default());
                let enabled = flags.get("enabled").or_else(|| flags.get(""));
                if let Some(b) =
                    boolean(&enabled.map_or_else(|| agent.clone(), |x| json!(x)), false)
                {
                    f["guest_agent"] = json!(b)
                }
            }
        }
        if self.features || self.os_enabled() {
            out["features"] = f;
        }
        if self.devices {
            let mut devices = vec![];
            for (key, value) in raw {
                let prefix = if lxc { "dev" } else { "hostpci" };
                if number(key, prefix).is_none() {
                    continue;
                }
                let props = properties(value.as_str().unwrap_or_default());
                let mut row = json!({"slot":key});
                if lxc {
                    if let Some(path) = props.get("path").or_else(|| props.get(""))
                        && path.starts_with("/dev/")
                        && path.len() <= 128
                        && path[5..].split('/').all(good_id)
                    {
                        row["path"] = json!(path);
                    }
                } else {
                    if let Some(pci) = props.get("host").or_else(|| props.get(""))
                        && pci.len() <= 128
                        && !pci.is_empty()
                        && pci
                            .bytes()
                            .all(|c| c.is_ascii_hexdigit() || b":.;".contains(&c))
                    {
                        row["pci"] = json!(pci);
                    }
                    if let Some(mapping) = props.get("mapping").filter(|m| good_id(m)) {
                        row["mapping"] = json!(mapping);
                    }
                    for flag in ["pcie", "x-vga"] {
                        if let Some(b) = boolean(&json!(props.get(flag)), false) {
                            row[flag] = json!(b)
                        }
                    }
                }
                devices.push(row)
            }
            out["devices"] = json!(devices);
        }
        out
    }
}

/// LXC now reports the same address list as QEMU. Older LXC responses use inet/inet6.
pub fn reported_network(v: &V, lxc: bool) -> V {
    let Some(list) = (if lxc { v } else { &v["result"] }).as_array() else {
        return json!({"status":"unavailable"});
    };
    let mut interfaces = vec![];
    for nic in list.iter().take(128) {
        let name = s(nic, "name");
        if name == "lo" || name.len() > 96 || name.chars().any(char::is_control) {
            continue;
        }
        let mut row = json!({"name":name});
        add_mac(&mut row, s(nic, "hardware-address"));
        if lxc && row.get("mac").is_none() {
            add_mac(&mut row, s(nic, "hwaddr"));
        }
        let mut addresses = std::collections::BTreeSet::new();
        if let Some(ips) = nic["ip-addresses"].as_array() {
            for ip in ips.iter().take(128) {
                if let Ok(addr) = s(ip, "ip-address").parse::<IpAddr>()
                    && !addr.is_loopback()
                    && !addr.is_unspecified()
                {
                    let prefix = ip["prefix"]
                        .as_u64()
                        .filter(|n| *n <= if addr.is_ipv4() { 32 } else { 128 });
                    addresses
                        .insert(prefix.map_or_else(|| addr.to_string(), |n| format!("{addr}/{n}")));
                }
            }
        }
        if lxc && addresses.is_empty() {
            for k in ["inet", "inet6"] {
                let text = s(nic, k);
                if let Some(addr) = text
                    .parse::<ipnet::IpNet>()
                    .ok()
                    .map(|n| n.addr())
                    .or_else(|| text.parse::<IpAddr>().ok())
                    && !addr.is_loopback()
                    && !addr.is_unspecified()
                {
                    addresses.insert(text.to_string());
                }
            }
        }
        if !addresses.is_empty() {
            row["addresses"] = json!(addresses);
            interfaces.push(row)
        }
    }
    interfaces.sort_by(|a, b| s(a, "name").cmp(s(b, "name")));
    json!({"status":"reported","interfaces":interfaces})
}

fn number(key: &str, prefix: &str) -> Option<u16> {
    let s = key.strip_prefix(prefix)?;
    s.parse::<u16>().ok().filter(|n| n.to_string() == s)
}
fn boolean(v: &V, default: bool) -> Option<bool> {
    if v.is_null() {
        return Some(default);
    }
    if *v == 1 || *v == true || matches!(v.as_str(), Some("1" | "on" | "yes" | "true")) {
        return Some(true);
    }
    if *v == 0 || *v == false || matches!(v.as_str(), Some("0" | "off" | "no" | "false")) {
        return Some(false);
    }
    None
}
fn properties(value: &str) -> Map<&str, &str> {
    value
        .split(',')
        .filter(|p| !p.is_empty())
        .map(|part| part.split_once('=').unwrap_or(("", part)))
        .collect()
}
fn interface(v: &V, n: u16, lxc: bool) -> V {
    let slot = format!("net{n}");
    let cfg = properties(s(v, &slot));
    let cloud = properties(s(v, &format!("ipconfig{n}")));
    let mut row = json!({"slot":slot});
    for key in ["name", "bridge", "type"] {
        if let Some(x) = cfg.get(key).filter(|x| good_id(x)) {
            row[key] = json!(x)
        }
    }
    if let Some(mac) = cfg.get("hwaddr").or_else(|| cfg.get("macaddr")) {
        add_mac(&mut row, mac)
    }
    for model in [
        "virtio", "e1000", "e1000e", "rtl8139", "vmxnet3", "ne2k_pci", "i82551", "i82557b",
        "i82559er",
    ] {
        if let Some(mac) = cfg.get(model) {
            row["model"] = json!(model);
            add_mac(&mut row, mac)
        }
    }
    if let Some(tag) = cfg
        .get("tag")
        .and_then(|x| x.parse::<u16>().ok())
        .filter(|x| (1..=4094).contains(x))
    {
        row["vlan"] = json!(tag)
    }
    if let Some(trunks) = cfg
        .get("trunks")
        .filter(|t| t.len() <= 512 && t.bytes().all(|x| x.is_ascii_digit() || b";-".contains(&x)))
    {
        row["trunks"] = json!(trunks)
    }
    for flag in ["firewall", "link_down"] {
        if cfg.contains_key(flag)
            && let Some(b) = boolean(&json!(cfg[flag]), false)
        {
            row[flag] = json!(b)
        }
    }
    let ip = if lxc { &cfg } else { &cloud };
    for k in ["ip", "ip6", "gw", "gw6"] {
        let Some(value) = ip.get(k).copied() else {
            continue;
        };
        let six = k.ends_with('6');
        let valid = value
            .parse::<IpAddr>()
            .is_ok_and(|addr| addr.is_ipv6() == six)
            || (k.starts_with("ip")
                && (matches!(value, "dhcp" | "manual")
                    || (six && value == "auto")
                    || value
                        .parse::<ipnet::IpNet>()
                        .is_ok_and(|addr| addr.addr().is_ipv6() == six)));
        if valid {
            row[k] = json!(value);
            row["origin"] = json!(if lxc { "lxc" } else { "cloud-init" });
        }
    }
    row
}
fn add_mac(row: &mut V, mac: &str) {
    if mac.len() == 17
        && mac
            .split(':')
            .all(|x| x.len() == 2 && u8::from_str_radix(x, 16).is_ok())
    {
        row["mac"] = json!(mac)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn configuration_is_selective() {
        let options = Options {
            network: true,
            devices: true,
            ..Default::default()
        };
        let raw = json!({"net0":"name=eth0,ip=invalid,ip6=192.0.2.1,tag=4095,secret=discard","dev0":"path=/dev/../etc","net1foo":"ip=dhcp","args":"discard","features":"nesting=1"});
        let projected = options.project(&raw, true);
        assert_eq!(
            projected,
            json!({"status":"configured","interfaces":[{"slot":"net0","name":"eth0"}],"devices":[{"slot":"dev0"}]})
        );
        assert_eq!(
            options.project(&json!({}), false),
            json!({"status":"unavailable"})
        );
    }
    #[test]
    fn os_selection_is_independent_of_guest_flags() {
        let config = json!({"ostype":"debian","features":"nesting=1","description":"Debian 13"});
        let os_only = Options {
            os: Some(true),
            ..Default::default()
        };
        let flags_only = Options {
            os: Some(false),
            features: true,
            ..Default::default()
        };
        assert_eq!(
            os_only.project(&config, true)["features"],
            json!({"os_type":"debian"})
        );
        let flags = flags_only.project(&config, true);
        assert!(flags["features"].get("os_type").is_none());
        assert_eq!(flags["features"]["nesting"], true);
        assert!(
            Options {
                features: true,
                ..Default::default()
            }
            .os_enabled()
        );
    }
    #[test]
    fn current_lxc_addresses_are_deduplicated() {
        let raw = json!([{"name":"eth0","inet":"192.0.2.2/24","ip-addresses":[{"ip-address":"2001:db8::1","prefix":64},{"ip-address":"2001:db8::1","prefix":64},{"ip-address":"::1"}]}]);
        assert_eq!(
            reported_network(&raw, true)["interfaces"][0]["addresses"],
            json!(["2001:db8::1/64"])
        );
        assert_eq!(reported_network(&raw, false)["status"], "unavailable");
    }
}
