//! Stateless Streamable HTTP. Axum supplies 405 for GET (no standalone SSE).
//! The same listener-specific Host and Origin checks apply as for the local web UI.
use super::*;

const VERSIONS: &[&str] = &["2025-11-25", "2025-06-18", "2025-03-26"];

pub(super) async fn handle(
    State(state): State<App>,
    headers: HeaderMap,
    Json(msg): Json<V>,
) -> Response {
    let token = headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.strip_prefix("Bearer "))
        .unwrap_or("");
    let mut server = state.lock().await;
    let unauthorized = || {
        (
            StatusCode::UNAUTHORIZED,
            [("www-authenticate", "Bearer realm=\"Blockwart\"")],
        )
            .into_response()
    };
    let mut actor = match server.auth(token) {
        Ok(a) if !a.session => a,
        _ => return unauthorized(),
    };
    if headers
        .get("mcp-protocol-version")
        .is_some_and(|h| !VERSIONS.contains(&h.to_str().unwrap_or("")))
    {
        return StatusCode::BAD_REQUEST.into_response();
    }
    let accepts = headers
        .get_all("accept")
        .iter()
        .filter_map(|s| s.to_str().ok())
        .flat_map(|s| s.split(','))
        .map(|s| s.split(';').next().unwrap_or("").trim())
        .collect::<Vec<_>>();
    if !accepts.contains(&"application/json") || !accepts.contains(&"text/event-stream") {
        return StatusCode::NOT_ACCEPTABLE.into_response();
    }
    let method = s(&msg, "method");
    let id = &msg["id"];
    let valid_id = id.is_string() || id.is_i64() || id.is_u64();
    let invalid = || {
        (StatusCode::BAD_REQUEST, Json(json!({"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid request"}}))).into_response()
    };
    if msg["jsonrpc"] != "2.0" {
        return invalid();
    }
    if msg.get("method").is_none() {
        // This transport never sends server requests. Acknowledge client responses.
        if valid_id && (msg.get("result").is_some() ^ msg.get("error").is_some()) {
            return StatusCode::ACCEPTED.into_response();
        }
        return invalid();
    }
    if method.is_empty()
        || msg.get("params").is_some_and(|p| !p.is_object())
        || msg.get("result").is_some()
        || msg.get("error").is_some()
    {
        return invalid();
    }
    if msg.get("id").is_none() {
        // Notifications must never execute tools or produce a JSON-RPC response.
        return if method.starts_with("notifications/") {
            StatusCode::ACCEPTED
        } else {
            StatusCode::BAD_REQUEST
        }
        .into_response();
    }
    if !valid_id || method.starts_with("notifications/") {
        return invalid();
    }
    let args = &msg["params"]["arguments"];
    let fetched = if method == "tools/call"
        && msg["params"]["name"] == "blockwart.source"
        && args.get("actor").is_none()
        && sources::remote(args)
    {
        drop(server);
        let batch = sources::fetch(&state, token, args, true).await;
        server = state.lock().await;
        actor = match server.auth(token) {
            Ok(a) if !a.session => a,
            _ => return unauthorized(),
        };
        Some(batch)
    } else {
        None
    };
    let mut reply = match server.mcp(&actor, &msg, fetched).await {
        Ok(v) => v,
        Err(_) => return StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    };
    let tid = s(&actor.access, "id");
    if method == "initialize" {
        let version = s(&msg["params"], "protocolVersion");
        reply["result"]["protocolVersion"] = json!(if VERSIONS.contains(&version) {
            version
        } else {
            VERSIONS[0]
        });
        // Opaque public ID, never the token value. Lets an installer detect crossed credentials.
        reply["result"]["_meta"] = json!({"blockwart/tokenId":tid});
    }
    if matches!(method, "tools/list" | "tools/call")
        && reply["result"].is_object()
        && reply["result"]["isError"] != true
        && !headers.contains_key("x-blockwart-check")
    {
        let Server {
            mcp_activity,
            catalog,
            ..
        } = &mut *server;
        mcp_activity.retain(|id, _| catalog.tokens.contains_key(id));
        mcp_activity.insert(tid.to_owned(), json!({"at":now(),"method":method}));
    }
    Json(reply).into_response()
}
