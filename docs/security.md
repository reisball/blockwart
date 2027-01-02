# Access and credentials

[Documentation](README.md) · [Operations](operations.md) · [Security reporting](../SECURITY.md)

Create a separate identity for each person and agent. Choose selected grants, reader, editor or administrator. An object grant can include descendants. Check parent assignments before moving an object or importing a subtree. A technical link never grants access.

## Choose the account role and token

In **Users & agents → Add access**, choose the account's catalog role first. The token can narrow these rights. Select **Edit within account permissions** for an agent that should use the account's object editing rights. **Read only** keeps catalog objects read-only even for an editor.

| Goal | Catalog role | Extra object permissions |
| --- | --- | --- |
| Limit visibility to shared objects and objects created by this account | Selected objects (`scoped`) | Choose each object and level. Include descendants if needed. |
| Read everything and edit one VM | Reader | Grant Edit on the VM. |
| Create and edit across the catalog | Editor | None needed. Manage also shows who has credential references. |
| Administer Blockwart | Administrator | Use an explicitly confirmed full token for an agent. |

**Safe and custom fields** controls the personal wallet and whether a separate field token is available. Issue a **Read and add optional fields** token to define new optional fields for everyone. It can read visible objects. It cannot change values or use the safe. Turning off that option revokes existing field tokens. A full administrator can already manage field definitions.

The local safe switch on a token permits retrieval of assigned passwords and API keys in plain text while the safe is unlocked. Even a read token can retrieve them if explicitly enabled. To save values, also grant write access to the relevant wallet or shared area and use a write-capable token. Permanent agent tokens show **Until revoked**. Editing permissions preserves the expiry and key.

## Who can edit a child?

For a scoped agent with a write token, consider a host, a VM under that host and a service under the VM.

| Grant | Edit host | Edit VM | Edit service |
| --- | --- | --- | --- |
| Edit host only | Yes | No | No |
| Edit host with **Include descendants** | Yes | Yes | Yes |
| Edit VM with **Include descendants** | No | Yes | Yes |
| Edit service only | No | No | Yes |

These examples assume no other grants or ownership. Inheritance follows the catalog parent, including future children. A **Runs on** link alone gives no access. An editor can create a permitted child under an editable parent even without inheriting access to its existing children. Changing the parent of an existing entry requires administration.

The strongest grant, ownership or catalog role wins. A narrower read grant cannot cancel an inherited edit grant. Removing a grant leaves ownership of objects the agent created intact. For exceptions, grant edit rights only on the intended branches. The editor role grants catalog-wide editing. A read token caps object access at read. Source-managed fields remain locked to manual writes.

## Browser sessions

First setup and ordinary sign-in use a tab session for up to eight hours. **Keep me signed in** is off by default. Select it only on a trusted device. Anyone with access to that browser profile can reopen the catalog with your permissions. Use the same address, port and browser profile. A remembered login lasts up to 30 days from sign-in, even across browser restarts. Activity does not extend the deadline.

**Logout** revokes the current session across tabs. Changing or resetting a password or disabling the account revokes its sessions. Restarting the server, including during updates, clears all browser sessions. Session digests live in server memory and stay out of backups. The safe still requires its own unlock phrase after a restart.

A remembered login pairs a random selector in origin-specific browser storage with a separate HttpOnly, SameSite=Strict cookie scoped to `/api/`. Private HTTPS adds Secure. HTTP is limited to loopback. Keep the local machine trusted because cookies can be shared across ports. The API requires the matching selector in an explicit authorization header and validates the browser origin. Regular bearer clients and MCP continue using their existing credentials.

## Tokens and secrets

**Tokens.** A token can narrow account privileges. Adjust rights in place without issuing a new key. Permanent agent tokens require a deliberate choice. Revoke a suspected exposure promptly. Password changes invalidate the affected sessions and tokens. Keep a working human administrator. Full agent administration is powerful enough to change other users' access.

**Credential references.** Store a label, owner and pointer to a protected store. Object permissions can expose that a reference exists without revealing another user's locator. Absence of a visible entry is inconclusive. Keep private keys and secret values out of the catalog, comments, examples and URLs.

**Local safe.** Use a strong unlock phrase and store it separately from backups. A personal area can contain several entries for one account on a single object. The administrator who created a delegated personal entry can still manage it. Shared areas give selected members read or write rights to all entries there. Reading also requires visibility of the target and a safe-enabled token for an agent. Administrators can manage area membership.

**Separate trust decisions.** Granting a full catalog role, allowing safe operations and approving an external data source are distinct steps. Authorized reads return plaintext to the client. A model, transcript or plugin can retain that value. Use test secrets for a pilot and review each client separately. Revoking a grant cannot recall previously delivered data.

The local safe encrypts protected values with XChaCha20-Poly1305 using a key derived with Argon2id. Labels, associations and ordinary catalog fields remain readable in storage. The safe starts locked. Optional OpenBao uses a separate external store and separate recovery plan. The implementation has no independent security audit.
