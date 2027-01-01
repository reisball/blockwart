"""Probe and release approval boundaries. Synthetic catalog only."""

import json, uuid, threading, time, http.server, socket
from flow import call, password

assert __debug__
admin = call("login", dict(name="Admin", password=password))["session"]


def api(op, data, code=200):
    return call(op, data, admin, code)


def key():
    return uuid.uuid4().hex


def save(data, rev=0, code=200, **extra):
    return api("save_object", dict(key=key(), data=data, rev=rev, **extra), code)


def agent(role, **kwargs):
    return api(
        "account",
        dict(
            kind="agent",
            role=role,
            name=key(),
            token=dict(label="scoped", mode="read", days=1),
            **kwargs,
        ),
    )["token"]["value"]


def tool(token, op, **args):
    out = call(
        "mcp",
        dict(
            id=1,
            method="tools/call",
            params={"name": "blockwart." + op, "arguments": args},
        ),
        token,
    )["result"]
    assert not out.get("isError"), out
    return json.loads(out["content"][0]["text"])


class Handler(http.server.BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path[1:]
        self.hits.append(path)
        if path == "timeout":
            time.sleep(6)
            return
        self.send_response(int(path) if path.isdigit() else 200)
        self.end_headers()
        self.wfile.write(
            json.dumps(
                {
                    "empty": [],
                    "beta": [{"tag_name": "v3", "prerelease": True}],
                    "stable": {"tag_name": "v2"},
                }.get(path, {})
            ).encode()
        )


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
try:
    base = f"http://127.0.0.1:{srv.server_port}/"
    name = "probe-" + key()
    repo = "https://github.com/example/test"
    i = save(
        dict(
            name=name,
            kind="service",
            fields=dict(repository=repo, version="1", monitor=base + "health"),
        )
    )["id"]

    def read():
        return api("inspect", dict(id=i))

    assert read()["checks"]["release_url"]["source"] == "inferred"
    args = dict(id=i, field="monitor")
    full = api(
        "account",
        dict(
            kind="agent",
            role="admin",
            name=key(),
            token=dict(mode="full", label="test", confirmed=True, days=1),
        ),
    )["token"]["value"]
    assert tool(full, "probe", **args)["code"] == "approval_required"
    once = dict(args, rev=1, confirmed=True, url=base + "health")
    api("probe", dict(once, rev=0), 409)
    api("probe", dict(once, url=base + "other"), 409)
    call("probe", once, agent("reader"), 403)
    assert not Handler.hits
    assert api("probe", once)["http"] == 200
    assert api("probe", args)["state"] == "not_probed"
    assert Handler.hits == ["health"] and read()["checks"]["monitor"]["seconds"] == 0
    assert read()["observations"]["monitor"]["state"] == "ok"
    assert (
        tool(full, "find", exact_name=name, compact=True)["rows"][0]["checks"][
            "monitor_attempt"
        ]["code"]
        == "approval_required"
    )
    assert "approval_required" in str(api("history", dict(id=i))[0])

    def change(field, url):
        return api(
            "save_object", dict(key=key(), id=i, rev=read()["rev"], fields={field: url})
        )["rev"]

    def probe(field, url):
        rev = change(field, url)
        return api("probe", dict(id=i, field=field, rev=rev, confirmed=True, url=url))

    for path, reason in [
        ("empty", "no_stable_release"),
        ("beta", "no_stable_release"),
        ("stable", None),
        ("404", "release_unavailable"),
        ("403", "access_denied"),
        ("429", "rate_limited"),
        ("503", "http_error"),
    ]:
        result = probe("release_url", base + path)
        assert (
            result.get("code") == reason
            and read()["checks"]["release_url"]["source"] == "explicit"
        )
        if reason:
            assert (
                result["state"] == "unavailable"
                and read()["operations"]["comparison"] == "unknown"
            )
        else:
            assert (
                result["version"] == "v2"
                and read()["checks"]["release_url"]["verified"]
            )
        assert (
            read()["data"]["fields"]["repository"] == repo
            and read()["data"]["fields"]["version"] == "1"
        )
        assert read()["observations"]["monitor"]["http"] == 200
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1]) + "/"
        for field in ["release_url", "monitor"]:
            assert probe(field, url)["code"] == "network"
    assert probe("monitor", base + "timeout")["code"] == "timeout"
    assert probe("monitor", base + "503")["http"] == 503
    change("monitor", "ftp://invalid.example/")
    assert api("probe", args)["code"] == "invalid_url"
    assert "other" not in Handler.hits
    print(
        "OK local-only approval, monitoring, unavailable releases, timeout and distinct errors"
    )
finally:
    srv.shutdown()
    srv.server_close()
