# Verification and remaining work

[Documentation](README.md) · [How to reproduce](development.md) · [Private pilot](../Pilot.md)

**Suitable for a supervised local pilot.** Evaluate with synthetic examples before connecting any real provider. The checks cover selected workflows. They do not certify every historical product capability.

| Area | Evidence from the local candidate |
| --- | --- |
| Build and storage | Rust tests for VLAN ranges and safe integrity, real embedded database, restore into an empty directory and two subsequent starts |
| User interface | First administrator, access wizard, 15 primary views in English and German, device/light/dark settings, persistence, two tabs, retained edit draft, several narrow layouts |
| Inventory | Host-to-service placement, aliases, visible paths, hidden intermediate, public and internal filters, DHCP reference, IPv4 route and equal IPv6 candidates |
| Writes | Simultaneous writers returned 200 and 409, field-level version history, chronological entries protected, requirement evidence tied to revision |
| Agents | All 21 MCP tools called over HTTP, role-filtered lists, stdio and SDK checks, private reference refresh after rename, deletion and revocation |
| OpenClaw | Two distinct agents in one disposable CLI profile. Four read tools and eight editor tools. Existing deny rules preserved. No running gateway chat. |
| Integrations | Local HTTP, Gatus, release, OpenBao KV v2 and TLS Proxmox fixtures. Scheduled reads, previews, errors and redaction at selected boundaries. |

## Known limits

- An open client can retain information previously delivered. The visible inventory is revalidated on navigation, focus and at ten-second intervals in the foreground. Background tabs, client memory, active dialogs and downloaded values need separate treatment. There is no instant remote purge.
- Browser search normalizes punctuation. The server ranks results and pages them. Complete ordering and pagination equivalence across edits remains unverified.
- A manually supplied verification date can persist on changed documentation. Runbook steps are text. The server accepts free-form task status values. Review these fields before relying on them for automated decisions.
- The grant editor does not provide a complete effective-rights simulation. Source coverage reports are partial. GitHub references and release polling do not synchronize project issues and pull requests.
- The basic status response is insufficient for a full readiness check. Crash recovery at commit boundaries, full disks, large catalogs, a real gateway, long-running schedules and external service compatibility need further testing.
- Keep critical secrets out of the pilot. Independent review, hardened network deployment, external tamper-resistant logs and high availability are outside the verified scope.

For the original per-tool measurements and scenarios see the [MCP report](../MCP-Pruefung.md).
