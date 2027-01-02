# Verification and remaining work

[Documentation](README.md) · [How to reproduce](development.md) · [Private pilot](pilot-de.md)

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

### 0.3.5 login, access and inventory

[Chrome tests](../tests/remember.mjs) restart a disposable browser profile with and without **Keep me signed in**, check German and English labels, validate both login components and sign out across tabs. [Restore tests](../tests/restore.py) check server restarts, account deactivation and password changes on an isolated copy.

[Account tests](../tests/access.mjs) compare a new editor's displayed rights with a real token before and after a downgrade. [Inventory](../tests/inventory-ui.mjs) and [compute](../tests/compute-ui.mjs) cover the visible search field, navigation order, removable filters and browser history.

[Issue #842](https://github.com/reisball/blockwart/issues/842) is covered by a [controlled source clock](../src/sources/schedule_test.rs) and [counting HTTPS fixture](../tests/schedule.py). The test restarts a disposable server, compares REST and MCP at the deadline, checks a locked safe causes zero requests and records one catch-up, a failed retry, an intentional lock and deactivation. [Source UI tests](../tests/source-ui.mjs) verify localized rendering with simulated deadline transitions alongside a real synthetic provider.

### 0.3.4 update preferences

[Updater lifecycle](../tests/update.py) checks persistent defaults, overrides, old recovery plans, interrupted switches, failed probes, retention of prior backups and catalog identity during program-only recovery. [Settings tests](../tests/preferences.mjs) check generated Linux, systemd and Windows commands.

### 0.3.3 system inventory

- [Contact and access tests](../tests/grants.py) exercise inherited responsibility, equal-distance conflicts, scoped queries, account changes and the independent access model.
- [Proxmox fixture](../tests/proxmox.py) covers scoped MCP edits, rejected ordinary edits, preview, stale revisions, token attribution, selective scheduled sync, missing configuration and resumption.
- [Browser test](../tests/source-ui.mjs) checks the bottom administration menu at two heights, OS and version independence, numeric CPU editing, service links and override controls.
- [Package transition](../tests/update_source.py) accepts a checksum-pinned 0.3.1, 0.3.2 or 0.3.3 archive. It starts the previous application, populates a synthetic guest over local TLS, runs its updater and rechecks IDs, field types, history, a safe binding and repeated sync. Run separately with a trusted prior archive.

## Regression map

| GitHub issues | Reproducible checks |
| --- | --- |
| #783, #784, #785, #786 | Build the ZIP and run `python3 tests/native.py` and `python3 tests/package_smoke.py`. See [Linux checks](linux.md#reproduce-the-checks) for the temporary user service. |
| #787 | Run `unshare -Urn python3 tests/lan.py` with the ZIP. Two private namespaces exercise denied and permitted web and MCP clients, restart and removal. |
| #788, #790 | `node tests/setup-passwords.mjs` covers the visible one-time key, password masking, and the independent account and safe boundaries. |
| #792, #795, #796 | `python3 tests/verify.py` runs the disposable TLS adapter and old-catalog upgrade in tests/proxmox.py and tests/upgrade.py. |
| #793, #794, #797 | The same suite runs tests/compute.py and the export round trip. The browser suite includes tests/compute-ui.mjs for the [mixed inventory](../examples/compute.json). |
| #798, #799, #800, #801 | `python3 tests/browser_suite.py` ends with tests/inventory-ui.mjs covering stored fields, keyboard and touch, sidebar state, card counts, per-account preferences and combined type filters. |
| [#804](https://github.com/reisball/blockwart/issues/804) | [Interface fixture](../examples/interfaces.json), [API and MCP tests](../tests/interfaces.py) in `tests/verify.py`, [desktop and mobile journeys](../tests/interfaces-ui.mjs) in `tests/browser_suite.py`. Check two sites, independent and shared uplinks, rename and move, tagged trunks, untagged traffic and ingress PVID, independent switch metadata, ambiguous paths, explicit routing, access boundaries, legacy labels, editing, import preview, graph and Back. |
| [#806](https://github.com/reisball/blockwart/issues/806) | The same suites run [MCP and authorization cases](../tests/projects.py), [browser journeys](../tests/projects-ui.mjs) and [export and import](../tests/roundtrip.py). Exercise the [project example](projects.md), finding edits, report access and independent service placement. |
| [#808](https://github.com/reisball/blockwart/issues/808) | [Update test](../tests/update.py) checks installation, token continuity, restricted access, cold copy, interrupted switch, recovery and failed health checks. See [reproduction](updates.md#reproduce) for a previous ZIP, systemd and private LAN variants. The preferences test uses synthetic release responses. |
| [#816](https://github.com/reisball/blockwart/issues/816), [#823](https://github.com/reisball/blockwart/issues/823) | [API and MCP](../tests/skills.py) and [browser](../tests/skills-ui.mjs) cover mixed endpoints, assigned skills, nested references and attachments. |
| #817, #819, #820, #824, #825 | [Query tests](../tests/queries.py) compare visible BFS with a reference graph, connected and explicit routes, before/after previews and exact matches. [Provider tests](../tests/proxmox.py) compare response sizes and field visibility. |
| #830–834 | [Project handoffs](../tests/handoff.py) cover pagination, projection sizes, visible checkpoints, direct links, assignments, deactivated accounts and scoped readers. [Project browser test](../tests/projects-ui.mjs) verifies editing responsibilities. |
| [#826](https://github.com/reisball/blockwart/issues/826) | [Reconciliation](../tests/adoption.py) and [browser](../tests/source-ui.mjs) cover initial binding, duplicate archival, two scheduled refreshes, ACLs, notes, audit, placement, wallets and overlapping source IDs. |
| #818, #821 | [Counting HTTP fixture](../tests/probes.py) and [scheduled checks](../tests/integrations.py) cover approval, blocked requests, release availability and schedule invalidation. |
| [#827](https://github.com/reisball/blockwart/issues/827) | [Source UI](../tests/source-ui.mjs), [compute UI](../tests/compute-ui.mjs) and [TLS](../tests/proxmox.py) cover runtime status, field history and placement. |
| [#814](https://github.com/reisball/blockwart/issues/814) | [Inventory](../tests/inventory-ui.mjs), [live refresh](../tests/live-ui.mjs) and [preferences](../tests/preferences.mjs) exercise sidebar motion, keyboard navigation, collapsed administration, header search, authorization and search history. |
| [#815](https://github.com/reisball/blockwart/issues/815) | [Proxmox](../tests/proxmox.py) and [browser](../tests/source-ui.mjs) and [real package upgrade](../tests/update_source.py) exercise real fields, typed interfaces, save guards, planned replacements, resume, deactivation, disconnect and retained values. |
| [#811](https://github.com/reisball/blockwart/issues/811) | [Proxmox HTTPS tests](../tests/proxmox.py), [older catalog](../tests/upgrade.py) and [browser checks](../tests/source-ui.mjs) cover configurable observations, reported and configured addresses, PCI and device slots, guest permissions, concurrent edits, scheduling, failed reads, removal, history and UI/MCP parity. |
| [#809](https://github.com/reisball/blockwart/issues/809) | [Inventory browser checks](../tests/inventory-ui.mjs) verify control placement inside navigation, focus transfer to the header and back, compact labels, retained draft, filters and mobile menu. |

### Delivery history

| Pull request | Issues and scope |
| --- | --- |
| [#789](https://github.com/reisball/blockwart/pull/789) | #788 visible setup key |
| [#791](https://github.com/reisball/blockwart/pull/791) | #790 account password boundaries |
| [#802](https://github.com/reisball/blockwart/pull/802) | #783–787 installation, #792 shared sources, #793–797 compute model and placement |
| [#803](https://github.com/reisball/blockwart/pull/803) | #798–801 field consistency, navigation, inventory cards and filters |
| [#805](https://github.com/reisball/blockwart/pull/805) | #804 sites, interfaces, VLANs and uplinks |
| [#807](https://github.com/reisball/blockwart/pull/807) | #806 project briefs, work, findings, links and reports |
| [#810](https://github.com/reisball/blockwart/pull/810) | #808 package update, cold backup, rollback and release check |
| [#812](https://github.com/reisball/blockwart/pull/812) | #809 layout controls inside the sidebar |
| [#835](https://github.com/reisball/blockwart/pull/835) | #826 source identity review, #827 runtime filter and regression checks |
| [#829](https://github.com/reisball/blockwart/pull/829) | #817–821, #824, #825 bounded queries, previews, routes and independent health and release checks |
| [#828](https://github.com/reisball/blockwart/pull/828) | #814 navigation and search, #816 editing and endpoints, #823 runbooks, #827 runtime status and field history |
| [#822](https://github.com/reisball/blockwart/pull/822) | #815 shared inventory, offline upgrade, field ownership, release and review |
| [#813](https://github.com/reisball/blockwart/pull/813) | #811 configurable Proxmox observations, interface details, independent IP reporting and permission checks |

These checks use disposable data. They do not validate a physical LAN, production system service, live source, user data or external identity provider.

## Known limits

- An open client can retain information previously delivered. The visible inventory is revalidated on navigation, focus and at ten-second intervals in the foreground. Background tabs, client memory, active dialogs and downloaded values need separate treatment. There is no instant remote purge.
- Browser search normalizes punctuation. The server ranks results and pages them. Complete ordering and pagination equivalence across edits remains unverified.
- A manually supplied verification date can persist on changed documentation. Runbook steps are text. Existing task records can retain legacy status values until deliberately changed. Review these fields before relying on them for automated decisions.
- The grant editor does not provide a complete effective-rights simulation. Source coverage reports are partial. GitHub references and release polling do not synchronize project issues and pull requests.
- The basic status response is insufficient for a full readiness check. Crash recovery at commit boundaries, full disks, large catalogs, a real gateway, long-running schedules and external service compatibility need further testing.
- Keep critical secrets out of the pilot. Independent review, hardened network deployment, external tamper-resistant logs and high availability are outside the verified scope.

For the original per-tool measurements and scenarios see the [MCP report](mcp-checks-de.md).
