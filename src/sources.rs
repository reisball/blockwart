use super::*;
use serde::{Deserialize, Serialize};
use std::time::Duration;

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Source {
    pub id: String,
    pub target: String,
    pub entry: String,
    pub seconds: u64,
    pub managed: Map<String, String>,
    provider: String,
    name: String,
    base: String,
    ca: String,
    owner: String,
    rev: u64,
    next: u64,
    success: String,
    attempt: String,
    error: String,
    version: String,
    pending: usize,
}
#[derive(Clone, Serialize)]
struct Resource {
    kind: String,
    name: String,
    node: String,
    fields: Map<String, String>,
}
#[derive(Serialize)]
struct Batch {
    version: String,
    items: Map<String, Resource>,
}
struct Request {
    client: reqwest::Client,
    base: String,
    header: reqwest::header::HeaderValue,
}
impl Request {
    async fn read(&self, path: &str) -> Result<V> {
        let response = self
            .client
            .get(format!("{}/api2/json/{path}", self.base))
            .header(reqwest::header::AUTHORIZATION, self.header.clone())
            .send()
            .await
            .map_err(|_| "source_network")?;
        need(response.status().is_success(), "source_http")?;
        let mut v = jobs::limited(response).await?;
        need(!v["data"].is_null(), "source_format")?;
        Ok(v["data"].take())
    }
    async fn fetch(&self) -> Result<Batch> {
        let ver = self.read("version").await?;
        let version = s(&ver, "version");
        need(!version.is_empty() && version.len() < 80, "source_format")?;
        let data = self.read("cluster/resources").await?;
        let rows = data.as_array().ok_or("source_format")?;
        need(rows.len() <= 10000, "size")?;
        let mut items = Map::new();
        for r in rows {
            let typ = s(r, "type");
            if !matches!(typ, "qemu" | "lxc" | "node")
                || r["template"] == 1
                || r["template"] == true
            {
                continue;
            }
            let node = s(r, "node");
            need(good_id(node), "source_format")?;
            let key = if typ == "node" {
                format!("node/{node}")
            } else {
                let vmid = num(r, "vmid");
                need(vmid > 0, "source_format")?;
                format!("{typ}/{vmid}")
            };
            let name = if typ == "node" {
                format!("Proxmox · {node}")
            } else if !s(r, "name").is_empty() {
                s(r, "name").to_owned()
            } else {
                key.clone()
            };
            let mut fields = Map::new();
            for (field, val) in [
                ("pve_name", name.as_str()),
                ("pve_id", &key),
                ("pve_status", s(r, "status")),
            ] {
                need(!val.is_empty() && val.len() <= 200, "source_format")?;
                fields.insert(field.into(), val.into());
            }
            for (field, attr) in [
                ("pve_cpu", "maxcpu"),
                ("pve_ram", "maxmem"),
                ("pve_disk", "maxdisk"),
            ] {
                if let Some(value) = r[attr].as_f64().filter(|n| *n > 0.0) {
                    fields.insert(
                        field.into(),
                        if attr == "maxcpu" {
                            value.to_string()
                        } else {
                            format!("{:.2} GiB", value / 1073741824.)
                        },
                    );
                }
            }
            let item = Resource {
                kind: typ.into(),
                name,
                node: format!("node/{node}"),
                fields,
            };
            need(items.insert(key, item).is_none(), "duplicate")?;
        }
        need(
            items.values().any(|r| r.kind == "node")
                && items.values().all(|r| items.contains_key(&r.node)),
            "source_nodes",
        )?;
        Ok(Batch {
            version: version.into(),
            items,
        })
    }
}
impl Source {
    fn actor(&self) -> Actor {
        Actor {
            uid: self.owner.clone(),
            mode: "manage".into(),
            session: false,
            access: json!({"kind":"source","label":self.name}),
        }
    }
    fn summary(&self, a: &Actor) -> V {
        let mut out = json!({"id":self.id,"provider":self.provider,"name":self.name,"target":self.target,"rev":self.rev,"seconds":self.seconds,"success":self.success,"attempt":self.attempt,"error":self.error,"version":self.version,"pending":self.pending,"count":self.managed.len(),"own":a.uid==self.owner});
        if a.uid == self.owner {
            out["base"] = json!(self.base);
        }
        out
    }
    fn request(&self, srv: &Server) -> Result<Request> {
        need(self.provider == "proxmox", "config")?;
        need(
            srv.catalog
                .users
                .get(&self.owner)
                .is_some_and(|u| u.active && u.role == "admin"),
            "forbidden",
        )?;
        let url = reqwest::Url::parse(&self.base).map_err(|_| "source_url")?;
        need(
            url.scheme() == "https"
                && url.has_host()
                && url.username().is_empty()
                && url.password().is_none()
                && url.path() == "/"
                && url.query().is_none()
                && url.fragment().is_none(),
            "source_url",
        )?;
        let mut builder = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(5))
            .user_agent("Blockwart-Local");
        if !self.ca.trim().is_empty() {
            need(
                self.ca.len() <= 32000
                    && self.ca.trim().starts_with("-----BEGIN CERTIFICATE-----")
                    && !self.ca.contains("PRIVATE KEY"),
                "source_ca",
            )?;
            builder = builder.add_root_certificate(
                reqwest::Certificate::from_pem(self.ca.as_bytes()).map_err(|_| "source_ca")?,
            );
        }
        Ok(Request {
            base: url.origin().ascii_serialization(),
            header: srv.source_header(&self.owner, &self.entry, &self.target)?,
            client: builder.build().map_err(|_| "network")?,
        })
    }
    fn plan(&self, c: &Catalog, b: &Batch) -> Result<V> {
        let anchor = &c
            .items
            .get(&self.target)
            .filter(|r| !r.deleted)
            .ok_or("missing")?
            .data;
        need(
            anchor.kind == "site" || b.items.values().filter(|r| r.kind == "node").count() == 1,
            "source_anchor",
        )?;
        let mut rows = vec![];
        let mut bases = vec![];
        for (k, r) in &b.items {
            let mut action = "new";
            if let Some(i) = self.managed.get(k) {
                let o = c.items.get(i).ok_or("missing")?;
                bases.push(json!([i, o.rev, c.link_hash(&self.actor(), i)]));
                let old = &o.data.fields;
                let moved = r.kind != "node"
                    && c.edges
                        .get(&format!("pve-{i}"))
                        .is_none_or(|e| Some(&e.to) != self.managed.get(&r.node));
                action = if old.contains_key("pve_missing") {
                    "returned"
                } else if moved || r.fields.iter().any(|(k, v)| old.get(k) != Some(v)) {
                    "update"
                } else {
                    "same"
                };
            }
            rows.push(json!({"key":k,"action":action,"name":r.name,"node":r.node,"fields":r.fields,"id":self.managed.get(k)}));
        }
        for (k, i) in &self.managed {
            if !b.items.contains_key(k) {
                let o = c.items.get(i).ok_or("missing")?;
                bases.push(json!([i, o.rev]));
                rows.push(json!({"key":k,"name":o.data.name,"id":i,"action":if o.data.fields.contains_key("pve_missing"){"same"}else{"missing"}}))
            }
        }
        Ok(
            json!({"plan":hash(&json!([self.id,self.rev,b,bases,c.safe.records.get(&self.entry).map(|r|r.rev)]).to_string()),"version":b.version,"rows":rows}),
        )
    }
    fn merge(&mut self, c: &mut Catalog, b: Batch, plan: &V, auto: bool) -> Result<()> {
        let actor = self.actor();
        self.pending = 0;
        for node_pass in [true, false] {
            for row in plan["rows"].as_array().ok_or("format")? {
                let key = s(row, "key");
                let is_node = key.starts_with("node/");
                if is_node != node_pass {
                    continue;
                }
                let action = s(row, "action");
                if action == "same" {
                    continue;
                }
                if auto
                    && (matches!(action, "new" | "returned")
                        || b.items
                            .get(key)
                            .is_some_and(|r| !self.managed.contains_key(&r.node)))
                {
                    self.pending += 1;
                    continue;
                }
                let i = self.managed.entry(key.into()).or_insert_with(id).clone();
                let existing = c.items.get(&i);
                let rev = existing.map(|o| o.rev).unwrap_or(0);
                let mut d = existing.map(|o| o.data.clone()).unwrap_or_else(|| Data {
                    id: i.clone(),
                    kind: "system".into(),
                    status: "active".into(),
                    parent: self.target.clone(),
                    ..Default::default()
                });
                if let Some(r) = b.items.get(key) {
                    if rev == 0 {
                        d.name = r.name.clone();
                        d.fields.insert(
                            "role".into(),
                            match r.kind.as_str() {
                                "node" => "Proxmox",
                                "qemu" => "VM",
                                _ => "LXC",
                            }
                            .into(),
                        );
                    }
                    d.fields.remove("pve_missing");
                    d.fields.extend(r.fields.clone());
                    let to = if is_node {
                        if c.items[&self.target].data.kind == "host" {
                            Some(self.target.clone())
                        } else {
                            None
                        }
                    } else {
                        self.managed.get(&r.node).cloned()
                    };
                    if let Some(to) = to {
                        let eid = format!("pve-{i}");
                        let next = Edge {
                            id: eid.clone(),
                            from: i.clone(),
                            to,
                            kind: "runs_on".into(),
                            source: "Proxmox".into(),
                            ..Default::default()
                        };
                        if c.edges.get(&eid) != Some(&next) {
                            if let Some(prev) = c.edges.get(&eid).cloned() {
                                need(prev.from == i && prev.source == "Proxmox", "collision")?;
                                c.event(&actor, "unlink", &i, 0, json!(prev));
                            }
                            c.event(&actor, "link", &i, 0, json!(next));
                            c.edges.insert(eid, next);
                        }
                    }
                } else {
                    d.fields.insert("pve_missing".into(), now());
                }
                if c.items.get(&i).is_none_or(|r| r.data != d) {
                    c.save(&actor, d, rev)?;
                }
            }
        }
        self.success = now();
        self.attempt = self.success.clone();
        self.error.clear();
        self.version = b.version;
        self.rev += 1;
        self.next = time() as u64 + self.seconds;
        c.event(
            &actor,
            if auto { "source.sync" } else { "source.import" },
            &self.target,
            0,
            json!({"count":self.managed.len(),"pending":self.pending,"version":self.version}),
        );
        c.sources.insert(self.id.clone(), self.clone());
        c.check()
    }
}
impl Catalog {
    pub fn provider_facts(&self, i: &str) -> V {
        self.sources.values().find(|r|r.target==i||r.managed.values().any(|key|key==i)).map(|r|json!({"provider":"Proxmox","api_version":r.version,"as_of":r.success,"last_error":r.error,"scheduled":r.seconds>0})).unwrap_or(V::Null)
    }
}
impl Server {
    pub(super) async fn source_action(&mut self, a: &Actor, v: &V) -> Result<V> {
        need(
            self.catalog.admin(a)
                && (a.session || a.access["safe"] == true)
                && v["preview"] != true,
            "forbidden",
        )?;
        let mode = s(v, "mode");
        if mode == "list" {
            return Ok(
                json!({"sources":self.catalog.sources.values().map(|src|src.summary(a)).collect::<Vec<_>>()}),
            );
        }
        let mut c = self.catalog.clone();
        if mode == "register" {
            let name = s(v, "name").trim();
            let base = s(v, "base").trim().trim_end_matches('/');
            let target = s(v, "target");
            need(
                v["confirmed"] == true
                    && s(v, "provider") == "proxmox"
                    && (1..=90).contains(&name.len())
                    && c.items.get(target).is_some_and(|r| {
                        !r.deleted && matches!(r.data.kind.as_str(), "host" | "site")
                    }),
                "config",
            )?;
            need(
                !c.sources.values().any(|r| {
                    r.base.eq_ignore_ascii_case(base) || r.name.eq_ignore_ascii_case(name)
                }),
                "duplicate",
            )?;
            let src = Source {
                id: id(),
                owner: a.uid.clone(),
                base: base.into(),
                provider: "proxmox".into(),
                name: name.into(),
                target: target.into(),
                entry: s(v, "entry").into(),
                ca: s(v, "ca").into(),
                rev: 1,
                ..Default::default()
            };
            src.request(self)?;
            c.event(a, "source.register", target, 0, json!({"id":src.id}));
            c.sources.insert(src.id.clone(), src.clone());
            self.commit(c).await?;
            return Ok(src.summary(a));
        }
        let mut src = c.sources.get(s(v, "id")).cloned().ok_or("missing")?;
        need(src.rev == num(v, "rev"), "conflict")?;
        if mode == "disconnect" {
            need(v["confirmed"] == true, "config")?;
            c.sources.remove(&src.id);
            c.event(a, "source.disconnect", &src.target, 0, json!({"id":src.id}));
            self.commit(c).await?;
            return Ok(json!({"ok":true}));
        }
        need(src.owner == a.uid, "forbidden")?;
        if mode == "schedule" {
            let seconds = v["seconds"].as_u64().ok_or("config")?;
            need(
                seconds == 0
                    || (!src.managed.is_empty()
                        && v["confirmed"] == true
                        && (300..=604800).contains(&seconds)),
                "config",
            )?;
            src.seconds = seconds;
            src.next = 0;
            src.rev += 1;
            c.event(
                a,
                "source.schedule",
                &src.target,
                0,
                json!({"id":src.id,"seconds":seconds}),
            );
            c.sources.insert(src.id.clone(), src.clone());
            self.commit(c).await?;
            return Ok(src.summary(a));
        }
        need(matches!(mode, "preview" | "apply"), "config")?;
        let b = src.request(self)?.fetch().await?;
        let plan = src.plan(&c, &b)?;
        if mode == "preview" {
            c.event(a, "source.preview", &src.target, 0, json!({"id":src.id}));
            self.commit(c).await?;
            return Ok(plan);
        }
        need(s(&plan, "plan") == s(v, "plan"), "conflict")?;
        src.merge(&mut c, b, &plan, false)?;
        self.commit(c).await?;
        Ok(src.summary(a))
    }
}
pub(super) fn scheduler(state: App) {
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(3)).await;
            let ids: Vec<_> = state
                .lock()
                .await
                .catalog
                .sources
                .values()
                .filter(|s| s.seconds > 0 && s.next <= time() as u64)
                .map(|s| s.id.clone())
                .collect();
            for key in ids {
                let (mut src, request, revision) = {
                    let srv = state.lock().await;
                    let Some(src) = srv.catalog.sources.get(&key).filter(|s| s.seconds > 0) else {
                        continue;
                    };
                    if srv.safe_key.is_none() {
                        continue;
                    }
                    (
                        src.clone(),
                        src.request(&srv),
                        srv.catalog.safe.records.get(&src.entry).map(|r| r.rev),
                    )
                };
                let result = match request {
                    Ok(req) => req.fetch().await,
                    Err(e) => Err(e),
                };
                let mut srv = state.lock().await;
                if srv.safe_key.is_none()
                    || srv
                        .catalog
                        .sources
                        .get(&key)
                        .is_none_or(|s| s.rev != src.rev)
                    || srv.catalog.safe.records.get(&src.entry).map(|r| r.rev) != revision
                {
                    continue;
                }
                let mut c = srv.catalog.clone();
                let outcome = result.and_then(|b| {
                    src.request(&srv)?;
                    let p = src.plan(&c, &b)?;
                    src.merge(&mut c, b, &p, true)
                });
                if let Err(e) = outcome {
                    c = srv.catalog.clone();
                    let s = c.sources.get_mut(&key).unwrap();
                    s.attempt = now();
                    s.error = e.into();
                    s.next = time() as u64 + s.seconds;
                    s.rev += 1;
                    c.event(
                        &src.actor(),
                        "source.error",
                        &src.target,
                        0,
                        json!({"code":e}),
                    );
                }
                if srv.commit(c).await.is_err() {
                    eprintln!("source storage error")
                }
            }
        }
    });
}
