# Shared-server setup guide

Status: **planned deployment workflow; not yet available for team use.**

This guide explains the intended setup and the safeguards the implementation must provide. The current working release remains **Local mode**. The new server configuration foundation is not the same as completed workspace sharing: membership, invitation, shared document scope, role management and multi-worker processing are still pending.

## Choose the correct mode

| Mode | Where the application runs | Where PostgreSQL runs | Who can see the orders |
| --- | --- | --- | --- |
| Local | One workstation | Same workstation | Accounts on that local installation |
| Shared server (target) | One central server | Private to that server or its private network | Active members of the same workspace |

**Do not point several local installations at one remote PostgreSQL database.** The supported target is one Django application and one PostgreSQL database serving all workstation browsers. That keeps SQL credentials and document storage off client devices and provides one authorization boundary.

## Who does what

### Server administrator

The server administrator is responsible for the host, DNS, HTTPS certificate, VPN/firewall, PostgreSQL service, protected environment settings, backups and application deployment. This is an infrastructure role, not an everyday purchasing account.

The first workspace administrator must be provisioned by a controlled server-side bootstrap process. That identity is a workspace administrator only. It must not be a Django `is_superuser`, PostgreSQL superuser or database owner.

### Workstation user

A workstation user opens one organization HTTPS address, signs in and works with the shared order queue in a browser. The workstation does not need PostgreSQL, Python, the OCR engine, database passwords or database network access. The server processes files and writes the shared records.

## Intended server setup sequence

1. **Provision a dedicated server.** Use a maintained operating system, restricted administrative access, disk encryption where supported, time synchronization, endpoint protection and a patching/backup plan. Do not use a personal workstation as the permanent shared database host.
2. **Choose private network access.** For an internal deployment, use the company LAN plus managed device access. For remote access, prefer a VPN such as WireGuard. Publish only the HTTPS application endpoint. Do not forward PostgreSQL's port to the user LAN or internet.
3. **Configure a trusted HTTPS reverse proxy.** Caddy or Nginx terminates TLS and forwards only to the Django service on loopback or a private application network. The Django service must not also be reachable directly from untrusted networks. Forwarded HTTPS headers are trusted only from this proxy.
4. **Provision PostgreSQL privately.** Bind PostgreSQL to loopback or a private network reachable only by the application and a controlled migration process. Use separate credentials:
   - a migration role that owns the schema and is used only by a controlled deployment/migration command;
   - a runtime application role with only the required table DML and sequence privileges.
   
   The runtime role must not be a superuser, database owner, role administrator, `CREATEDB`, `CREATEROLE`, `REPLICATION` or `BYPASSRLS` role. Never reuse `postgres`, `docops_local_admin` or a migration credential in the web process.
5. **Create protected server configuration.** Store it outside the Git checkout, restrict it to the service account and administrators, and exclude it from backups exported to untrusted locations. Do not paste secrets into the browser, README, shell history, screenshots or support tickets.
6. **Install the application and OCR requirements.** Keep the application pinned to reviewed dependencies. Install both `eng` and `spa` trained data if the workspace will use the bilingual default template. Run migrations with the migration credential, then start the application with only the restricted runtime credential.
7. **Enable the workspace and administrator bootstrap only after their release gates pass.** The invitation-only bootstrap creates the first workspace administrator. Public registration is disabled in Shared-server mode. The browser panel then invites members and assigns workspace roles.
8. **Verify before onboarding users.** Run `manage.py check --deploy` and `manage.py check_runtime_db_role` with the restricted runtime credential, an application security review, cross-workspace authorization tests, concurrent upload/review/approval tests, HTTPS checks from a workstation, and a backup/restore rehearsal. Verify that the database port is unreachable from a workstation.

## Server configuration contract

The configuration foundation on the development branch recognizes these server-side environment variables:

| Variable | Purpose |
| --- | --- |
| `DOCOPS_DEPLOYMENT_MODE=server` | Explicitly opts into server-mode settings; local remains the default |
| `DOCOPS_SECRET_KEY` | Unique, random Django secret; at least 50 characters |
| `DOCOPS_ALLOWED_HOSTS` | Comma-separated exact hostnames, no wildcard |
| `DOCOPS_CSRF_TRUSTED_ORIGINS` | Comma-separated exact HTTPS origins |
| `DOCOPS_TRUST_PROXY=1` | Explicitly trusts the configured HTTPS reverse proxy |
| `DOCOPS_DB_HOST`, `DOCOPS_DB_PORT` | PostgreSQL host and port, private to the service |
| `DOCOPS_DB_NAME`, `DOCOPS_DB_USER`, `DOCOPS_DB_PASSWORD` | Database and restricted runtime credentials |
| `DOCOPS_DB_SSLMODE=verify-full` | Required when PostgreSQL is on another host |
| `DOCOPS_DB_SSLROOTCERT` | CA certificate used to verify a remote PostgreSQL server |
| `DOCOPS_HSTS_INCLUDE_SUBDOMAINS=1` | Optional only when every subdomain is HTTPS-only |

For example, the intended shape (not a ready-to-deploy secret file) is:

```powershell
$env:DOCOPS_DEPLOYMENT_MODE = "server"
$env:DOCOPS_SECRET_KEY = "<unique random secret generated on the server>"
$env:DOCOPS_ALLOWED_HOSTS = "docops.example.internal"
$env:DOCOPS_CSRF_TRUSTED_ORIGINS = "https://docops.example.internal"
$env:DOCOPS_TRUST_PROXY = "1"
$env:DOCOPS_DB_HOST = "127.0.0.1"
$env:DOCOPS_DB_PORT = "5432"
$env:DOCOPS_DB_NAME = "docops"
$env:DOCOPS_DB_USER = "docops_app"
$env:DOCOPS_DB_PASSWORD = "<restricted runtime role password>"
```

If PostgreSQL is on a separate private host, `DOCOPS_DB_HOST` must be its private DNS name and `DOCOPS_DB_SSLROOTCERT` must point to the trusted CA certificate on the server. The configuration refuses remote database connections that do not use certificate-verified TLS (`verify-full`). Do not use a public IP address or open PostgreSQL to workstations.

The application settings currently configure the reverse-proxy trust header only when the explicit setting is enabled. This is safe only if the reverse proxy is the sole network path to Django and overwrites, rather than forwards, any client-supplied `X-Forwarded-Proto` header.

For a DNS database hostname, the application validates hostname syntax but deliberately does not resolve DNS during settings loading. Before deployment, verify that every A and AAAA answer (including CNAME targets) from the Django server points only to approved private network addresses. Enforce the same restriction with network ACLs or a firewall. This check must be repeated when DNS records or network infrastructure change; hostname syntax and TLS alone do not establish that the destination is private.

## Workstation onboarding

When Shared-server mode is released, workstation onboarding should be:

1. Connect to the company LAN or approved VPN.
2. Open the HTTPS address supplied by the server administrator.
3. Confirm the browser displays a trusted certificate.
4. Accept the one-time invitation and create a personal account.
5. Sign in and choose Spanish or English.
6. Open **Purchase orders** and use the workspace templates.

The workstation never enters the database host, database name, SQL username or SQL password. If the service is unavailable, the app should distinguish VPN/network, DNS, certificate, application and database health errors without exposing server exception details.

## Workspace roles

| Role | Intended access |
| --- | --- |
| Workspace Administrator | Manage invitations, member roles and workspace settings; work with all workspace documents |
| Operator | Upload and manage orders within the workspace; cannot administer members |
| Reviewer | Read and decide only assigned review tasks; cannot edit the owner's submitted fields |
| Auditor | Read documents and audit history; cannot upload, correct, approve or manage members |

Changing a role takes effect on the next request and is rechecked on every service operation. Removing membership immediately removes access to queue, document detail, preview, source PDF, API and exports. The workspace administrator cannot grant platform-superuser or PostgreSQL privileges from the UI.

## Everyday security rules

- Never share a SQL password with workstation users.
- Never expose PostgreSQL port 5432 to a workstation subnet or the internet.
- Never enable `DEBUG` in server mode.
- Never use `ALLOWED_HOSTS = ["*"]` or broad CSRF origins.
- Never store invitation tokens, passwords, private keys or database URLs in Git.
- Never treat a hidden UI button or role name as an authorization check.
- Never trust workspace IDs, owner IDs, role names or reviewer IDs submitted by the browser without resolving them against the authenticated membership.
- Use database constraints and idempotency keys for duplicate prevention; do not rely only on disabled buttons.
- Keep OCR outside long database transactions. Workers must use leased, versioned jobs so stale attempts cannot overwrite newer document revisions.
- Back up the database and source-PDF storage together and periodically rehearse a restore in isolation.

## Current implementation boundary

The development branch contains:

- a deployment-mode configuration parser;
- loopback-only PostgreSQL defaults for Local mode;
- explicit server-only domain, CSRF, secret-key, proxy and database TLS requirements;
- HTTPS redirect, secure cookies and HSTS settings for server mode;
- Django deployment checks for the server security settings;
- the target architecture and this operator runbook.

The branch does **not** yet provide a completed shared workspace model, migration of existing accounts to workspaces, invitation acceptance, administrator member panel, workspace-wide document queries, row-level tenant isolation, or a PostgreSQL-backed asynchronous extraction queue. Existing views still isolate documents and templates by individual owner, and OCR processing currently occurs inside the document transaction. Consequently, **do not deploy server mode to share company orders yet**. These remaining items need implementation and local verification before the mode is exposed as a supported user option.
