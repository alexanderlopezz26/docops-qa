"""Enterprise integration adapters (REST API, HMAC Webhook, CSV/Excel, ERPNext, Odoo).

Supports connection testing, field mapping, dry-run sync previews, idempotent
deduplicated delivery, retries, error diagnostics, and secret masking.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from django.db import transaction
from django.utils import timezone

from .models import Document, IntegrationConnection, IntegrationSyncLog, ReconciliationCase
from .xlsx_export import build_xlsx_bytes

REQUEST_TIMEOUT_SECONDS = 8
SECRET_KEYS = frozenset({"token", "secret", "password", "api_secret", "hmac_secret", "api_key"})
_ENV_REF_PATTERN = re.compile(r"^env:([A-Z][A-Z0-9_]{1,63})$")


def resolve_secret_value(raw: Any) -> tuple[str, str]:
    """Resolve an integration credential from an env var reference ('env:VAR_NAME') or literal.

    Returns (resolved_value, source) where source is 'env:<VAR>' or 'stored' or 'missing_env'.
    Prefer 'env:VAR_NAME' so production credentials stay outside the database and source code.
    """
    text = str(raw or "").strip()
    if not text:
        return "", "empty"
    match = _ENV_REF_PATTERN.match(text)
    if match:
        var_name = match.group(1)
        val = os.environ.get(var_name, "")
        return val, (f"env:{var_name}" if val else f"missing_env:{var_name}")
    return text, "stored"


def resolve_auth_config(auth_config: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, str]]:
    """Resolve env: references in auth_config at runtime without mutating persisted settings."""
    resolved: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for key, val in (auth_config or {}).items():
        if key.lower() in SECRET_KEYS:
            r_val, src = resolve_secret_value(val)
            resolved[key] = r_val
            sources[key] = src
        else:
            resolved[key] = val
    return resolved, sources


def mask_auth_config(auth_config: dict[str, Any] | None) -> dict[str, Any]:
    """Return a UI/log-safe copy of auth_config preserving env: references and masking literals."""
    masked = {}
    for key, val in (auth_config or {}).items():
        if key.lower() in SECRET_KEYS and val:
            text = str(val).strip()
            masked[key] = text if _ENV_REF_PATTERN.match(text) else "••••"
        else:
            masked[key] = val
    return masked


def validate_endpoint_url(url: str) -> str:
    """Validate integration endpoint URL (HTTP/HTTPS only; block cloud metadata IPs)."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Endpoint URL is required for HTTP adapters.")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Endpoint URL must use http:// or https:// with a valid host.")
    host = (parsed.hostname or "").strip().lower()
    if host in {"169.254.169.254", "metadata.google.internal"}:
        raise ValueError("Cloud metadata hosts are forbidden.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_multicast:
            raise ValueError("Link-local and multicast IP addresses are forbidden.")
    except ValueError as exc:
        if "forbidden" in str(exc):
            raise
    return cleaned


def build_sync_idempotency_key(
    connection: IntegrationConnection,
    document: Document | None = None,
    reconciliation_case: ReconciliationCase | None = None,
) -> str:
    parts = [str(connection.pk)]
    if document is not None:
        parts.extend(["doc", str(document.pk), str(document.revision)])
    if reconciliation_case is not None:
        parts.extend(["case", str(reconciliation_case.pk), str(reconciliation_case.revision)])
    raw = ":".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:48]


def _apply_field_mapping(base_fields: dict[str, Any], mapping: dict[str, str] | None) -> dict[str, Any]:
    if not mapping:
        return dict(base_fields)
    mapped = {}
    for source_key, target_key in mapping.items():
        if source_key in base_fields and target_key:
            mapped[str(target_key)] = base_fields[source_key]
    for key, val in base_fields.items():
        if key not in mapping and key not in mapped:
            mapped[key] = val
    return mapped


def build_payload(
    connection: IntegrationConnection,
    document: Document | None = None,
    reconciliation_case: ReconciliationCase | None = None,
) -> dict[str, Any]:
    """Build adapter-specific structured ERP payload applying user field mappings."""
    doc_values = dict(document.values or {}) if document else {}
    mapped_fields = _apply_field_mapping(doc_values, connection.field_mapping)
    line_items = list(document.line_items or []) if document else []

    if connection.adapter_type == IntegrationConnection.AdapterType.ERPNEXT:
        return {
            "doctype": "Purchase Invoice" if (document and document.document_type in {"supplier_invoice", "cfdi_xml"}) else "Purchase Order",
            "supplier": mapped_fields.get("supplier", ""),
            "bill_no": mapped_fields.get("invoice_number") or mapped_fields.get("order_number", ""),
            "bill_date": mapped_fields.get("issue_date", ""),
            "currency": mapped_fields.get("currency", "USD"),
            "custom_docops_document_id": str(document.pk) if document else "",
            "custom_docops_reconciliation_status": document.reconciliation_status if document else "",
            "items": [
                {
                    "item_code": it.get("sku") or f"ITEM-{i + 1}",
                    "item_name": it.get("description") or it.get("sku") or f"Item {i + 1}",
                    "qty": float(it.get("quantity") or 1),
                    "rate": float(it.get("unit_price") or 0),
                }
                for i, it in enumerate(line_items)
            ],
            "grand_total": mapped_fields.get("total", "0.00"),
        }

    if connection.adapter_type == IntegrationConnection.AdapterType.ODOO:
        auth_cfg = connection.auth_config or {}
        return {
            "jsonrpc": "2.0",
            "method": "call",
            "params": {
                "service": "object",
                "method": "execute_kw",
                "args": [
                    auth_cfg.get("database", "odoo"),
                    auth_cfg.get("uid", 1),
                    "***" if auth_cfg.get("password") else "",
                    "account.move",
                    "create",
                    [{
                        "move_type": "in_invoice",
                        "ref": mapped_fields.get("invoice_number") or mapped_fields.get("order_number", ""),
                        "invoice_date": mapped_fields.get("issue_date", ""),
                        "docops_supplier": mapped_fields.get("supplier", ""),
                        "docops_currency": mapped_fields.get("currency", "USD"),
                        "docops_total": mapped_fields.get("total", "0.00"),
                        "invoice_line_ids": [
                            [0, 0, {
                                "name": it.get("description") or it.get("sku") or f"Line {i + 1}",
                                "quantity": float(it.get("quantity") or 1),
                                "price_unit": float(it.get("unit_price") or 0),
                            }]
                            for i, it in enumerate(line_items)
                        ],
                    }],
                ],
            },
            "id": str(document.pk) if document else "1",
        }

    payload: dict[str, Any] = {
        "event": "docops.document.synced",
        "adapter": connection.adapter_type,
        "document": {
            "id": str(document.pk) if document else None,
            "source_name": document.source_name if document else "",
            "document_type": document.document_type if document else "",
            "status": document.status if document else "",
            "reconciliation_status": document.reconciliation_status if document else "",
            "fields": mapped_fields,
            "line_items": line_items,
            "fiscal_validation": (document.fiscal_validation or {}) if document else {},
        },
    }
    if reconciliation_case is not None:
        payload["reconciliation"] = {
            "id": str(reconciliation_case.pk),
            "match_type": reconciliation_case.match_type,
            "status": reconciliation_case.status,
            "confidence_score": reconciliation_case.confidence_score,
            "summary": reconciliation_case.summary,
        }
    return payload


def _build_headers(connection: IntegrationConnection, body_bytes: bytes, idempotency_key: str) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "DocOps-Enterprise-Connector/1.0",
        "X-DocOps-Idempotency-Key": idempotency_key,
    }
    cfg, _ = resolve_auth_config(connection.auth_config)
    auth_type = connection.auth_type

    if auth_type == IntegrationConnection.AuthType.BEARER and cfg.get("token"):
        headers["Authorization"] = f"Bearer {cfg['token']}"
    elif auth_type == IntegrationConnection.AuthType.BASIC and cfg.get("username"):
        raw = f"{cfg['username']}:{cfg.get('password', '')}".encode("utf-8")
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
    elif auth_type == IntegrationConnection.AuthType.API_KEY and cfg.get("api_key"):
        header_name = str(cfg.get("header_name") or "X-API-Key").strip()
        headers[header_name] = str(cfg["api_key"])
    elif auth_type == IntegrationConnection.AuthType.ERPNEXT_TOKEN and cfg.get("api_key"):
        headers["Authorization"] = f"token {cfg['api_key']}:{cfg.get('api_secret', '')}"
    elif auth_type == IntegrationConnection.AuthType.HMAC_WEBHOOK and cfg.get("hmac_secret"):
        sig = hmac.new(str(cfg["hmac_secret"]).encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
        headers["X-DocOps-Signature"] = f"sha256={sig}"
    return headers


def _http_request(url: str, *, method: str, headers: dict[str, str], body: bytes | None = None) -> tuple[int, str]:
    safe_url = validate_endpoint_url(url)
    req = urllib.request.Request(safe_url, data=body, headers=headers, method=method)  # nosec B310 - scheme validated in validate_endpoint_url
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:  # nosec B310
            excerpt = resp.read(2048).decode("utf-8", errors="replace")
            return int(resp.status), excerpt
    except urllib.error.HTTPError as err:
        excerpt = ""
        try:
            excerpt = err.read(1024).decode("utf-8", errors="replace")
        except Exception:
            excerpt = str(err)
        return int(err.code), excerpt


def test_connection(connection: IntegrationConnection) -> dict[str, Any]:
    """Run a live connectivity & credential check against the configured endpoint."""
    now = timezone.now()
    if connection.adapter_type == IntegrationConnection.AdapterType.CSV_EXCEL:
        sample = build_xlsx_bytes([("HealthCheck", ["Check"], [["OK"]])])
        ok = len(sample) > 100
        msg = "CSV & native Excel (.xlsx) generator ready."
        connection.last_tested_at = now
        connection.last_test_ok = ok
        connection.last_test_message = msg
        connection.save(update_fields=["last_tested_at", "last_test_ok", "last_test_message", "updated_at"])
        return {"ok": ok, "http_status": 200, "message": msg}

    try:
        safe_url = validate_endpoint_url(connection.endpoint_url)
    except ValueError as exc:
        msg = str(exc)
        connection.last_tested_at = now
        connection.last_test_ok = False
        connection.last_test_message = msg[:300]
        connection.save(update_fields=["last_tested_at", "last_test_ok", "last_test_message", "updated_at"])
        return {"ok": False, "http_status": None, "message": msg}

    probe_body = json.dumps({"event": "docops.connection.test", "connection": connection.name}).encode("utf-8")
    headers = _build_headers(connection, probe_body, f"probe-{connection.pk}")
    method = "POST" if connection.adapter_type in {
        IntegrationConnection.AdapterType.WEBHOOK,
        IntegrationConnection.AdapterType.ODOO,
    } else "GET"

    try:
        status_code, excerpt = _http_request(
            safe_url, method=method, headers=headers, body=probe_body if method == "POST" else None,
        )
        ok = 200 <= status_code < 300
        msg = f"HTTP {status_code}: {excerpt[:180]}" if excerpt else f"HTTP {status_code}"
    except Exception as exc:
        ok = False
        status_code = None
        msg = f"Connection failed: {exc}"

    connection.last_tested_at = now
    connection.last_test_ok = ok
    connection.last_test_message = msg[:300]
    connection.save(update_fields=["last_tested_at", "last_test_ok", "last_test_message", "updated_at"])
    return {"ok": ok, "http_status": status_code, "message": msg}


def preview_sync(
    connection: IntegrationConnection,
    actor,
    *,
    document: Document | None = None,
    reconciliation_case: ReconciliationCase | None = None,
) -> IntegrationSyncLog:
    """Create a DRY_RUN sync preview log showing exact mapped payload without remote side effects."""
    payload = build_payload(connection, document, reconciliation_case)
    idem = build_sync_idempotency_key(connection, document, reconciliation_case)
    return IntegrationSyncLog.objects.create(
        connection=connection,
        owner=actor,
        document=document,
        reconciliation_case=reconciliation_case,
        idempotency_key=idem,
        status=IntegrationSyncLog.Status.DRY_RUN,
        request_payload=payload,
        response_excerpt="Dry-run preview only; no external request sent.",
    )


@transaction.atomic
def push_sync(
    connection: IntegrationConnection,
    actor,
    *,
    document: Document | None = None,
    reconciliation_case: ReconciliationCase | None = None,
    force: bool = False,
) -> tuple[IntegrationSyncLog, bool]:
    """Execute a live, idempotent sync to the external adapter. Returns (log, deduplicated)."""
    idem = build_sync_idempotency_key(connection, document, reconciliation_case)
    if not force:
        existing = IntegrationSyncLog.objects.filter(
            connection=connection,
            idempotency_key=idem,
            status=IntegrationSyncLog.Status.SUCCESS,
        ).first()
        if existing is not None:
            return existing, True

    payload = build_payload(connection, document, reconciliation_case)

    # For CSV/Excel adapter, mark successful export package generation directly.
    if connection.adapter_type == IntegrationConnection.AdapterType.CSV_EXCEL:
        log = IntegrationSyncLog.objects.create(
            connection=connection,
            owner=actor,
            document=document,
            reconciliation_case=reconciliation_case,
            idempotency_key=idem,
            status=IntegrationSyncLog.Status.SUCCESS,
            http_status=200,
            request_payload=payload,
            response_excerpt="Prepared structured export record for CSV/Excel (.xlsx) download.",
        )
        return log, False

    # Build live wire body (restore Odoo password only on wire, never persist secret in request_payload).
    wire_payload = json.loads(json.dumps(payload))
    if connection.adapter_type == IntegrationConnection.AdapterType.ODOO:
        resolved_cfg, _ = resolve_auth_config(connection.auth_config)
        pw = resolved_cfg.get("password")
        if pw:
            wire_payload["params"]["args"][2] = pw
    body_bytes = json.dumps(wire_payload, ensure_ascii=False).encode("utf-8")
    headers = _build_headers(connection, body_bytes, idem)

    try:
        status_code, excerpt = _http_request(connection.endpoint_url, method="POST", headers=headers, body=body_bytes)
        if 200 <= status_code < 300:
            sync_status = IntegrationSyncLog.Status.SUCCESS
            err_msg = ""
        else:
            sync_status = IntegrationSyncLog.Status.FAILED
            err_msg = f"Remote endpoint returned HTTP {status_code}"
    except Exception as exc:
        status_code = None
        excerpt = ""
        sync_status = IntegrationSyncLog.Status.FAILED
        err_msg = str(exc)[:500]

    log = IntegrationSyncLog.objects.create(
        connection=connection,
        owner=actor,
        document=document,
        reconciliation_case=reconciliation_case,
        idempotency_key=idem,
        status=sync_status,
        http_status=status_code,
        request_payload=payload,
        response_excerpt=excerpt[:2000],
        error_message=err_msg,
    )
    return log, False


@transaction.atomic
def retry_sync_log(sync_log: IntegrationSyncLog, actor) -> IntegrationSyncLog:
    """Retry a previously failed IntegrationSyncLog, updating attempt count and diagnostics."""
    locked = IntegrationSyncLog.objects.select_for_update().select_related("connection").get(
        pk=sync_log.pk, owner=actor,
    )
    conn = locked.connection
    payload = locked.request_payload or build_payload(conn, locked.document, locked.reconciliation_case)
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = _build_headers(conn, body_bytes, locked.idempotency_key)

    locked.attempt_count += 1
    try:
        status_code, excerpt = _http_request(conn.endpoint_url, method="POST", headers=headers, body=body_bytes)
        locked.http_status = status_code
        locked.response_excerpt = excerpt[:2000]
        if 200 <= status_code < 300:
            locked.status = IntegrationSyncLog.Status.SUCCESS
            locked.error_message = ""
        else:
            locked.status = IntegrationSyncLog.Status.FAILED
            locked.error_message = f"Retry #{locked.attempt_count} returned HTTP {status_code}"
    except Exception as exc:
        locked.status = IntegrationSyncLog.Status.FAILED
        locked.error_message = f"Retry #{locked.attempt_count} failed: {exc}"[:500]

    locked.save(update_fields=["attempt_count", "http_status", "response_excerpt", "status", "error_message", "updated_at"])
    return locked


def inspect_permissions(connection: IntegrationConnection) -> dict[str, Any]:
    """Inspect effective connector permissions and credential hygiene against the remote endpoint.

    Distinguishes live verified checks from missing env credentials or unreachable hosts.
    """
    _, cred_sources = resolve_auth_config(connection.auth_config)
    missing_envs = [src for src in cred_sources.values() if src.startswith("missing_env:")]
    uses_env_refs = any(src.startswith("env:") for src in cred_sources.values())

    if connection.adapter_type == IntegrationConnection.AdapterType.CSV_EXCEL:
        return {
            "ok": True,
            "adapter": connection.adapter_type,
            "credential_sources": cred_sources,
            "uses_env_refs": uses_env_refs,
            "permissions": {"read": True, "write_export": True},
            "message": "Local CSV and native .xlsx export permissions ready.",
        }

    if missing_envs:
        return {
            "ok": False,
            "adapter": connection.adapter_type,
            "credential_sources": cred_sources,
            "uses_env_refs": False,
            "permissions": {},
            "message": f"Missing environment variable(s): {', '.join(missing_envs)}",
        }

    try:
        safe_url = validate_endpoint_url(connection.endpoint_url)
    except ValueError as exc:
        return {
            "ok": False,
            "adapter": connection.adapter_type,
            "credential_sources": cred_sources,
            "uses_env_refs": uses_env_refs,
            "permissions": {},
            "message": str(exc),
        }

    parsed = urllib.parse.urlparse(safe_url)
    base_origin = f"{parsed.scheme}://{parsed.netloc}"
    headers = _build_headers(connection, b"", f"perm-{connection.pk}")

    if connection.adapter_type == IntegrationConnection.AdapterType.ERPNEXT:
        checks = {}
        try:
            u_status, u_body = _http_request(
                f"{base_origin}/api/method/frappe.auth.get_logged_user",
                method="GET", headers=headers,
            )
            checks["logged_user_status"] = u_status
            checks["logged_user_excerpt"] = u_body[:120]
            r_status, _ = _http_request(
                f"{base_origin}/api/resource/Purchase%20Invoice?limit_page_length=1",
                method="GET", headers=headers,
            )
            checks["purchase_invoice_read_status"] = r_status
            ok = (200 <= u_status < 300) and (200 <= r_status < 300)
            msg = (
                f"ERPNext auth HTTP {u_status}, Purchase Invoice read HTTP {r_status}."
                if ok else f"ERPNext permission check failed (user={u_status}, read={r_status})."
            )
        except Exception as exc:
            ok = False
            msg = f"ERPNext permission inspection failed: {exc}"
        return {
            "ok": ok,
            "adapter": connection.adapter_type,
            "credential_sources": cred_sources,
            "uses_env_refs": uses_env_refs,
            "permissions": checks,
            "message": msg,
        }

    if connection.adapter_type == IntegrationConnection.AdapterType.ODOO:
        resolved_cfg, _ = resolve_auth_config(connection.auth_config)
        body = json.dumps({
            "jsonrpc": "2.0",
            "method": "call",
            "params": {
                "service": "object",
                "method": "execute_kw",
                "args": [
                    resolved_cfg.get("database", "odoo"),
                    resolved_cfg.get("uid", 1),
                    resolved_cfg.get("password", ""),
                    "account.move",
                    "check_access_rights",
                    ["create"],
                    {"raise_exception": False},
                ],
            },
            "id": "perm-check",
        }).encode("utf-8")
        try:
            status_code, excerpt = _http_request(safe_url, method="POST", headers=headers, body=body)
            ok = 200 <= status_code < 300
            return {
                "ok": ok,
                "adapter": connection.adapter_type,
                "credential_sources": cred_sources,
                "uses_env_refs": uses_env_refs,
                "permissions": {"http_status": status_code, "response": excerpt[:160]},
                "message": f"Odoo check_access_rights HTTP {status_code}: {excerpt[:120]}",
            }
        except Exception as exc:
            return {
                "ok": False,
                "adapter": connection.adapter_type,
                "credential_sources": cred_sources,
                "uses_env_refs": uses_env_refs,
                "permissions": {},
                "message": f"Odoo permission inspection failed: {exc}",
            }

    # REST API / Webhook probe
    try:
        status_code, excerpt = _http_request(safe_url, method="GET", headers=headers)
        ok = 200 <= status_code < 300 or status_code == 405
        return {
            "ok": ok,
            "adapter": connection.adapter_type,
            "credential_sources": cred_sources,
            "uses_env_refs": uses_env_refs,
            "permissions": {"endpoint_probe_status": status_code},
            "message": f"Endpoint reachable (HTTP {status_code}). {excerpt[:100]}".strip(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "adapter": connection.adapter_type,
            "credential_sources": cred_sources,
            "uses_env_refs": uses_env_refs,
            "permissions": {},
            "message": f"Permission inspection failed: {exc}",
        }


def export_documents_xlsx(documents: list[Document], cases: list[ReconciliationCase] | None = None) -> bytes:
    """Export procurement documents, line items, and reconciliation cases into a native .xlsx workbook."""
    doc_headers = [
        "Document ID", "File", "Type", "Status", "Reconciliation", "Risk Policy",
        "Calibrated Confidence", "Order / Invoice #", "Supplier", "Tax ID",
        "Date", "Currency", "Subtotal", "Tax", "Total",
    ]
    doc_rows = []
    item_headers = ["Document ID", "Order / Invoice #", "Supplier", "SKU", "Description", "Qty", "Unit Price", "Discount", "Line Total"]
    item_rows = []

    for doc in documents:
        vals = doc.values or {}
        conf = (doc.confidence_summary or {}).get("overall_confidence", "")
        ref = vals.get("invoice_number") or vals.get("order_number") or ""
        doc_rows.append([
            str(doc.pk), doc.source_name, doc.document_type, doc.status,
            doc.reconciliation_status, doc.risk_decision, conf,
            ref, vals.get("supplier", ""), vals.get("tax_id", ""),
            vals.get("issue_date", ""), vals.get("currency", ""),
            vals.get("subtotal", ""), vals.get("tax", ""), vals.get("total", ""),
        ])
        for it in doc.line_items or []:
            item_rows.append([
                str(doc.pk), ref, vals.get("supplier", ""),
                it.get("sku", ""), it.get("description", ""),
                it.get("quantity", ""), it.get("unit_price", ""),
                it.get("discount", ""), it.get("line_total", ""),
            ])

    sheets = [
        ("Documents", doc_headers, doc_rows),
        ("Line_Items", item_headers, item_rows),
    ]
    if cases:
        case_headers = ["Case ID", "Match Type", "Status", "Confidence", "PO Total", "Invoice Total", "Discrepancies"]
        case_rows = [
            [
                str(c.pk), c.match_type, c.status, c.confidence_score,
                (c.summary or {}).get("po_total", ""),
                (c.summary or {}).get("invoice_total", ""),
                (c.summary or {}).get("discrepancies_count", 0),
            ]
            for c in cases
        ]
        sheets.append(("Reconciliation", case_headers, case_rows))
    return build_xlsx_bytes(sheets)
