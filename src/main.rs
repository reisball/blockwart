mod actions;
mod activity;
mod browser_session;
mod cards;
mod compute;
mod context;
mod formats;
mod interfaces;
mod jobs;
mod mcp_http;
mod model;
mod network;
mod project_feed;
mod project_reads;
mod projects;
mod proxmox;
mod read;
mod references;
mod responsible;
mod routes;
mod runbooks;
mod safe;
mod schema;
mod sources;
mod updates;
mod work;
use axum::{
    Json, Router,
    body::Body,
    extract::{DefaultBodyLimit, Path, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use model::*;
use serde_json::{Value as V, json};
use std::{collections::BTreeMap as Map, path::PathBuf, sync::Arc};
use surrealdb::{
    Surreal,
    engine::local::{Db, SurrealKv},
};
use tokio::sync::Mutex;

struct Server {
    safe_epoch: u64,
    safe_key: Option<zeroize::Zeroizing<[u8; 32]>>,
    db: Surreal<Db>,
    catalog: Catalog,
    sessions: Map<String, (String, i64)>,
    mcp_activity: Map<String, V>,
    attempts: Map<String, (u32, i64)>,
    setup: String,
    connection: V,
    root: PathBuf,
}
type App = Arc<Mutex<Server>>;
fn time() -> i64 {
    chrono::Utc::now().timestamp()
}
impl Server {
    async fn commit(&mut self, mut next: Catalog) -> Result<()> {
        next.epoch = self.catalog.epoch + 1;
        let data = serde_json::to_string(&next).map_err(|_| "storage")?;
        let res = self
            .db
            .query("UPSERT state:current SET payload=$data;")
            .bind(("data", data))
            .await
            .and_then(|r| r.check());
        if res.is_err() {
            return Err("storage");
        }
        self.catalog = next;
        Ok(())
    }
    fn auth(&self, token: &str) -> Result<Actor> {
        let digest = hash(token);
        let a = if let Some((uid, expires)) =
            self.sessions.get(&digest).filter(|(_, end)| *end > time())
        {
            let _ = expires;
            Actor {
                uid: uid.clone(),
                mode: "manage".into(),
                session: true,
                access: json!({"kind":"session"}),
            }
        } else {
            let t = self
                .catalog
                .tokens
                .values()
                .find(|t| t.digest == digest && (t.expires == 0 || t.expires > time()))
                .ok_or("login")?;
            Actor {
                uid: t.uid.clone(),
                mode: t.mode.clone(),
                session: false,
                access: json!({"kind":"token","id":t.id,"label":t.label,"mode":t.mode,"safe":t.safe}),
            }
        };
        need(
            self.catalog.users.get(&a.uid).is_some_and(|u| {
                u.active
                    && (a.mode != "full" || u.role == "admin")
                    && (a.mode != "schema" || u.schema)
            }),
            "login",
        )?;
        Ok(a)
    }
    async fn enter(&mut self, v: &V) -> Result<String> {
        let name = s(v, "name").trim().to_lowercase();
        let key = hash(&name);
        self.attempts.retain(|_, (_, end)| *end > time());
        need(self.attempts.len() < 128, "limit")?;
        let n = self.attempts.entry(key.clone()).or_insert((0, time() + 90));
        need(n.0 < 8, "limit")?;
        n.0 += 1;
        let uid = if self.catalog.users.is_empty() {
            need(
                !self.setup.is_empty() && s(v, "setup") == self.setup,
                "setup",
            )?;
            let mut c = self.catalog.clone();
            let result = c.account(
                &Actor {
                    uid: "".into(),
                    session: true,
                    access: json!({"kind":"session"}),
                    mode: "manage".into(),
                },
                v,
                true,
            )?;
            self.commit(c).await?;
            self.setup.clear();
            let _ = std::fs::remove_file(self.root.join("setup.key"));
            s(&result, "id").to_owned()
        } else {
            let u = self
                .catalog
                .users
                .values()
                .find(|u| u.name.to_lowercase() == name && u.kind == "human" && u.active)
                .ok_or("login")?;
            need(
                actions::matches_password(s(v, "password"), &u.password),
                "login",
            )?;
            u.id.clone()
        };
        self.attempts.remove(&key);
        Ok(uid)
    }
    async fn call(&mut self, token: &str, op: &str, v: &V) -> Result<V> {
        if op == "connection" {
            return Ok(self.connection.clone());
        }
        if op == "status" {
            return Ok(json!({"setup":self.catalog.users.is_empty(),"ready":true}));
        }
        let a = self.auth(token)?;
        if op == "mcp_status" {
            need(self.catalog.admin(&a), "forbidden")?;
            let id = s(v, "id");
            let tok = self.catalog.tokens.get(id).ok_or("missing")?;
            need(tok.expires == 0 || tok.expires > time(), "missing")?;
            return Ok(json!({"last":self.mcp_activity.get(id)}));
        }
        if op == "logout" {
            self.sessions.remove(&hash(token));
            return Ok(json!({"ok":true}));
        }
        self.perform(&a, op, v).await
    }
    async fn perform(&mut self, a: &Actor, op: &str, v: &V) -> Result<V> {
        if op == "safe" {
            return self.safe_action(a, v).await;
        }
        if op == "backup" {
            need(self.catalog.admin(a), "forbidden")?;
            let file = format!("backup-{}-{}.json", self.catalog.epoch, id());
            let mut backup = self.catalog.clone();
            backup.tokens.clear();
            backup.receipts.clear();
            backup.schedules.clear();
            for src in backup.sources.values_mut() {
                src.seconds = 0;
            }
            let data = serde_json::to_vec(&backup).map_err(|_| "storage")?;
            let path = self.root.join(&file);
            std::fs::write(&path, &data).map_err(|_| "storage")?;
            let copy: Catalog =
                serde_json::from_slice(&std::fs::read(path).map_err(|_| "storage")?)
                    .map_err(|_| "storage")?;
            copy.check()?;
            return Ok(json!({"file":file}));
        }
        if matches!(op, "probe" | "vault" | "schedule") {
            return self.integration(&a, op, v).await;
        }
        self.run(&a, op, v).await
    }
    async fn run(&mut self, a: &Actor, op: &str, v: &V) -> Result<V> {
        if matches!(
            op,
            "snapshot" | "accounts" | "history" | "trace" | "find" | "inspect" | "export"
        ) {
            return self.catalog.read(a, op, v);
        }
        let preview = (op == "import" && v["apply"] != true) || v["preview"] == true;
        let keyed = matches!(
            op,
            "save_object" | "comment" | "link" | "retire" | "reference"
        );
        let key = format!("{}:{}:{}", a.uid, op, s(v, "key"));
        let fingerprint = hash(&v.to_string());
        if keyed && !preview {
            need(good_id(s(v, "key")), "key")?;
            if let Some((h, answer)) = self.catalog.receipts.get(&key) {
                need(h == &fingerprint, "conflict")?;
                need(
                    a.mode != "read"
                        && (s(answer, "id").is_empty()
                            || self.catalog.level(a, s(answer, "id")) > 0),
                    "forbidden",
                )?;
                if answer.get("report").is_some() {
                    need(self.catalog.can_report(a, s(answer, "id"), 3), "forbidden")?;
                }
                return Ok(answer.clone());
            }
        }
        if a.mode == "schema" && op != "define_field" {
            return Err("forbidden");
        }
        let mut c = self.catalog.clone();
        let mut result = c.mutate(a, op, v)?;
        if matches!(op, "link" | "import" | "save_object") {
            c.validate_new_placements(&self.catalog)?;
        }
        if preview {
            need(!matches!(op, "account" | "token" | "password"), "forbidden")?;
            if op == "save_object" {
                result["preview"] = self.catalog.save_preview(&c, a, s(&result, "id"));
            }
            return Ok(result);
        }
        if keyed {
            c.receipts.insert(key, (fingerprint, result.clone()));
        }
        self.commit(c).await?;
        if op == "account" && (!s(v, "password").is_empty() || v["active"] == false) {
            self.sessions.retain(|_, (id, _)| id != s(v, "id"))
        }
        if op == "password" {
            self.sessions.retain(|_, (uid, _)| *uid != a.uid)
        }
        Ok(result)
    }
    async fn mcp(
        &mut self,
        a: &Actor,
        v: &V,
        fetched: Option<Result<sources::Fetched>>,
    ) -> Result<V> {
        let id = &v["id"];
        let body = &v["params"];
        let mut ops = vec!["find", "inspect", "trace", "history"];
        let requested = s(body, "name").strip_prefix("blockwart.").unwrap_or("");
        if !matches!(a.mode.as_str(), "read" | "schema")
            && (s(v, "method") == "tools/list"
                || matches!(requested, "save_object" | "link" | "reference" | "comment"))
        {
            let max = if self.catalog.can_create(a) {
                3
            } else {
                self.catalog
                    .items
                    .keys()
                    .map(|i| self.catalog.level(a, i))
                    .max()
                    .unwrap_or(0)
            };
            if max >= 3 {
                ops.extend(["save_object", "link", "reference"])
            }
            if max >= 2 {
                ops.push("comment")
            }
        }
        if a.access["safe"] == true {
            ops.push("safe");
            if self.catalog.admin(a) {
                ops.push("source");
            }
        }
        if self.catalog.can_define(a) {
            ops.push("define_field")
        }
        if self.catalog.admin(a) {
            ops.extend([
                "accounts", "account", "token", "import", "export", "backup", "retire", "probe",
                "schedule",
            ]);
            if !self.catalog.users[&a.uid].vault.is_empty() {
                ops.push("vault")
            }
        }
        let value = match s(v, "method") {
            "initialize" => {
                json!({"serverInfo":{"name":env!("CARGO_PKG_NAME"),"version":env!("CARGO_PKG_VERSION")},"capabilities":{"tools":{}}})
            }
            "ping" => json!({}),
            "tools/list" => {
                static TOOLS: std::sync::LazyLock<Vec<V>> = std::sync::LazyLock::new(|| {
                    serde_json::from_str(include_str!("../agents/tools.json"))
                        .expect("embedded tools.json")
                });
                json!({"tools":TOOLS.iter().filter(|t|s(t,"name").strip_prefix("blockwart.").is_some_and(|op|ops.contains(&op))).collect::<Vec<_>>()})
            }
            "tools/call" => {
                let op = requested;
                let empty = json!({});
                let args = body.get("arguments").unwrap_or(&empty);
                if !ops.contains(&op)
                    || !args.is_object()
                    || (op != "history" && args.get("actor").is_some())
                {
                    return Ok(
                        json!({"jsonrpc":"2.0","id":id,"error":{"code":-32602,"message":"invalid"}}),
                    );
                }
                let mut params = args.clone();
                if op == "history" {
                    if params["compact"] != false {
                        params["compact"] = json!(true);
                    }
                    if num(&params, "limit") == 0 {
                        params["limit"] = json!(10)
                    }
                }
                if op == "accounts" && s(&params, "id").is_empty() && params["compact"] != false {
                    params["compact"] = json!(true);
                }
                let response = if op == "source" {
                    self.source_action(a, &params, fetched).await
                } else {
                    self.perform(a, op, &params).await
                };
                match response {
                    Ok(r) => {
                        let obj = if op == "accounts" {
                            json!({"accounts":r})
                        } else if r.is_array() {
                            json!({"events":r})
                        } else {
                            r
                        };
                        json!({"content":[{"type":"text","text":obj.to_string()}]})
                    }
                    Err(e @ ("work_status" | "work_reference" | "work_priority")) => {
                        json!({"isError":true,"content":[{"type":"text","text":e},{"type":"text","text":"Check inspect(schema=true).work_schema for valid states, references and priorities."}]})
                    }
                    Err("parent_unavailable") => {
                        json!({"isError":true,"content":[{"type":"text","text":"parent_unavailable. Save the parent first or verify access."}]})
                    }
                    Err(e) => json!({"isError":true,"content":[{"type":"text","text":e}]}),
                }
            }
            _ => {
                return Ok(
                    json!({"jsonrpc":"2.0","id":id,"error":{"code":-32601,"message":"method"}}),
                );
            }
        };
        Ok(json!({"jsonrpc":"2.0","id":id,"result":value}))
    }
}
async fn api(
    State(state): State<App>,
    Path(op): Path<String>,
    axum::Extension(test_mcp): axum::Extension<bool>,
    headers: HeaderMap,
    Json(v): Json<V>,
) -> Response {
    let credential = browser_session::token(&headers);
    let token = credential.as_str();
    let mut set_cookie = None;
    let mut res = match op.as_str() {
        "login" => {
            state
                .lock()
                .await
                .login(&v, &headers, &mut set_cookie)
                .await
        }
        "build" => Ok(
            json!({"version":updates::VERSION,"schema":1,"pending":std::path::Path::new(updates::PENDING).exists()}),
        ),
        "updates" => {
            let allowed = {
                let server = state.lock().await;
                server.auth(token).is_ok_and(|a| server.catalog.admin(&a))
            };
            if allowed {
                updates::latest().await
            } else {
                Err("forbidden")
            }
        }
        "source" => {
            let fetched = if sources::remote(&v) {
                Some(sources::fetch(&state, token, &v, false).await)
            } else {
                None
            };
            let mut srv = state.lock().await;
            match srv.auth(token) {
                Ok(actor) => srv.source_action(&actor, &v, fetched).await,
                Err(e) => Err(e),
            }
        }
        _ => state.lock().await.call(token, &op, &v).await,
    };
    if op == "connection"
        && let Ok(row) = &mut res
    {
        row["test_mcp"] = json!(test_mcp);
    }
    if (matches!(op.as_str(), "logout" | "password") && res.is_ok()) || res == Err("login") {
        set_cookie = browser_session::clear(&headers);
    }
    let mut response = match res {
        Ok(r) => Json(r).into_response(),
        Err(e) => {
            let status = match e {
                "login" => 401,
                "forbidden" | "setup" | "parent_unavailable" => 403,
                "missing" => 404,
                "conflict" | "collision" => 409,
                "limit" => 429,
                "storage" => 503,
                _ => 400,
            };
            (
                StatusCode::from_u16(status).unwrap(),
                Json(if e == "parent_unavailable" {
                    json!({"error":e,"hint":"Save the parent first or verify access."})
                } else if matches!(e,"work_status"|"work_reference"|"work_priority"){
                    json!({"error":e,"hint":"Check inspect(schema=true).work_schema for valid states, references and priorities."})
                } else {
                    json!({"error":e})
                }),
            )
                .into_response()
        }
    };
    if let Some(value) = set_cookie {
        response
            .headers_mut()
            .insert(axum::http::header::SET_COOKIE, value.parse().unwrap());
    }
    response
}
async fn asset(Path(name): Path<String>) -> Response {
    let mime = match name.as_str() {
        "index.html" => "text/html; charset=utf-8",
        "app.js" => "text/javascript",
        "plattenblick.svg" => "image/svg+xml",
        "app.css" => "text/css",
        "example.json" => "application/json",
        "SKILL.md" => "text/markdown; charset=utf-8",
        _ => return StatusCode::NOT_FOUND.into_response(),
    };
    match std::fs::read(format!("dist/{name}")) {
        Ok(data) => Response::builder()
            .header("Content-Type", mime)
            .body(Body::from(data))
            .unwrap(),
        _ => StatusCode::NOT_FOUND.into_response(),
    }
}
fn main() -> anyhow::Result<()> {
    serve(std::env::args().nth(1))
}

#[tokio::main(worker_threads = 4)]
async fn serve(command: Option<String>) -> anyhow::Result<()> {
    if command.as_deref() == Some("--latest-release") {
        println!("{}", updates::latest().await.map_err(anyhow::Error::msg)?);
        return Ok(());
    }
    let pending = std::path::Path::new(updates::PENDING).try_exists()?;
    let port = std::env::var("BW_PORT")
        .or_else(|_| std::fs::read_to_string("Port.txt").map(|v| v.trim().to_owned()))
        .unwrap_or("39741".into())
        .parse::<u16>()?;
    anyhow::ensure!(port >= 1024, "Expected port 1024–65535");
    let root = PathBuf::from(std::env::var("BW_DIR").unwrap_or("runtime".into()));
    std::fs::create_dir_all(&root)?;
    let lock = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(root.join("writer.lock"))?;
    lock.try_lock()
        .map_err(|_| anyhow::anyhow!("Directory already in use"))?;
    let dir = root.canonicalize()?.join("catalog");
    let db = Surreal::new::<SurrealKv>(dir.to_str().unwrap()).await?;
    db.use_ns("blockwart").use_db("local").await?;
    db.query("DEFINE TABLE IF NOT EXISTS state SCHEMALESS;")
        .await?
        .check()?;
    let rows: Vec<String> = db
        .query("SELECT VALUE payload FROM state:current")
        .await?
        .check()?
        .take(0)?;
    let mut catalog = if rows.is_empty() {
        Catalog {
            version: 1,
            ..Default::default()
        }
    } else {
        serde_json::from_str(&rows[0])?
    };
    catalog.safe_locked = true;
    catalog.check().map_err(anyhow::Error::msg)?;
    catalog
        .validate_stored_reports()
        .map_err(anyhow::Error::msg)?;
    let private = network::Private::load()?;
    let mut server = Server {
        connection: json!({"local":format!("http://127.0.0.1:{port}/"),"private":private.as_ref().map(network::Private::urls)}),
        safe_epoch: 0,
        safe_key: None,
        db,
        catalog,
        sessions: Map::new(),
        mcp_activity: Map::new(),
        attempts: Map::new(),
        setup: String::new(),
        root,
    };
    let filled = server
        .catalog
        .fill_inventory()
        .map_err(anyhow::Error::msg)?;
    if filled {
        server.catalog.check().map_err(anyhow::Error::msg)?;
    }
    if pending || filled {
        anyhow::ensure!(
            !server.catalog.users.is_empty() && command.is_none(),
            "An update requires an initialized catalog"
        );
        // Validating and reserializing the typed catalog fills compatible missing fields.
        // Never use restore here. It intentionally discards tokens and schedules.
        let previous: V = serde_json::from_str(&rows[0])?;
        if previous != serde_json::to_value(&server.catalog)? {
            server
                .commit(server.catalog.clone())
                .await
                .map_err(anyhow::Error::msg)?;
        }
    }
    if let Some(path) = command {
        anyhow::ensure!(
            server.catalog.users.is_empty(),
            "Restore requires an empty destination"
        );
        let mut copy: Catalog = serde_json::from_slice(&std::fs::read(path)?)?;
        copy.fill_inventory().map_err(anyhow::Error::msg)?;
        copy.check().map_err(anyhow::Error::msg)?;
        copy.validate_stored_reports().map_err(anyhow::Error::msg)?;
        copy.tokens.clear();
        copy.receipts.clear();
        copy.schedules.clear();
        for src in copy.sources.values_mut() {
            src.seconds = 0;
        }
        anyhow::ensure!(
            copy.users
                .values()
                .any(|u| u.kind == "human" && u.role == "admin" && u.active),
            "The backup needs an active human administrator"
        );
        server.commit(copy).await.map_err(anyhow::Error::msg)?;
        server.db.shutdown().await?;
        println!("Restore complete");
        return Ok(());
    }
    if server.catalog.users.is_empty() {
        server.setup = random();
        std::fs::write(server.root.join("setup.key"), &server.setup)?;
    }
    std::fs::write(
        server.root.join("server.pid"),
        std::process::id().to_string(),
    )?;
    let app = Arc::new(Mutex::new(server));
    let host = format!("127.0.0.1:{port}");
    let listener = tokio::net::TcpListener::bind(&host).await?;
    let lan = if let Some(ref p) = private {
        Some(p.bind().await?)
    } else {
        None
    };
    println!("Blockwart http://{host}/");
    let mut router = Router::new()
        .route("/", get(|| asset(Path("index.html".into()))))
        .route("/{name}", get(asset))
        .route("/api/{op}", post(api))
        .route("/mcp", post(mcp_http::handle))
        .layer(DefaultBodyLimit::max(16 * 1024 * 1024))
        .with_state(app.clone());
    if pending {
        // Keep writes, authentication and background work suspended until the
        // host updater verifies both listeners and the packaged UI.
        let ready = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let flag = ready.clone();
        router = router.layer(axum::middleware::from_fn(
            move |req: axum::extract::Request, next: axum::middleware::Next| {
                let flag = flag.clone();
                async move {
                    if !flag.load(std::sync::atomic::Ordering::Acquire)
                        && req.method() != "GET"
                        && !matches!(req.uri().path(), "/api/status" | "/api/build")
                    {
                        return StatusCode::SERVICE_UNAVAILABLE.into_response();
                    }
                    next.run(req).await
                }
            },
        ));
        tokio::spawn(async move {
            while std::path::Path::new(updates::PENDING)
                .try_exists()
                .unwrap_or(true)
            {
                tokio::time::sleep(std::time::Duration::from_millis(100)).await;
            }
            sources::scheduler(app.clone());
            jobs::scheduler(app);
            ready.store(true, std::sync::atomic::Ordering::Release);
        });
    } else {
        sources::scheduler(app.clone());
        jobs::scheduler(app);
    }
    let local = network::guard(
        router.clone(),
        vec![host, format!("localhost:{port}")],
        false,
        true,
        true,
    );
    if let (Some(config), Some((other, tls))) = (private, lan) {
        tokio::select! {
            r=config.serve(other,tls,router)=>r?,
            r=async{axum::serve(listener,local).await}=>r?,
        }
    } else {
        axum::serve(listener, local).await?;
    }
    Ok(())
}
