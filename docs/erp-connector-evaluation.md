# ERP Connector Evaluation — ERPNext vs Odoo (Objective 5)

This document records the engineering evaluation performed before prioritizing DocOps' primary ERP connector, covering API design, permission inspection, versions, licensing, credential safety, and verification boundaries.

---

## 1. Technical Comparison: ERPNext vs Odoo

| Criterion | ERPNext (Frappe Framework) | Odoo (Community / Enterprise) |
| --- | --- | --- |
| **API protocol** | Native REST JSON (`/api/resource/Purchase Invoice`, `/api/resource/Purchase Order`) + method endpoints (`/api/method/frappe.auth.get_logged_user`) | JSON-RPC 2.0 (`/jsonrpc` calling `common` and `object.execute_kw`) or XML-RPC |
| **Authentication** | Stateless API Key/Secret (`Authorization: token <key>:<secret>`) scoped to a dedicated service user | Database name + UID + password/API key inside JSON-RPC payload |
| **Permission inspection** | Dedicated lightweight `GET /api/method/frappe.auth.get_logged_user` + `GET /api/resource/Purchase Invoice?limit_page_length=1` | `execute_kw('account.move', 'check_access_rights', ['create'])` |
| **Idempotency** | Native `bill_no` uniqueness + custom field `custom_docops_document_id` + `X-DocOps-Idempotency-Key` | `ref` field + client-side `IntegrationSyncLog` idempotency key |
| **License** | **GNU GPL-3.0** (full ERP accounting + procurement open source, no paid core paywall) | Core **LGPL-3.0**, but full accounting & advanced procurement modules require proprietary **Odoo Enterprise** license |
| **Local self-hosted testability** | Official `frappe/erpnext` Docker Compose stack (requires ~2–4 GiB RAM for MariaDB + Redis + Bench) | Official `odoo:18` + `postgres` Docker image (lightweight Community edition; Enterprise accounting not freely redistributable) |
| **Decision** | **Primary ERP connector** (`ERPNextAdapter` + REST/HMAC Webhook) for full open-source procurement & AP parity without Enterprise paywalls | **Secondary adapter** (`OdooAdapter`) supported with JSON-RPC payload mapping, secret masking, and `check_access_rights` inspection |

---

## 2. Credential Management Outside Source Code & Database

Every HTTP connector (`rest_api`, `webhook`, `erpnext`, `odoo`) supports **environment-variable indirection** via `env:VAR_NAME`:

- Example for ERPNext:
  - `auth_api_key`: `env:ERPNEXT_API_KEY`
  - `auth_api_secret`: `env:ERPNEXT_API_SECRET`
- Example for REST API / Webhook:
  - `auth_token`: `env:ERP_BEARER_TOKEN`
  - `auth_hmac_secret`: `env:WEBHOOK_HMAC_SECRET`

`documents/integrations.py` resolves `env:*` references strictly at request time (`resolve_auth_config()`), never persists resolved secret values in `IntegrationConnection` or `IntegrationSyncLog.request_payload`, masks any stored literal with `••••`, and fails fast with a clear diagnostic message if a referenced variable is unset.

---

## 3. Verification Boundaries (Honest Accounting)

| Verification layer | Status | Evidence |
| --- | --- | --- |
| **Automated contract & HTTP round-trip tests** | **Verified locally & in CI** | `tests/test_enterprise_procurement.py` spins up a live local `ThreadingHTTPServer` and verifies: `env:VAR` resolution, missing-env failure, `inspect_permissions` (`get_logged_user` + `Purchase Invoice` read), `test_connection` (`200`), dry-run preview, transient `503` failure -> `retry_sync_log` `201`, idempotency deduplication, HMAC-SHA256 `X-DocOps-Signature` verification, ERPNext `Authorization: token ...` header/schema, and native multi-sheet `.xlsx` export with formula neutralization. |
| **Live production/staging ERPNext or Odoo instance** | **Pending external environment** | Requires a running ERPNext v15+ (or Odoo 18+) server and real service-user API credentials provided by the deploying organization. No fictional credentials or mock responses are claimed as live production ERP certification. |

### Procedure to Validate Against a Real ERPNext Staging Instance

1. Create a dedicated ERPNext service user with role **Accounts User** / **Purchase User** (least privilege: read/create on `Purchase Invoice` and `Purchase Order`).
2. Generate an API Key & Secret in ERPNext User settings and export them in the DocOps host environment:
   ```powershell
   $env:ERPNEXT_API_KEY = "<your-erpnext-key>"
   $env:ERPNEXT_API_SECRET = "<your-erpnext-secret>"
   ```
3. In DocOps (`/integrations/`), create an **ERPNext** connection pointing to `https://<your-erpnext-host>/api/resource/Purchase%20Invoice` with `api_key = env:ERPNEXT_API_KEY` and `api_secret = env:ERPNEXT_API_SECRET`.
4. Run **Test** → **Permissions** → **Preview (dry-run)** → **Sync** on an approved test invoice, then verify idempotency by clicking **Sync** a second time (DocOps returns `"Duplicate sync prevented by idempotency key"` without creating a second draft invoice in ERPNext).
