"""Shared local Proxmox API fixture for Rust and browser tests."""

import http.server, ssl, subprocess, uuid, threading, json
from pathlib import Path


def key():
    return uuid.uuid4().hex


def cert(path, *args):
    subprocess.run(
        ["openssl", *args],
        cwd=path,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


salt = key()[:6]
secret = "fixture@pve!blockwart=" + key()
auth = "PVEAPIToken=" + secret
rows = [
    {
        "type": "node",
        "node": "cluster-a",
        "status": "online",
        "maxcpu": 16,
        "maxmem": 62 * 2**30,
        "maxdisk": 60 * 2**30,
    },
    {
        "type": "lxc",
        "node": "cluster-a",
        "vmid": 101,
        "name": "Fixture-LXC-" + salt,
        "status": "running",
        "maxcpu": 2,
        "maxmem": 1024**3,
        "maxdisk": 8 * 1024**3,
    },
    {
        "type": "qemu",
        "node": "cluster-a",
        "vmid": 105,
        "name": "Fixture-VM-" + salt,
        "status": "stopped",
        "maxcpu": 2,
        "maxmem": 4 * 2**30,
    },
    {"type": "storage", "node": "cluster-a"},
    {"type": "qemu", "node": "cluster-a", "vmid": 444, "template": 1},
]
hits = []
canary = "forbidden-" + key()
cfg_base = "/api2/json/nodes/cluster-a/"
lxc_path = cfg_base + "lxc/101/config?current=1"
vm_path = cfg_base + "qemu/105/config?current=1"
guest_config = {
    lxc_path: dict(
        net0="name=eth0,bridge=vmbr0,hwaddr=02:00:00:00:00:11,ip=192.0.2.31/24,gw=192.0.2.1,tag=17,ip6=auto,firewall=1,type=veth",
        net1="name=eth1,ip=dhcp,bridge=vmbr1",
        unprivileged=1,
        onboot=1,
        ostype="debian",
        features="nesting=1,keyctl=1",
        dev0="path=/dev/dri/renderD128,uid=1000",
        password=canary,
        description=canary,
    ),
    vm_path: dict(
        net0="virtio=02:00:00:00:00:12,bridge=vmbr1,trunks=12;16",
        ipconfig0="ip=dhcp,ip6=2001:db8::4/64,gw6=2001:db8::1",
        hostpci0="0000:01:00.0,pcie=1,x-vga=1",
        hostpci1="mapping=lab-device",
        agent="enabled=1",
        sshkeys=canary,
        cipassword=canary,
        args=canary,
    ),
}


class Fixture(http.server.BaseHTTPRequestHandler):
    error = False
    paused = threading.Event()
    resume = threading.Event()
    block_path = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        hits.append((self.path, self.headers.get("Authorization") == auth))
        if self.path == Fixture.block_path:
            Fixture.paused.set()
            Fixture.resume.wait(3)
        if (
            not hits[-1][1]
            or Fixture.error
            or (
                self.path.startswith("/api2/json/nodes/")
                and self.path not in guest_config
            )
        ):
            self.send_response(403)
            self.end_headers()
            return
        payload = {
            "/api2/json/version": {"version": "9.1.1"},
            "/api2/json/cluster/resources": rows,
            **guest_config,
        }[self.path]
        data = json.dumps({"data": payload}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start(path):
    cert(
        path,
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-x509",
        "-keyout",
        "ca.key",
        "-out",
        "ca.pem",
        "-days",
        "1",
        "-subj",
        "/CN=Local Fixture Authority",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
    )
    cert(
        path,
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        "server.key",
        "-out",
        "server.csr",
        "-subj",
        "/CN=localhost",
    )
    (Path(path) / "ext").write_text(
        "subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n"
    )
    cert(
        path,
        "x509",
        "-req",
        "-in",
        "server.csr",
        "-CA",
        "ca.pem",
        "-CAkey",
        "ca.key",
        "-CAcreateserial",
        "-out",
        "server.pem",
        "-days",
        "1",
        "-extfile",
        "ext",
    )
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(Path(path) / "server.pem", Path(path) / "server.key")
    fixture = http.server.HTTPServer(("127.0.0.1", 0), Fixture)
    fixture.socket = ssl_ctx.wrap_socket(fixture.socket, server_side=True)
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    return fixture
