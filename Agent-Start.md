# Set up Blockwart with an agent

## 1. Plan access before installation

Ask first: “Will you use Blockwart only on this computer, or should other devices on your private LAN be able to reach it too?”

Local only: Use the exact address printed at startup (default: http://127.0.0.1:39741/). The IPv4 listener also accepts localhost on that port. In a separate container, 127.0.0.1 points to that container.

For private LAN access confirm the server's private IPv4 address, trusted certificate with IP SAN and approved client IPs separately for web and MCP. Follow [Linux and HTTPS setup](docs/linux.md). If a prerequisite is missing ask whether to wait or stay local. Keep the setup key on the server and firewall policy unchanged.

Confirm whether to open an existing catalog or create a separate one. Ask whether the user runs OpenClaw and where the gateway runs. Leave existing catalogs, databases and running instances untouched.

For a new installation, confirm the Linux x86-64 or Windows/WSL Ubuntu host, destination and extracted package. The guide URL contains no credentials. An agent on another machine needs access to its own copy of the package.

For an existing local installation, POST an empty JSON object to /api/status on the configured loopback port or run this command from the installation directory.

    python -X utf8 agentcheck.py

This checks startup and setup status. With BLOCKWART_TOKEN set it lists available capabilities without fetching inventory.

For a requested software update, follow the [update guide](docs/updates.md). Use the operator's authorized host access. Verify the same MCP identity afterwards.

## 2. Install only if needed

On Linux verify the package, then use `python3 install.py ~/blockwart --check` and repeat without `--check` for the agreed destination. Choose the agreed access mode explicitly in unattended use. Start `./run-local.sh` from the new folder or configure the documented systemd unit. Run `python3 agentcheck.py` for addresses and status.

On Windows agree on an unused destination and port. The default port is 39741. From the extracted folder check prerequisites in PowerShell, replacing the example destination with the approved path.

    .\Install.ps1 -Destination 'C:\Apps\Blockwart' -Port 39741 -Check

If the user requested installation and the check passes, replace -Check with -Start. This copies and verifies runtime files and starts a background process. The parent must exist and the destination must be new. Do not fetch installers or scripts. Discuss missing WSL prerequisites separately.

## 3. Create accounts

Open the returned local URL. The user sets the first administrator password in the wizard. On Linux the operator reads setup.key privately in BW_DIR (default runtime or /var/lib/blockwart for the service). Restarting replaces an unused key. Successful setup removes it. On Windows Start.cmd opens the one-time setup key from runtime/setup.key in a local editor. Keep keys, passwords and tokens out of chat. The wizard can be reopened in Settings after sign-in.

For OpenClaw, ask whether to configure access on the gateway and prepare individual accounts for other agents. If approved, inventory the selected gateway profile first. The helper requires Python 3.10+ and the local OpenClaw CLI. Use python3 on Linux where needed.

    python -X utf8 openclaw_setup.py

Show the discovered agents and their status. Use only this reduced JSON output for the wizard. The browser has no direct gateway access. Compare with existing accounts. A registered server name alone cannot establish connectivity. Preserve differently named and disabled entries. Never issue a token just to check access.

Agree on each agent's tasks and choose read, selected grants, editing or explicitly approved administration. Step two creates a dedicated agent account. An authorized installer can also use account management if it can store the token directly in a protected store. Keep secret responses out of model context. Decide independently on permanent tokens, safe access and full access. Roles, grants and token scope can change later without replacing the key.

## 4. Connect OpenClaw via MCP

Check the OpenClaw ID and network location in step three. For existing accounts, open MCP setup for the token in Users & agents. Use the local /mcp URL in the same network namespace. A different host or container requires a trusted private HTTPS endpoint restricted to /mcp or a previously authorized tunnel. Keep the UI and /api local. No network changes without approval.

The copied setup task includes the preview command, public token ID and environment variable name. The user stores the value securely for both gateway and setup process. Keep values out of commands, chat and configuration files. Confirm target, profile and changes. Use --test to check the token and public ID. The helper only previews commands as argument lists. Execute them directly in the approved profile only when authorized. Never build shell text from them. Apply and verify denies for other agents before adding a server. Stop and recheck on failure or changes to the agent list. Leave the gateway running.

Try a search in a new session of the selected agent. Verify isolation from other agents. An empty catalog may return zero results. Report token validation, registration and actual access separately. Offer to add other agents, each with a separate account, permissions and token. Review denies before using newly added agents.

Other clients can use Streamable HTTP or the local stdio adapter. Start python with arguments -X, utf8 and the absolute path to mcp.py beside Start.cmd. Supply BLOCKWART_TOKEN securely.

## 5. Skill and optional quick reference

Offer skills/blockwart/SKILL.md, also available at /SKILL.md. With approval, compare any existing skill and put the file in the corresponding private agent workspace. Start a new session to load it.

Ask which of up to eight important machines to keep in a private quick reference and whether to refresh it daily without a language model. Offer this after import if empty. With permission, run blockwart_memory.py with the same --agent, --url and --token-id. Add --pin ID for each selection, review the preview and confirm with --apply. Use only approved private storage for other clients.

Check existing schedules before creating a daily job. Use an OpenClaw command job with --command-argv and --no-deliver in the intended profile or a local timer. Use absolute paths and --apply without --pin for refresh. Supply the token from the protected process environment. Check the first run and next due time. Report a missing job credential. Refresh after renames or deletions. Only manage the marked section in MEMORY.md.

## 6. Choose data sources

Offer read-only Proxmox import with preview or JSON, CSV, Markdown, manual entry and synthetic examples. HTTP, Gatus, releases and OpenBao are optional separate integrations.

For Proxmox confirm the host or site and HTTPS address. Have the user save a dedicated read token in their own local safe at that target. The owner links it under Data sources. Guide the user if the agent lacks access. Never request credentials in chat or bypass certificate verification. Review the preview together before import. Enable recurring sync only if requested. Unlock the safe after restarts.

## 7. Handoff

Report the installation path, local URL, tested permissions, enabled sources and open decisions. Show backups in Settings and Stop.cmd. Further agents or sources can be added later. Nothing is published or installed remotely.
