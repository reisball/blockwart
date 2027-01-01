# Getting started

[Documentation](README.md) · [Source build](development.md) · [Agent-led installation](../Agent-Start.md)

## Plan access before installation

**Will you use Blockwart only on this computer, or should other devices on your private LAN be able to reach it too?**

- **Only on this computer:** Follow the local steps below. Use the exact address printed at startup, normally [http://127.0.0.1:39741/](http://127.0.0.1:39741/). The hostname `localhost` also works on the same port over IPv4.
- **Other devices on the LAN:** Decide where the server will run and which devices need the browser UI, MCP or both. A different computer or container has its own `127.0.0.1`. Follow the [private HTTPS setup](linux.md#private-lan) and verify access on each approved client.

For one browser on a different computer, an authorized SSH tunnel can forward the same loopback port without opening the service to the LAN. Replace the example login and host. If you chose a different port, use it on both sides and in the browser.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:39741:127.0.0.1:39741 user@server.example
```

Keep the tunnel open and use the numeric URL above on the client. The setup key stays on the server. For an agent on another host, plan [MCP access](../Agent-Start.md#4-connect-openclaw-via-mcp) separately.

## Native Linux package

[Install the verified runtime](linux.md), select local or private access and choose between standalone startup and the supplied service. Use the same first administrator and agent steps as on Windows.

## Local package

1. Choose a private folder on a Windows machine with WSL Ubuntu x86-64. Verify the SHA-256 digest of the local ZIP against the supplied checksum. Extract to a new folder. Use a fresh directory for each test.
2. Open **Start.cmd** from the extracted Blockwart folder. Keep the editor window with the one-time setup key private. If needed, read `runtime/setup.key` locally. A restart before setup replaces the key.
3. At [the default local address](http://127.0.0.1:39741/) enter the key, a username and a password of at least 8 characters. Prefer a longer, unique password. The first user is a human administrator. Setup removes the key.
4. Optionally add an agent. For a first lookup choose read access or grant selected objects later. Copy the token once into the client's protected store. Use **Test token** to check MCP availability. For the actual client test use [Agent access](agents.md).
5. In **Import**, preview the synthetic example. Inspect additions and changes before confirming. Open a service and follow a link to its host. Open **Topology** to explore the visible graph.

The setup wizard is also available under **Settings → Open setup**. The prebuilt application needs no Node or Rust installation. Optional Python helpers require Python 3.10 or later.

## A separate copy

From the complete extracted package in PowerShell, check the destination and an unused port. The parent must exist and the destination must be new.

```powershell
.\Install.ps1 -Destination 'C:\Apps\Blockwart' -Port 39741 -Check
```

Replace `-Check` with `-Start` to create the runtime copy and start it in the background. Open the printed address. Read the key in the new folder. Preserve the full package for source and development work.

## Language and appearance

Use the language and sun or moon buttons on the sign-in page, in setup, on the agent guide or in the main toolbar. **Settings → Language and appearance** offers English, Deutsch and device, light or dark appearance. These are local browser preferences per origin. They survive sign-out and synchronize across tabs. Site data removal resets them. Object names, notes, technical IDs and provider responses stay as entered.

## Stopping

Use **Stop.cmd** in the copy you started. Keep its runtime directory private. Before moving a working catalog review [backup and recovery](operations.md).
