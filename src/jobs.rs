use super::*;
use std::time::Duration;
pub(super) fn client() -> Result<reqwest::Client> {
    reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(5))
        .user_agent("Blockwart-Local")
        .build()
        .map_err(|_| "network")
}
pub(super) async fn limited(mut response: reqwest::Response) -> Result<V> {
    let mut bytes = Vec::new();
    while let Some(c) = response
        .chunk()
        .await
        .map_err(|e| if e.is_timeout() { "timeout" } else { "network" })?
    {
        need(bytes.len() + c.len() < 2_000_000, "size")?;
        bytes.extend_from_slice(&c)
    }
    serde_json::from_slice(&bytes).map_err(|_| "format")
}

fn target(d: &Data, key: &str) -> Result<reqwest::Url> {
    need(matches!(key, "monitor" | "release_url"), "config")?;
    let raw = if let Some(value) = d.fields.get(key).filter(|v| !v.is_empty()) {
        value.clone()
    } else if key == "release_url" && d.kind == "service" {
        let repo = d
            .fields
            .get("repository")
            .ok_or("config")?
            .trim()
            .trim_end_matches('/')
            .trim_end_matches(".git");
        let (owner, name) = repo
            .strip_prefix("https://github.com/")
            .and_then(|s| s.split_once('/'))
            .ok_or("config")?;
        need(good_id(owner) && good_id(name), "config")?;
        format!("https://api.github.com/repos/{owner}/{name}/releases/latest")
    } else {
        return Err("config");
    };
    let url = reqwest::Url::parse(&raw).map_err(|_| "invalid_url")?;
    need(
        url.has_host()
            && url.password().is_none()
            && url.username().is_empty()
            && matches!(url.scheme(), "http" | "https")
            && url.fragment().is_none(),
        "invalid_url",
    )?;
    Ok(url)
}
impl Catalog {
    pub fn checks(&self, i: &str) -> Map<String, V> {
        let mut out = Map::new();
        for key in ["monitor", "release_url"] {
            let d = &self.items[i].data;
            if let Ok(url) = target(d, key) {
                let plan = self
                    .schedules
                    .get(i)
                    .and_then(|r| r.get(key))
                    .filter(|p| s(p, "url") == url.as_str());
                let mut config = json!({"url":url.as_str(),"seconds":plan.map(|p|num(p,"seconds")).unwrap_or(0),"next":plan.map(|p|num(p,"next"))});
                if key == "release_url" {
                    config["source"] = json!(if d.fields.get(key).is_some_and(|s| !s.is_empty()) {
                        "explicit"
                    } else {
                        "inferred"
                    });
                    config["verified"] = json!(
                        self.observations
                            .get(i)
                            .is_some_and(|o| o[key]["state"] == "observed")
                    );
                }
                out.insert(key.into(), config);
            } else if d.fields.get(key).is_some_and(|s| !s.is_empty()) {
                out.insert(key.into(), json!({"code":"invalid_url","seconds":0}));
            }
        }
        out
    }
    fn observe(&mut self, i: &str, key: &str, result: Result<V>) -> V {
        let mut obs = result.unwrap_or_else(|e| json!({"state":if matches!(e,"approval_required"|"invalid_url"){"not_probed"}else if key=="release_url"{"unavailable"}else{"error"},"code":e}));
        obs["at"] = json!(now());
        let snapshot = self.observations.entry(i.into()).or_insert(json!({}));
        let attempt = format!("{key}_attempt");
        if obs["state"] == "not_probed" {
            snapshot[attempt] = obs.clone();
            return obs;
        }
        snapshot.as_object_mut().unwrap().remove(&attempt);
        if key == "release_url" && obs["state"] != "observed" {
            obs["last"] = snapshot[key]
                .get("version")
                .unwrap_or(&snapshot[key]["last"])
                .clone();
        }
        snapshot[key] = obs.clone();
        obs
    }
}
async fn probe(d: &Data, key: &str, approved: bool) -> Result<V> {
    let url = target(d, key)?;
    let hosts = std::env::var("BW_ALLOWED_HOSTS").unwrap_or_default();
    need(
        approved
            || url
                .host_str()
                .is_some_and(|h| hosts.split(',').any(|allowed| allowed.trim() == h)),
        "approval_required",
    )?;
    let response = client()?
        .get(url)
        .send()
        .await
        .map_err(|e| if e.is_timeout() { "timeout" } else { "network" })?;
    let status = response.status();
    if !status.is_success() {
        let code = match status.as_u16() {
            403 if response
                .headers()
                .get("x-ratelimit-remaining")
                .is_some_and(|v| v == "0") =>
            {
                "rate_limited"
            }
            429 => "rate_limited",
            401 | 403 => "access_denied",
            404 if key == "release_url" => "release_unavailable",
            _ => "http_error",
        };
        return Ok(
            json!({"state":if key=="release_url"{"unavailable"}else{"failed"},"http":status.as_u16(),"code":code}),
        );
    }
    if key == "release_url" {
        let result = limited(response).await?;
        let rows = result
            .as_array()
            .map(Vec::as_slice)
            .unwrap_or_else(|| std::slice::from_ref(&result));
        for row in rows {
            let tag = s(row, "tag_name").trim();
            need(
                (row["draft"] == true || !tag.is_empty())
                    && tag.len() < 200
                    && ["draft", "prerelease"]
                        .iter()
                        .all(|k| row.get(k).is_none_or(V::is_boolean)),
                "format",
            )?;
            if row["draft"] != true && row["prerelease"] != true {
                return Ok(json!({"state":"observed","version":tag}));
            }
        }
        return Err("no_stable_release");
    }
    if d.fields.get("provider").is_some_and(|p| p == "gatus") {
        let result = limited(response).await?;
        let ok = result["results"]
            .as_array()
            .and_then(|r| r.last())
            .and_then(|x| x["success"].as_bool())
            .ok_or("format")?;
        return Ok(json!({"state":if ok{"ok"}else{"failed"}}));
    }
    Ok(json!({"state":"ok","http":status.as_u16()}))
}
impl Server {
    pub(super) async fn integration(&mut self, a: &Actor, op: &str, v: &V) -> Result<V> {
        let i = s(v, "id");
        need(self.catalog.level(a, i) > 0, "missing")?;
        let r = &self.catalog.items[i];
        let mut c = self.catalog.clone();

        need(v["preview"] != true, "config")?;
        if op == "schedule" || op == "probe" {
            need(self.catalog.admin(a), "forbidden")?;
            let key = s(v, "field");
            let url = match target(&r.data, key) {
                Err("invalid_url") if op == "probe" => {
                    let obs = c.observe(i, key, Err("invalid_url"));
                    c.event(
                        a,
                        "probe",
                        i,
                        0,
                        json!({"field":key,"status":obs["state"],"reason":obs["code"]}),
                    );
                    self.commit(c).await?;
                    return Ok(obs);
                }
                other => other?,
            };
            let plan = c.schedules.get(i).and_then(|r| r.get(key));
            let approved = plan.is_some_and(|p| s(p, "url") == url.as_str());
            let exact =
                v["confirmed"] == true && s(v, "url") == url.as_str() && num(v, "rev") == r.rev;
            if op == "schedule" {
                let seconds = v["seconds"].as_u64().ok_or("config")?;
                need(
                    num(v, "rev") == r.rev
                        && plan.map(|p| num(p, "seconds")).unwrap_or(0)
                            == v["previous"].as_u64().ok_or("config")?,
                    "conflict",
                )?;
                let plans = c.schedules.entry(i.into()).or_default();
                if seconds == 0 {
                    plans.remove(key);
                } else {
                    need(
                        exact
                            && seconds <= 604800
                            && seconds >= if key == "monitor" { 60 } else { 900 },
                        "config",
                    )?;
                    plans.insert(
                        key.into(),
                        json!({"seconds":seconds,"next":0,"url":url.as_str(),"generation":id()}),
                    );
                }
                c.event(
                    a,
                    "schedule",
                    i,
                    r.rev,
                    json!({"field":key,"seconds":seconds}),
                );
                self.commit(c).await?;
                return Ok(json!({"field":key,"seconds":seconds}));
            }
            if v.get("url").is_some() || v["confirmed"] == true {
                need(exact, "conflict")?;
            }
            let obs = c.observe(i, key, probe(&r.data, key, approved || exact).await);
            c.event(
                a,
                "probe",
                i,
                0,
                json!({"field":key,"status":obs["state"],"reason":obs["code"],"http":obs["http"]}),
            );
            self.commit(c).await?;
            return Ok(obs);
        }
        let right = &c.users[&a.uid].vault;
        need(
            (a.session || self.catalog.admin(a))
                && !right.is_empty()
                && r.data.kind == "credential",
            "forbidden",
        )?;
        let mode = s(v, "mode");
        let version = num(v, "version");
        let base = std::env::var("BAO_ADDR").map_err(|_| "config")?;
        let token = std::env::var("BAO_TOKEN").map_err(|_| "config")?;
        need(
            base.starts_with("https://") || base.starts_with("http://127.0.0.1:"),
            "config",
        )?;
        let part = match mode {
            "read" | "write" => "data",
            "delete" => "delete",
            "restore" => "undelete",
            _ => return Err("config"),
        };
        let path = format!(
            "{}/v1/secret/{part}/blockwart/{i}",
            base.trim_end_matches('/')
        );
        let req = if mode == "read" {
            client()?.get(path)
        } else {
            need(
                right == "manage" && self.catalog.level(a, i) >= 3,
                "forbidden",
            )?;
            let body = if mode == "write" {
                need(!s(v, "value").is_empty(), "text")?;
                json!({"options":{"cas":version},"data":{"value":v["value"]}})
            } else {
                need(version > 0, "revision")?;
                json!({"versions":[version]})
            };
            client()?
                .post(path)
                .header("content-type", "application/json")
                .body(body.to_string())
        };
        let action = format!("vault.{mode}");
        let tx = id();
        c.event(
            a,
            &action,
            i,
            0,
            json!({"tx":tx,"state":"pending","version":version}),
        );
        self.commit(c).await?;
        let answer = req.header("X-Vault-Token", token).send().await;
        let result=match answer{
 Ok(resp) if resp.status().is_success()&&mode=="read"=>limited(resp).await.map(|p|json!({"value":p["data"]["data"]["value"],"version":p["data"]["metadata"]["version"]})),
 Ok(resp) if resp.status().is_success()=>Ok(json!({"ok":true})),
 Ok(resp) if resp.status().is_client_error()=>Err("vault_rejected"),
 _=>Err("vault_uncertain")
 };
        let mut c = self.catalog.clone();
        c.event(
            a,
            &action,
            i,
            0,
            json!({"tx":tx,"state":result.as_ref().err().copied().unwrap_or("ok")}),
        );
        self.commit(c).await?;
        result
    }
}

pub(super) fn scheduler(state: App) {
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(2)).await;
            let due = {
                let server = state.lock().await;
                let c = &server.catalog;
                let mut due = vec![];
                for (i, plans) in &c.schedules {
                    let Some(r) = c.items.get(i).filter(|r| !r.deleted) else {
                        continue;
                    };
                    for (k, p) in plans {
                        if num(p, "next") <= time() as u64
                            && target(&r.data, k).is_ok_and(|url| url.as_str() == s(p, "url"))
                        {
                            due.push((r.clone(), k.clone(), p.clone()));
                        }
                    }
                }
                due
            };
            for (r, k, p) in due {
                let i = &r.data.id;
                {
                    let server = state.lock().await;
                    if server
                        .catalog
                        .schedules
                        .get(i)
                        .and_then(|plans| plans.get(&k))
                        != Some(&p)
                    {
                        continue;
                    }
                }
                let started = time() as u64;
                let result = probe(&r.data, &k, true).await;
                let mut server = state.lock().await;
                if server
                    .catalog
                    .schedules
                    .get(i)
                    .and_then(|plans| plans.get(&k))
                    != Some(&p)
                {
                    continue;
                }
                let mut next = server.catalog.clone();
                next.observe(i, &k, result);
                next.schedules.get_mut(i).unwrap().get_mut(&k).unwrap()["next"] =
                    json!(started + num(&p, "seconds"));
                if server.commit(next).await.is_err() {
                    eprintln!("scheduler storage error")
                }
            }
        }
    });
}
