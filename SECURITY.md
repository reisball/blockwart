# Security

This build targets an isolated local pilot. See [access and credential boundaries](docs/security.md) and [recovery](docs/operations.md).

Report suspected vulnerabilities privately to the repository owner. Include the build identifier, affected operation, role, expected result and a minimal synthetic example. Remove tokens, secrets, private URLs, screenshots containing credentials and personal information. Do not attach live catalogs or backup files.

If a credential may have been exposed, revoke it at its issuing service and review dependent accounts and jobs. An application token and an upstream service credential are separate. A local grant change cannot invalidate a value already copied elsewhere.
