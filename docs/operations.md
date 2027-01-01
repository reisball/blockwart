# Operations and recovery

[Documentation](README.md) · [First start](getting-started.md) · [Access](security.md)

For an application upgrade use [Updates and rollback](updates.md). A JSON restore revokes application tokens and pauses scheduled work.

## Operating model

Use one writer per data directory. Default to loopback. The Windows launcher starts a background WSL process and writes local output to `runtime/server.log`. On Linux you can opt into the [systemd template](linux.md#optional-systemd-service). Keep the local data, setup key, logs and backups outside version control.

`python -X utf8 agentcheck.py` checks basic availability, whether setup is pending and optionally the token's advertised tools. A successful response does not test the full data model, external providers or recovery. Check the last successful observation for each enabled source.

## Back up

Under **Settings** choose **Create backup**. Protect the file under `runtime/` and make an independent copy. Retain the matching application build and the unlock phrase separately. Backups include sensitive hashes, metadata, credential references, historical data, source configuration and encrypted local safe values. External stores need their own backups.

## Restore to an empty directory

In Ubuntu, from a separate extracted copy, replace the example backup path with the actual protected copy. Choose an unused port. Do not overwrite your working data.

```bash
umask 077
BW_DIR=restore-test ./bin/blockwart-mcp /path/to/backup.json
BW_DIR=restore-test BW_PORT=39743 ./bin/blockwart-mcp
```

Sign in on the selected port. Verify sample records, links, history, access and selected encrypted entries after unlocking the safe. Restart the restored copy and repeat the checks. Reissue application tokens, review source credentials and enable schedules deliberately. Existing sessions and active schedules are not carried over.

Stop the separate foreground process when finished. If validation fails, keep both data directories intact and investigate before accepting new writes. Returning to an earlier backup can discard later changes.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Port unavailable | Use a new folder and unused port. Leave the existing process alone. |
| Setup key rejected | Open the file in this copy's runtime directory after the latest start. |
| Missing agent tools | Check the account, grants, token mode, safe authorization and client tool filters. |
| Stale browser | Reopen the view or reload. Check the server response with the affected identity. |
| Proxmox stopped updating | Check the last observation, safe lock, source identity, API rights and CA chain. |
| Write conflict | Compare revisions and preserve the draft before retrying. |
