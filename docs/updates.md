# Update a packaged installation

[Operations](operations.md) · [Linux and systemd](linux.md) · [Agent setup](agent-setup.md) · [Deutsch](../README.de.md#updates)

## Routine update

Use the installation owner on the host. An authorized host agent can run the same commands. MCP credentials alone do not grant OS access. Start with a healthy, configured embedded catalog. Reserve a short maintenance window, finish edits, keep an independent backup and make sure there is space for the staged ZIP, new files, the prior application and, when enabled, a full private catalog copy. Keep the safe unlock phrase separately. Preserve the same `BW_DIR` if you use one. Use the configured port, with no different `BW_PORT` override.

| Installation | Check only | Apply |
| --- | --- | --- |
| Linux from the installation directory | `./blockwart update --check` | `./blockwart update` |
| Shipped systemd unit | `sudo /opt/blockwart/blockwart update --check` | `sudo /opt/blockwart/blockwart update` |
| Windows with WSL Ubuntu in PowerShell | `.\Update.ps1 -Check` | `.\Update.ps1` |

For the short command `blockwart update`, add the trusted installation directory to your PATH or symlink its launcher. The system service uses `/var/lib/blockwart`. For a persistent systemd user unit add `--user-unit name.service` on every invocation. Use the same user and data directory as the service. Standalone startup requires the packaged Linux executable with the installation as its working directory. The updater checks the PID, executable, data directory and port before sending a stop signal. Standalone updates restart in the background. Use the regular stop script afterwards.

Under **Settings → Software updates**, an administrator can request a [GitHub release check](https://docs.github.com/en/rest/releases/releases#get-the-latest-release). The UI shows the installed version, availability and up to 4,000 characters of release notes. The CLI and UI share the Rust release check. The fixed repository is `reisball/blockwart`. Only stable tags of the form `v0.x.y` from v0.3.1 with the expected Linux x86-64 asset `Blockwart-lokal.zip` and a [SHA-256 asset digest](https://docs.github.com/en/rest/releases/assets) qualify. The updater trusts GitHub and repository publishers. This is integrity verification, with no independent publisher signature. GitHub receives the host's network request when you explicitly check or update. No application token is required. A failed check is reported separately from no compatible package. No automatic check runs in the background.

## Choose the pre-update backup

The 0.3.4 updater defaults to **Yes**. For an older installation, use the newer extracted updater with the existing target as described below. Under **Settings → Software updates → How to update**, the selection prepares the appropriate command. Run it on the installation host. The web client cannot change this host policy by itself.

| Action | Linux | Windows with WSL |
| --- | --- | --- |
| Update once with a backup | `./blockwart update --backup` | `.\Update.ps1 -Backup` |
| Update once without a backup | `./blockwart update --no-backup` | `.\Update.ps1 -NoBackup` |
| Save the default without updating | `./blockwart update --set-backup yes` or `no` | `.\Update.ps1 -SetBackup yes` or `no` |

For systemd use the same flags with the service command above. A one-time choice overrides the saved value, including for checks and offline packages. The installation owner can set the default in a separate invocation. It is stored as `yes` or `no` in the installation's `.update-backup` file, outside the managed program files. An invalid setting stops an ordinary update before shutdown. Use the setting command to correct it. Both check and apply print the effective mode.

**Without a backup**, the updater skips the catalog and configuration copies and leaves prior backups alone. It uses temporary hard links to the old managed program files in `.update-program-<id>` while replacing files atomically. The installation filesystem must support hard links. Failure to create them aborts before any program replacement. These links are removed after success or verified recovery. Only program rollback is possible. Changes made to the catalog during startup remain in place. If the previous version cannot read the changed catalog, you will need an independent backup or a compatible build. Use the default when you need automatic data recovery.

## First update from 0.3.0 or offline update

The embedded 0.3.0 installer predates the command. Verify a trusted newer package before extracting it in a separate private folder. Use a digest from an independently trusted source. Never extract over an existing installation. These examples assume a running configured 0.3.0 installation. Use the same procedure with later builds to apply an offline ZIP. The installer and the updater have separate roles. The updater refuses a Git checkout. Python-era installations are outside its scope.

On Linux, set `ZIP` and `SHA` to the trusted ZIP path and 64 hex digits. Start in the **newly extracted** Blockwart directory. Adjust the target to your existing application. For the shipped system service run as root with target `/opt/blockwart`.

```sh
python3 -I updates.py update --target "$HOME/blockwart" --package "$ZIP" --sha256 "$SHA" --check
python3 -I updates.py update --target "$HOME/blockwart" --package "$ZIP" --sha256 "$SHA"
```

On Windows, set `$zip` and `$sha` accordingly. Run from the **newly extracted** Blockwart folder against the existing Windows installation.

```powershell
.\Update.ps1 -Destination 'C:\Apps\Blockwart' -Package $zip -Sha256 $sha -Check
.\Update.ps1 -Destination 'C:\Apps\Blockwart' -Package $zip -Sha256 $sha
```

An offline check verifies the file, structure and version. An online check only requests metadata. Apply only after a successful check and review. If the machine already has the new command you can omit `--target` or `-Destination` when running the updater from the installed copy.

## What changes

1. An exclusive update lock prevents two updates. Validate the archive, SHA-256, runtime file list, executable architecture and increasing version before stopping the matching instance.
2. Stop the writer and lock the catalog. With backups enabled, copy the prior managed program files, port, access configuration and complete cold catalog to `.updates/<transaction>/`. Preserve its privacy. It includes valid token hashes, user data, safe contents and active schedules. Restrict Windows folder permissions using Windows ACLs. External certificate files and external vaults need their own backups.
3. Replace managed runtime files. Keep the port, TLS configuration, custom files and data directory. On startup the new server validates the catalog and materializes compatible defaults for schema 1 if needed. Unknown schemas fail closed. Ambiguous source mappings still need [operator review](integrations.md#upgrade-an-existing-catalog).
4. Hold API writes, sign-in, MCP and scheduled work until startup, catalog initialization, version, listener binding and the HTML, CSS and JavaScript checks pass. Remove the pending marker to release traffic. Sign in again, unlock the safe, check an existing agent with its own token and confirm source and job status. Browser sessions expire at restart. Existing valid tokens retain their grants. Check LAN clients separately.
5. On a failed start or health check the updater stops the candidate, restores the previous program, restores the matching catalog only if backed up, and checks the old instance. A failed update returns a nonzero exit even after successful rollback. Keep the protected backup and failed catalog until you finish investigating. Remove old copies according to your retention policy.

## Interrupted update

If `.update-pending` remains, stop other maintenance activity. Use the original target, service settings and data directory with `./blockwart update --recover` or `.\Update.ps1 -Recover`. If needed use a trusted extracted updater with the same target as above and replace the package arguments with `--recover` or `-Recover`. Recovery uses the recorded transaction mode even when the saved preference has changed. Omit backup switches during recovery. Use an extracted updater of version 0.3.4 or newer for program-only recovery if the installed updater is older. If no marker exists and a stop interrupted backup, check for a completed backup before restarting the original program. Never delete a marker to bypass a failed verification. If recovery fails, preserve all remaining files and consult [recovery](operations.md). A normal JSON restore intentionally removes application tokens and pauses schedules.

## Reproduce

After [building the ZIP](development.md), run `python3 tests/update.py` against a synthetic legacy layout. Pass `--previous /path/to/old.zip` to exercise a trusted prior package. The test covers both preferences, one-time overrides, a failed health check and interrupted updates with and without a backup. With an active user manager, add `--systemd` to test a temporary user unit. The [private LAN test](linux.md#reproduce-the-checks) also performs an update and checks the original MCP token and HTTPS configuration.
