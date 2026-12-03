# Shared-server deployment and multi-user architecture

Status: **architecture decision and implementation plan; shared mode is not enabled yet.**

## 1. Product decision

DocOps QA keeps two deployment modes:

- **Local mode (current default):** one workstation runs Django and its own local PostgreSQL database. Its users and documents are local to that installation.
- **Shared-server mode (target):** one central server runs the Django application and PostgreSQL. Every workstation opens the same HTTPS application address in a browser. All authorized users work with the same workspace data.

A workstation must never receive PostgreSQL credentials or connect directly to port 5432. A desktop shortcut may open the server URL, but the browser communicates only with Django over HTTPS. The backend is the only PostgreSQL client.

This is not a peer-to-peer database, a writable network share, or a database exposed to the office LAN. The server owns the source PDFs, extraction workers, review state, audit trail and exports. A disconnected workstation cannot write to the shared database.

## 2. Network topology

```text
Workstation A ─┐
Workstation B ─┼── HTTPS (443) / VPN ──> Reverse proxy (Caddy / Nginx)
Workstation C ─┘                              │
                                              ▼
                                      Django WSGI/ASGI
                                      + OCR workers
                                              │
                              private network / loopback only
                                              ▼
                                         PostgreSQL
```

Security boundaries:

1. Workstations can reach the HTTPS endpoint only. They do not know the database host, database username or password.
2. The reverse proxy terminates TLS and forwards requests to Django on loopback or a private container network. The Django port is not exposed to the client LAN.
3. PostgreSQL listens on loopback or a private server/container network. Its firewall allows only the application and a separately controlled migration process.
4. Remote access uses a managed VPN (for example, WireGuard) or a properly secured public HTTPS endpoint. Do not expose PostgreSQL to the internet.
5. OCR and PDF processing run on the server under the application account, inside the existing resource and file-size limits. The worker never receives administrator database credentials.

For a company LAN, an internal DNS name and a certificate trusted by the managed workstations are suitable. For access outside the LAN, prefer VPN plus HTTPS. A publicly reachable service needs a real DNS name, trusted certificate, firewall rules and the full production checklist.

## 3. Workspace and data ownership

A database shared by several people is not enough. The data model must also distinguish the company/workspace from the person who uploaded a document.

Target entities:

- `Workspace`: one company or isolated operating group.
- `WorkspaceMembership`: a user, workspace, assigned role and active state.
- `WorkspaceInvitation`: a workspace, normalized email, role, creator, expiry, acceptance time and a digest of a random one-time token.
- `Document`: retains the uploader as its creator and gains a mandatory workspace reference.
- `DocumentTemplate`: belongs to a workspace so members can reuse the same approved templates.
- `AuditEvent`: records both the actor and workspace context for every state-changing action.

Every list, detail, preview, download, export, API lookup, update and background job must scope its query to an active workspace membership. Hiding a link in the UI is not authorization. Workspace checks must live in the view/service layer, and the service functions must repeat the relevant permission check before changing a document.

Existing local data must be preserved. The migration strategy creates an isolated workspace for each existing account and assigns that account's current documents and templates to it. Sharing data between old accounts requires an explicit, audited workspace move; it must never happen implicitly during migration.

## 4. Roles and limits

Recommended initial workspace roles:

| Role | Read documents | Upload | Correct | Review assigned | Approve assigned | Manage members |
| --- | --- | --- | --- | --- | --- | --- |
| Workspace administrator | All in workspace | Yes | Yes | Yes, subject to independent-review rules | Yes, subject to independent-review rules | Yes |
| Operator | All in workspace | Yes | Own documents | No, unless also assigned | No | No |
| Reviewer | Assigned documents | No | No | Yes | Yes or return | No |
| Auditor | All in workspace | No | No | Read-only | No | No |

The role matrix must be encoded centrally in permission helpers and verified in tests. Never derive a role from a username, email suffix, request parameter, hidden form field or client-supplied JSON.

A workspace administrator is **not** a Django site administrator. The web UI must never set `is_superuser`, `is_staff`, Django permissions, database ownership or database roles. A platform superuser is a break-glass account created and managed only from the server shell, with a separate password and MFA. It is not used for daily purchasing work.

For the first shared-server release, keep membership management limited to one workspace per user unless multi-workspace switching has a complete authorization and test matrix. The schema may be designed for multiple memberships, but a workspace context must never be inferred from an untrusted ID in the URL.

## 5. User onboarding and administrator panel

Shared mode must be invitation-only. Public self-registration is retained only for local mode.

Proposed administrator flow:

1. The initial workspace owner is provisioned from the server shell with a one-time bootstrap command.
2. The administrator opens **Settings → Workspace → Members**.
3. They enter an email and select an allowed role: Operator, Reviewer or Auditor. The administrator cannot promote themselves to site administrator or create another workspace owner from this ordinary form.
4. DocOps creates a high-entropy random invitation. Only a SHA-256 digest is stored in PostgreSQL; the raw token is shown once as a copyable HTTPS invitation link, or sent by a configured mail service. The invitation expires after 24 hours and can be revoked.
5. The recipient accepts the invitation, creates their own password and is added to the workspace atomically. The token is single-use. Existing accounts must authenticate before accepting a workspace invitation.
6. The administrator can change a member's workspace role, deactivate their membership and revoke outstanding invitations. The current administrator cannot remove their own last administrator membership.

Never email a generated password. Do not display an existing password, invite-token digest, database credential or secret key. Invitation links and authentication endpoints need rate limits, expiry, single-use validation, CSRF protection and generic failure messages that do not enumerate accounts.

## 6. Database security and connection configuration

Shared mode uses three distinct trust levels:

- **Migration/database-owner credential:** used only during controlled schema migrations and backups.
- **Runtime application credential:** owned by the application service. It receives only the DML permissions required for normal operation and sequence use. It is not a PostgreSQL superuser, database owner, role administrator, `CREATEDB`, `CREATEROLE` or `BYPASSRLS` role.
- **Human accounts:** authenticate to Django. They never receive SQL credentials.

The runtime database role should not own application tables or the schema. The migration process uses the separate migration credential, then the web process restarts with the restricted runtime credential. The local bootstrap role and local database layout stay independent from the shared server's roles.

All secrets live on the server in a protected environment file or secret store, outside the repository and outside the browser. Environment configuration includes at least:

- `DOCOPS_DEPLOYMENT_MODE=server`
- `DOCOPS_SECRET_KEY`
- `DOCOPS_ALLOWED_HOSTS`
- `DOCOPS_CSRF_TRUSTED_ORIGINS` (HTTPS origins only)
- `DOCOPS_DB_HOST`, `DOCOPS_DB_PORT`, `DOCOPS_DB_NAME`
- `DOCOPS_DB_USER`, `DOCOPS_DB_PASSWORD`
- database TLS mode and CA certificate path where PostgreSQL is on a separate host
- an explicit trusted-proxy setting when using Caddy/Nginx

The database health screen may show Connected/Unavailable, database engine, a safe host label and the last successful check. It must not display a connection string, password, certificate private key, `SECRET_KEY`, raw exception, or environment dump. Connection settings are edited on the server, not submitted from a workstation browser.

## 7. Authentication and application hardening

Before enabling shared mode:

- Force HTTPS for all pages, including login, invitation acceptance, administration and API routes.
- Set secure, HttpOnly, SameSite session cookies and CSRF cookies; rotate the session on login and privilege changes.
- Set `DEBUG=False`, exact `ALLOWED_HOSTS`, exact HTTPS CSRF trusted origins, CSP, HSTS and frame/content-type protections.
- Trust forwarded HTTPS headers only from the configured reverse proxy. Do not trust arbitrary client-supplied `X-Forwarded-Proto` or `Host` headers.
- Add login, invitation, upload and expensive API rate limits at both the reverse proxy and application boundaries.
- Require MFA for workspace administrators and platform administrators before internet-facing deployment; support it for other users.
- Use Django password hashing and validators. Store no raw passwords, reusable invitation tokens or API tokens.
- Keep CSRF enabled for browser sessions. Do not move session credentials into localStorage.
- Validate every upload, enforce existing size/page/time limits, store originals outside public static/media paths and serve downloads as attachments.
- Use Django ORM/parameterized queries. Any future raw SQL must use bound parameters, never string interpolation.
- Use generic authorization failures and sanitize logs. Never log passwords, cookies, authorization headers, raw invite tokens or database URLs.
- Keep backups encrypted at rest, restrict their access, define retention and rehearse restores.

PostgreSQL row-level security can be considered as an additional safeguard after workspace scoping is correct and connection-pooling behavior is tested. It is not a substitute for Django authorization and must not be enabled with an unsafe or caller-controlled workspace context.

## 8. Concurrency, duplicates and processing throughput

A multi-workstation app needs database-enforced integrity, not just a spinner or client-side button disabling.

Required invariants:

1. A unique database constraint prevents two concurrent uploads of the same PDF bytes in one workspace. Deduplication is workspace-wide, not per uploader.
2. An idempotency key, unique within workspace + actor + operation, makes retrying a network request safe. Repeating the same key returns the original result rather than creating a second order or approval.
3. Every state-changing document operation checks the current revision and uses a short `transaction.atomic()` section with `select_for_update()`. A stale user receives a conflict and the current saved state.
4. The approval snapshot and audit event are written in the same transaction as the status transition. Unique constraints prevent multiple approvals for one document.
5. A reviewer assignment is checked against active membership and role at the moment of assignment and decision. Revoking a role prevents future review actions.
6. Duplicate business order numbers are not automatically rejected unless the workspace has configured a reliable business key. Two suppliers may legitimately use the same purchase-order number.

Current extraction performs slow OCR while its document row is locked in a transaction. That must be refactored before running multiple web/worker processes. The target is a PostgreSQL-backed job queue:

- A short transaction creates/claims a job and records a lease/attempt token.
- OCR executes outside the database transaction.
- A second short transaction locks the document, verifies the current lease/revision and writes the result, evidence, status and audit event atomically.
- A worker claims jobs using `SELECT ... FOR UPDATE SKIP LOCKED`, renews leases and records attempts.
- An expired worker cannot overwrite a newer retry. A job can be retried safely with an idempotent attempt identifier.
- All workers use the same PostgreSQL queue; no workstation starts its own worker against the shared data.

This avoids holding row locks for the duration of OCR and lets the number of workers be increased without accepting duplicate results.

## 9. Backups, observability and operations

The server administrator needs a simple health page for:

- application availability and build/version;
- database connectivity and migration state;
- worker queue depth, oldest queued job and failed attempts;
- last successful backup and last restore rehearsal;
- disk use and available space for PostgreSQL and stored PDFs;
- certificate expiry and last successful HTTPS check.

Health output must be read-only and redact secrets. Detailed database/worker logs remain server-side and are available only to administrators. Audit records must include the actor, workspace, timestamp, action, document and revision.

Back up the database and source PDFs together. A successful `pg_dump` is not a restore test. Restore to an isolated database, verify document counts/checksums, PDFs, approvals, reviewer assignments and exports, then record the test.

## 10. User experience principles

The setup and management screens should be progressive rather than showing every advanced setting at once:

- **Choose deployment mode:** Local on this computer / Shared server for a team.
- **Local mode:** explain that data stays on this computer and is not shared.
- **Shared mode:** show the simple topology and a clear “Server administrator” versus “Workstation user” path.
- **Server setup:** hostname, HTTPS status, database status, protected configuration file status, migration status and backup status. Never ask ordinary workstation users for SQL credentials.
- **Workstation access:** one HTTPS address and a connection test; no database name/password fields.
- **Members:** searchable table with a role badge, active status and a focused edit menu. The role description appears before saving; removing the last admin is prevented.
- **Access denial:** explain what permission is missing and whom to contact without exposing internal IDs or SQL details.
- **Connection failures:** distinguish the server URL/VPN problem, HTTPS/certificate problem, application unavailable, and database unavailable. Offer a safe retry and a concise next step.

Apply the Apple Design Skill to the web app as cross-platform principles, not as an attempt to imitate macOS. Follow Purpose, Agency, Responsibility, Familiarity, Flexibility, Simplicity and Craft. Group settings, use progressive disclosure, make the primary next step clear, keep destructive controls separate and reversible where possible, provide explicit status text rather than color alone, and support keyboard operation and text scaling. Review at wide desktop and narrow workstation/tablet widths.

Relevant skill references for this scope: `SKILL.md`, `references/hig/settings.md`, `managing-accounts.md`, `privacy.md`, `onboarding.md`, `entering-data.md`, `layout.md`, `accessibility.md`, `typography.md`, `color.md` and `references/cross-platform.md`.

## 11. ECC security review gates

Use the official [ECC `security-review` workflow](https://github.com/affaan-m/ECC/tree/main/skills/security-review) after changes to authentication, permissions, invitations, workspace query scopes, API routes, database access, uploads or secrets. Its review must explicitly cover authorization, parameterized SQL/ORM usage, session/CSRF, XSS, SSRF, error leakage, secret handling and concurrency.

[ECC AgentShield / `security-scan`](https://github.com/affaan-m/ECC/tree/main/skills/security-scan) is a separate scanner for the agent harness configuration: agent instructions, hooks, MCP servers, permissions and secrets. It is useful for the Codex/ECC configuration, but it is not a Django penetration test and does not certify the runtime web application. Report these results separately. Only use an installed and reviewed AgentShield release; do not run an unpinned remote script on the server.

## 12. Release gates

Shared mode is not ready for production until all of these pass:

- migration tests from the current local schema with old document/approval snapshots preserved;
- two or more concurrent PostgreSQL upload tests proving workspace deduplication and idempotency;
- concurrent correct/approve/reassign tests proving no lost update, duplicate approval or stale worker overwrite;
- cross-workspace IDOR tests for every page, API, preview, source download and export;
- role matrix tests including attempts to self-promote, assign platform privileges or use a revoked membership;
- invitation replay, expiry, revocation, account-enumeration and CSRF tests;
- production settings and `manage.py check --deploy`;
- ECC security review and separately recorded AgentShield configuration scan;
- HTTPS/VPN test from at least two real workstation devices;
- desktop/narrow layout, keyboard-only and accessibility review using the Apple Design Skill;
- backup/restore rehearsal on an isolated environment.

Until the release gates pass, the README must label shared mode as planned or experimental, and the local mode remains the supported default.


## 13. Foundation already added on the development branch

The current branch now contains the first configuration and documentation layer:

- `config/deployment.py` keeps Local mode as the default and restricts its PostgreSQL host to loopback. Shared-server settings require a long secret, explicit exact hostnames, matching HTTPS CSRF origins, a trusted reverse proxy, a non-administrator runtime database username and private database addressing.
- A PostgreSQL host on another machine requires `sslmode=verify-full` and an existing CA certificate file. Public IP addresses are rejected by the server configuration parser.
- `config/settings.py` applies HTTPS redirect, secure session/CSRF cookies, HSTS and the explicit forwarded-protocol trust setting in server mode.
- Django deploy checks reject insecure shared-server settings. `manage.py check_runtime_db_role` inspects PostgreSQL role flags, database/schema creation rights, database/object ownership, membership in migration/admin roles and powerful built-in server/data roles.
- Public self-registration is blocked in server mode until the invitation system exists.
- The branch includes the administrator/workstation runbook and responsive UI/UX specification.

These checks are a foundation, not a security certification. The role audit command, settings parser and tests have not yet been executed against the user's local PostgreSQL/Windows setup. The actual web process, reverse proxy and PostgreSQL network rules still need to be provisioned and verified.
