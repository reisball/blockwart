# Install the packaged server

[Getting started](getting-started.md) · [Recovery](operations.md) · [Agent setup](agent-setup.md)

Already installed? Follow [Updates and rollback](updates.md) for standalone or systemd installations.

## Choose access first

Keep **Only on this computer** unless specific devices need access. For **Private LAN**, agree on separate lists of private IPv4 clients for the browser (including JSON API) and for MCP. Either list may be empty. Confirm the exact address, port and clients before enabling the second listener. Cancelling leaves the server stopped. Non-interactive installation defaults to local only.

Use a Linux x86-64 host with glibc (Ubuntu 24.04 target), Python 3.10+, bash, coreutils, unzip, util-linux and an available loopback port. LAN setup additionally needs OpenSSL 3, a trusted TLS certificate chain with the server IPv4 address in the IP subject alternative names, and a matching unattended PEM key. Keep the key outside the installation and readable only by the operator or service. No compiler, Node.js or WSL is required on Linux.

## Verify and install

Use a new private extraction directory. Check the SHA-256 digest against an independently trusted release value. A checksum distributed with a ZIP only checks for accidental damage if both came from the same untrusted location.

```sh
umask 077
sha256sum -c Blockwart-lokal.sha256
mkdir extracted
unzip -q Blockwart-lokal.zip -d extracted
cd extracted/Blockwart
python3 install.py "$HOME/blockwart" --port 39743 --local-only --check
python3 install.py "$HOME/blockwart" --port 39743 --local-only
cd "$HOME/blockwart"
./run-local.sh
```

Run each step only after the previous step succeeds. The destination must be new with an existing parent. The installer checks the files and port before copying a runtime subset. It sets private directories (0700), scripts and binary (0700), and private data files (0600). It restores executable permissions even if the extractor discarded them. From a separate shell in the installed directory, use `python3 agentcheck.py` or `./stop-local.sh`. Standalone logs go to `runtime/server.log`. Run one writer per data directory. Use `BW_DIR` for another private data directory, consistently for start and stop.

### Addresses and first sign-in

Open `http://127.0.0.1:39743/` or `http://localhost:39743/`, using the configured port. The listener binds IPv4 loopback only. If a client only tries IPv6, use the numeric URL. Keep the same hostname throughout a browser session. The matching MCP URL ends with `/mcp`. Each listener checks the request host and any supplied origin, including scheme and port. Set `Port.txt` before startup. A standalone `./run-local.sh 39743` also saves the port. The binary, `agentcheck.py` and `mcp.py` use `BW_PORT` first, then `Port.txt`, then 39741. Avoid environment overrides unless identical in all processes.

Retrieve `runtime/setup.key` privately **on the server**. A custom `BW_DIR` puts `setup.key` there. Each restart before setup replaces it. Creating the first human administrator removes the file. The key field is visible to help spot paste errors. Keep the screen private, never put the key in URLs or messages, and choose a long unique password. Setup and the status helper display the available URLs. Check the agent's connection with its own bearer token on the actual client. Browser sessions and MCP tokens are separate.

## Private LAN

Omit `--local-only` to answer the access questions interactively. Use `--lang de` for German. After installation, run `python3 access.py` in the installed directory with the server stopped. A non-interactive example for an already reviewed plan follows. Replace every address and certificate path.

```sh
python3 access.py --lan 192.168.10.8 --https-port 8443 \
  --web 192.168.10.20 --mcp 192.168.10.21,192.168.10.22 \
  --certificate /etc/blockwart/chain.pem --key /etc/blockwart/server.key --confirm-lan
```

The browser in this example uses `https://192.168.10.8:8443/` and the agents use `https://192.168.10.8:8443/mcp`. Install the CA on approved clients and keep certificate validation enabled. Approve only direct private peers. NAT, port forwarding or a shared proxy can collapse distinct clients into a single trusted address. Avoid them. No firewall rules, routes or public listeners are created. On WSL the selected address must actually be assigned to Ubuntu and reachable from the client. If a prerequisite is missing, resolve it before proceeding or explicitly choose local only. Do not silently substitute another mode.

Stop the process before changing `Access.json` via the helper. Apply `python3 access.py --local-only` and restart to remove private access. Check both allowed and denied clients after a change or restart. The local listener remains available. A broken TLS configuration fails startup. Protect the configuration against edits by other users.

## Optional systemd service

Use this for unattended startup instead of the standalone scripts. From the extracted package install a fresh copy. The following example keeps program files under root control and gives the service account read and execute permissions. Adapt the service template if you change paths. For LAN access run the configuration helper as the administrator and ensure the service group can read the certificate and key. Keep them outside home directories.

```sh
sudo useradd --system --user-group --home-dir /var/lib/blockwart --no-create-home --shell /usr/sbin/nologin blockwart
sudo python3 install.py /opt/blockwart --local-only --port 39743
sudo chown -R root:blockwart /opt/blockwart
sudo chmod -R g+rX,o-rwx /opt/blockwart
sudo install -m 0644 blockwart.service /etc/systemd/system/blockwart.service
sudo systemctl daemon-reload
sudo systemctl enable --now blockwart.service
sudo systemctl status blockwart.service
sudo journalctl -u blockwart.service -n 40
sudo systemctl restart blockwart.service
sudo systemctl stop blockwart.service
```

The packaged [unit](../deploy/linux/blockwart.service) runs the binary in the foreground. [StateDirectory](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#StateDirectory=) creates the private writable `/var/lib/blockwart` directory. The one-time key lives at `/var/lib/blockwart/setup.key`. Keep `Port.txt` in `/opt/blockwart`. Run helpers from there with authorized read access. After regenerating configuration as root, restore `root:blockwart` ownership and 0640 for `Access.json` before restarting. Unlock the safe separately after restart. A backup restore intentionally pauses schedules.

## Reproduce the checks

After building the package run `python3 tests/native.py`. With an active user manager, `python3 tests/native.py --systemd` also exercises a temporary user unit without installing a system service. With user namespaces, iproute2 and util-linux, `unshare -Urn python3 tests/lan.py` creates a second network namespace linked only to the fixture. The test refuses to run on a normal interface set. Before deployment verify the actual service account, certificates, firewall and second physical client independently.
