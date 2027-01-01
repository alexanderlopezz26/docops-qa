"""Enterprise procurement views & JSON APIs for DocOps QA.

Provides:
- 2-way & 3-way Reconciliation Hub
- Exception & Approval Workbench (with Segregation of Duties & optimistic locking)
- Vendor Catalog & Hierarchical Tolerance Policies
- Enterprise Integrations Console (REST, Webhook, CSV/Excel, ERPNext, Odoo) + native .xlsx export
- Calibration, Productivity & Persistent Job Queue Analytics Dashboard
- Guided Setup Wizard, Roles Management & 1-Click Enterprise Demo Onboarding
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import exceptions as exc_service
from . import integrations as int_service
from . import job_queue
from .calibration import compute_calibration_report
from .document_types import ensure_procurement_templates

DEMO_USERNAME = "demo_operator"
from .domain import normalize_label
from .models import (
    Document,
    DocumentType,
    ExceptionTicket,
    IntegrationConnection,
    IntegrationSyncLog,
    OrganizationSetup,
    ProcessingJob,
    ReconciliationCase,
    TolerancePolicy,
    Vendor,
)
from .onboarding_demo import load_enterprise_demo_dataset
from .reconciliation import run_reconciliation, suggest_reconciliation_candidates
from .reviewers import REVIEWER_GROUP, eligible_reviewers
from .services import WorkflowError

User = get_user_model()

ENTERPRISE_ERRORS = {
    "segregation_of_duties_violation": _(
        "Segregation of duties policy prevents the preparer or editor from approving this operation."
    ),
    "stale_revision": _("Someone updated this record concurrently. Reload and review the latest state."),
    "invalid_reviewer": _("Enter an active operator username eligible for review."),
    "review_reason_required": _("Enter a note between 3 and 400 characters."),
    "invalid_document_state": _("This action is not allowed in the current status."),
    "not_found": _("This record or action is unavailable."),
}


def _parse_decimal(raw: str | None, default: Decimal) -> Decimal:
    try:
        return Decimal(str(raw or "").strip())
    except InvalidOperation:
        return default


def _parse_json_dict(raw: str | None) -> dict:
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------------------
# 1. Reconciliation Hub (2-way & 3-way Matching)
# ---------------------------------------------------------------------------


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def reconciliation_list(request):
    error = ""
    if request.method == "POST":
        po_ids = request.POST.getlist("purchase_orders")
        receipt_ids = request.POST.getlist("receipts")
        invoice_ids = request.POST.getlist("invoices")
        require_three = request.POST.get("match_mode") == "3_way"

        pos = list(Document.objects.filter(owner=request.user, pk__in=po_ids))
        recs = list(Document.objects.filter(owner=request.user, pk__in=receipt_ids))
        invs = list(Document.objects.filter(owner=request.user, pk__in=invoice_ids))
        if not pos and not invs:
            error = _("Select at least one Purchase Order or Supplier Invoice to run matching.")
        else:
            case = run_reconciliation(
                request.user,
                purchase_orders=pos,
                receipts=recs,
                invoices=invs,
                require_three_way=require_three,
            )
            return redirect("reconciliation-detail", pk=case.pk)

    cases = list(
        ReconciliationCase.objects.filter(owner=request.user)
        .select_related("vendor", "approved_by")
        .prefetch_related("discrepancies", "purchase_orders", "receipts", "invoices")[:60]
    )
    docs = list(Document.objects.filter(owner=request.user).order_by("-created_at")[:120])
    po_docs = [d for d in docs if d.document_type == DocumentType.PURCHASE_ORDER]
    receipt_docs = [d for d in docs if d.document_type in {DocumentType.GOODS_RECEIPT, DocumentType.DELIVERY_NOTE}]
    invoice_docs = [d for d in docs if d.document_type in {DocumentType.SUPPLIER_INVOICE, DocumentType.CFDI_XML, DocumentType.CREDIT_NOTE}]

    suggestions = suggest_reconciliation_candidates(request.user, limit=8)
    counts = {
        "total": len(cases),
        "matched": sum(1 for c in cases if c.status in {ReconciliationCase.Status.MATCHED, ReconciliationCase.Status.APPROVED}),
        "discrepancy": sum(1 for c in cases if c.status in {ReconciliationCase.Status.DISCREPANCY, ReconciliationCase.Status.INCOMPLETE}),
        "duplicate": sum(1 for c in cases if c.status == ReconciliationCase.Status.DUPLICATE),
    }
    return render(request, "documents/reconciliation_list.html", {
        "cases": cases,
        "suggestions": suggestions,
        "po_docs": po_docs or docs,
        "receipt_docs": receipt_docs,
        "invoice_docs": invoice_docs or docs,
        "counts": counts,
        "error": error,
    })


@never_cache
@login_required
@require_GET
def reconciliation_detail(request, pk):
    case = get_object_or_404(
        ReconciliationCase.objects.select_related("vendor", "approved_by").prefetch_related(
            "purchase_orders", "receipts", "invoices", "discrepancies", "exceptions",
        ),
        pk=pk,
        owner=request.user,
    )
    matched_lines = (case.evidence or {}).get("matched_lines", [])
    return render(request, "documents/reconciliation_detail.html", {
        "case": case,
        "matched_lines": matched_lines,
        "discrepancies": list(case.discrepancies.all()),
        "tickets": list(case.exceptions.all()),
    })


@never_cache
@login_required
@require_POST
def api_reconciliation_run(request):
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"error": "invalid_json"}, status=400)
    pos = list(Document.objects.filter(owner=request.user, pk__in=body.get("purchase_orders") or []))
    recs = list(Document.objects.filter(owner=request.user, pk__in=body.get("receipts") or []))
    invs = list(Document.objects.filter(owner=request.user, pk__in=body.get("invoices") or []))
    if not pos and not invs:
        return JsonResponse({"error": "documents_required"}, status=400)
    case = run_reconciliation(
        request.user,
        purchase_orders=pos,
        receipts=recs,
        invoices=invs,
        require_three_way=bool(body.get("require_three_way")),
    )
    return JsonResponse({
        "id": str(case.pk),
        "match_type": case.match_type,
        "status": case.status,
        "confidence_score": case.confidence_score,
        "summary": case.summary,
        "evidence": case.evidence,
        "discrepancies": [
            {
                "code": d.code,
                "severity": d.severity,
                "field_key": d.field_key,
                "expected_value": d.expected_value,
                "actual_value": d.actual_value,
                "variance": d.variance,
                "explanation": d.explanation,
            }
            for d in case.discrepancies.all()
        ],
    }, status=201)


# ---------------------------------------------------------------------------
# 2. Exception & Approval Workbench
# ---------------------------------------------------------------------------


@never_cache
@login_required
@require_GET
def exception_inbox(request):
    status_filter = request.GET.get("status", "active")
    category_filter = request.GET.get("category", "")
    qs = ExceptionTicket.objects.filter(
        Q(owner=request.user) | Q(assigned_to=request.user) | Q(escalated_to=request.user)
    ).select_related("owner", "prepared_by", "assigned_to", "escalated_to", "decided_by", "document", "reconciliation_case")

    all_tickets = list(qs)
    counts = {
        "active": sum(1 for t in all_tickets if t.status in {ExceptionTicket.Status.OPEN, ExceptionTicket.Status.IN_REVIEW, ExceptionTicket.Status.ESCALATED}),
        "open": sum(1 for t in all_tickets if t.status == ExceptionTicket.Status.OPEN),
        "escalated": sum(1 for t in all_tickets if t.status == ExceptionTicket.Status.ESCALATED),
        "decided": sum(1 for t in all_tickets if t.status in {ExceptionTicket.Status.APPROVED, ExceptionTicket.Status.REJECTED, ExceptionTicket.Status.RESOLVED}),
    }

    filtered = all_tickets
    if status_filter == "active":
        filtered = [t for t in filtered if t.status in {ExceptionTicket.Status.OPEN, ExceptionTicket.Status.IN_REVIEW, ExceptionTicket.Status.ESCALATED}]
    elif status_filter in ExceptionTicket.Status.values:
        filtered = [t for t in filtered if t.status == status_filter]
    if category_filter in ExceptionTicket.Category.values:
        filtered = [t for t in filtered if t.category == category_filter]

    priority_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    filtered.sort(key=lambda t: (priority_rank.get(t.priority, 4), -t.created_at.timestamp()))

    return render(request, "documents/exception_inbox.html", {
        "tickets": filtered,
        "counts": counts,
        "status_filter": status_filter,
        "category_filter": category_filter,
        "categories": ExceptionTicket.Category.choices,
        "statuses": ExceptionTicket.Status.choices,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def exception_detail(request, pk):
    ticket = get_object_or_404(
        ExceptionTicket.objects.select_related(
            "owner", "prepared_by", "assigned_to", "escalated_to", "decided_by", "document", "reconciliation_case",
        ).prefetch_related("comments__author"),
        pk=pk,
    )
    if not exc_service.can_view_ticket(ticket, request.user):
        return render(request, "403.html", status=403)

    error = ""
    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            rev = int(request.POST.get("revision", "-1"))
        except ValueError:
            rev = -1
        try:
            if action == "comment":
                exc_service.add_comment(ticket, request.user, request.POST.get("body", ""))
            elif action == "assign":
                exc_service.assign_ticket(ticket, request.user, rev, request.POST.get("assignee", ""))
            elif action == "escalate":
                exc_service.escalate_ticket(
                    ticket, request.user, rev,
                    request.POST.get("supervisor", ""),
                    request.POST.get("reason", ""),
                )
            elif action in {"approve", "reject"}:
                exc_service.decide_ticket(
                    ticket, request.user, rev,
                    decision=action,
                    note=request.POST.get("note", ""),
                )
            else:
                raise WorkflowError("invalid_fields", 400)
            return redirect("exception-detail", pk=ticket.pk)
        except WorkflowError as err:
            error = ENTERPRISE_ERRORS.get(err.code, str(err.code))
            ticket.refresh_from_db()

    sod_blocked = ticket.requires_segregation and exc_service.actor_prepared_or_modified(ticket, request.user)
    reviewers = list(eligible_reviewers().exclude(pk=ticket.prepared_by_id)[:25])
    discrepancies = list(ticket.reconciliation_case.discrepancies.all()) if ticket.reconciliation_case_id else []
    is_closed = ticket.status in {ExceptionTicket.Status.APPROVED, ExceptionTicket.Status.REJECTED}

    return render(request, "documents/exception_detail.html", {
        "ticket": ticket,
        "comments": list(ticket.comments.all()),
        "discrepancies": discrepancies,
        "reviewers": reviewers,
        "sod_blocked": sod_blocked,
        "is_closed": is_closed,
        "error": error,
    })


@never_cache
@login_required
@require_GET
def api_exceptions(request):
    qs = ExceptionTicket.objects.filter(
        Q(owner=request.user) | Q(assigned_to=request.user) | Q(escalated_to=request.user)
    )[:100]
    return JsonResponse({
        "exceptions": [
            {
                "id": str(t.pk),
                "title": t.title,
                "category": t.category,
                "priority": t.priority,
                "status": t.status,
                "revision": t.revision,
                "requires_segregation": t.requires_segregation,
                "prepared_by": t.prepared_by.get_username(),
                "assigned_to": t.assigned_to.get_username() if t.assigned_to_id else None,
            }
            for t in qs
        ]
    })


# ---------------------------------------------------------------------------
# 3. Vendor Catalog & Tolerance Policies
# ---------------------------------------------------------------------------


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def vendor_list(request):
    error = ""
    notice = ""
    if request.method == "POST":
        form_kind = request.POST.get("form_kind", "vendor")
        if form_kind == "vendor":
            name = (request.POST.get("name") or "").strip()
            norm = normalize_label(name)
            if len(norm) < 2:
                error = _("Enter a valid vendor name.")
            else:
                aliases = [line.strip() for line in (request.POST.get("aliases") or "").splitlines() if line.strip()]
                sku_map = {}
                for line in (request.POST.get("sku_mappings") or "").splitlines():
                    if "=" in line:
                        left, right = line.split("=", 1)
                        if left.strip() and right.strip():
                            sku_map[left.strip()] = right.strip()
                Vendor.objects.update_or_create(
                    owner=request.user,
                    normalized_name=norm,
                    defaults={
                        "name": name[:160],
                        "tax_id": (request.POST.get("tax_id") or "").strip().upper()[:40],
                        "vendor_code": (request.POST.get("vendor_code") or "").strip()[:60],
                        "default_currency": (request.POST.get("default_currency") or "USD").strip().upper()[:3],
                        "aliases": aliases[:20],
                        "sku_mappings": sku_map,
                        "is_active": True,
                    },
                )
                notice = _("Vendor saved to catalog.")
        elif form_kind == "policy":
            pol_name = (request.POST.get("policy_name") or "").strip() or "Custom Policy"
            vendor_id = request.POST.get("policy_vendor") or None
            vendor_obj = Vendor.objects.filter(owner=request.user, pk=vendor_id).first() if vendor_id else None
            doc_type = request.POST.get("policy_doc_type") or ""
            field_key = (request.POST.get("policy_field_key") or "").strip()
            crit_raw = (request.POST.get("critical_fields") or "order_number,supplier,total,tax_id")
            crit_list = [c.strip() for c in crit_raw.split(",") if c.strip()]
            TolerancePolicy.objects.create(
                owner=request.user,
                name=pol_name[:120],
                vendor=vendor_obj,
                document_type=doc_type if doc_type in DocumentType.values else "",
                field_key=field_key[:40],
                price_tolerance_pct=_parse_decimal(request.POST.get("price_tolerance_pct"), Decimal("2.00")),
                price_tolerance_abs=_parse_decimal(request.POST.get("price_tolerance_abs"), Decimal("1.00")),
                qty_tolerance_pct=_parse_decimal(request.POST.get("qty_tolerance_pct"), Decimal("0.00")),
                qty_tolerance_abs=_parse_decimal(request.POST.get("qty_tolerance_abs"), Decimal("0.00")),
                amount_tolerance_abs=_parse_decimal(request.POST.get("amount_tolerance_abs"), Decimal("0.02")),
                min_confidence_auto=_parse_decimal(request.POST.get("min_confidence_auto"), Decimal("0.92")),
                min_confidence_review=_parse_decimal(request.POST.get("min_confidence_review"), Decimal("0.72")),
                critical_fields=crit_list,
                allow_auto_approve=request.POST.get("allow_auto_approve") == "on",
                require_segregation_above=_parse_decimal(request.POST.get("require_segregation_above"), Decimal("1000.00")),
            )
            notice = _("Business tolerance policy created.")

    vendors = list(Vendor.objects.filter(owner=request.user).annotate(doc_count=Count("documents")))
    policies = list(TolerancePolicy.objects.filter(owner=request.user).select_related("vendor"))
    return render(request, "documents/vendor_list.html", {
        "vendors": vendors,
        "policies": policies,
        "doc_types": DocumentType.choices,
        "error": error,
        "notice": notice,
    })


# ---------------------------------------------------------------------------
# 4. Enterprise Integrations & Native Excel Export
# ---------------------------------------------------------------------------


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def integration_list(request):
    error = ""
    notice = ""
    preview_payload = None
    permission_report = None

    if request.method == "POST":
        action = request.POST.get("action", "create")
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            adapter = request.POST.get("adapter_type", IntegrationConnection.AdapterType.REST_API)
            endpoint = (request.POST.get("endpoint_url") or "").strip()
            auth_type = request.POST.get("auth_type", IntegrationConnection.AuthType.NONE)
            auth_cfg = {}
            for key in ("token", "username", "password", "api_key", "api_secret", "header_name", "hmac_secret", "database"):
                val = (request.POST.get(f"auth_{key}") or "").strip()
                if val:
                    auth_cfg[key] = val
            mapping = _parse_json_dict(request.POST.get("field_mapping"))
            if not name:
                error = _("Enter a connection name.")
            else:
                try:
                    if adapter != IntegrationConnection.AdapterType.CSV_EXCEL:
                        int_service.validate_endpoint_url(endpoint)
                    IntegrationConnection.objects.update_or_create(
                        owner=request.user,
                        name=name[:120],
                        defaults={
                            "adapter_type": adapter,
                            "endpoint_url": endpoint[:500],
                            "auth_type": auth_type,
                            "auth_config": auth_cfg,
                            "field_mapping": mapping,
                            "is_active": True,
                        },
                    )
                    notice = _("Integration connection saved.")
                except ValueError as exc:
                    error = str(exc)
        elif action == "test":
            conn = get_object_or_404(IntegrationConnection, pk=request.POST.get("connection_id"), owner=request.user)
            res = int_service.test_connection(conn)
            notice = res["message"] if res["ok"] else ""
            error = "" if res["ok"] else res["message"]
        elif action == "inspect_permissions":
            conn = get_object_or_404(IntegrationConnection, pk=request.POST.get("connection_id"), owner=request.user)
            res = int_service.inspect_permissions(conn)
            permission_report = json.dumps(res, indent=2, ensure_ascii=False)
            notice = res["message"] if res["ok"] else ""
            error = "" if res["ok"] else res["message"]
        elif action in {"dry_run", "push"}:
            conn = get_object_or_404(IntegrationConnection, pk=request.POST.get("connection_id"), owner=request.user)
            doc_id = request.POST.get("document_id")
            doc = Document.objects.filter(owner=request.user, pk=doc_id).first() if doc_id else Document.objects.filter(owner=request.user).first()
            if doc is None:
                error = _("Upload or load at least one document before running a sync.")
            elif action == "dry_run":
                log = int_service.preview_sync(conn, request.user, document=doc)
                preview_payload = json.dumps(log.request_payload, indent=2, ensure_ascii=False)
                notice = _("Dry-run payload preview generated.")
            else:
                log, dedup = int_service.push_sync(conn, request.user, document=doc)
                if dedup:
                    notice = _("Duplicate sync prevented by idempotency key (already synced).")
                elif log.status == IntegrationSyncLog.Status.SUCCESS:
                    notice = _("Sync succeeded.")
                else:
                    error = log.error_message or _("Sync failed.")
        elif action == "retry":
            log_obj = get_object_or_404(IntegrationSyncLog, pk=request.POST.get("log_id"), owner=request.user)
            updated = int_service.retry_sync_log(log_obj, request.user)
            if updated.status == IntegrationSyncLog.Status.SUCCESS:
                notice = _("Retry succeeded.")
            else:
                error = updated.error_message or _("Retry failed.")

    connections = list(IntegrationConnection.objects.filter(owner=request.user))
    for c in connections:
        c.masked_auth = int_service.mask_auth_config(c.auth_config)
    logs = list(IntegrationSyncLog.objects.filter(owner=request.user).select_related("connection", "document")[:40])
    docs = list(Document.objects.filter(owner=request.user).order_by("-created_at")[:50])

    return render(request, "documents/integration_list.html", {
        "connections": connections,
        "logs": logs,
        "docs": docs,
        "adapter_types": IntegrationConnection.AdapterType.choices,
        "auth_types": IntegrationConnection.AuthType.choices,
        "preview_payload": preview_payload,
        "permission_report": permission_report,
        "error": error,
        "notice": notice,
    })


@never_cache
@login_required
@require_GET
def export_xlsx(request):
    docs = list(Document.objects.filter(owner=request.user).order_by("-created_at")[:200])
    cases = list(ReconciliationCase.objects.filter(owner=request.user).order_by("-created_at")[:100])
    content = int_service.export_documents_xlsx(docs, cases)
    response = HttpResponse(
        content,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="docops-procurement-export.xlsx"'
    return response


# ---------------------------------------------------------------------------
# 5. Analytics, Calibration & Persistent Job Queue Monitor
# ---------------------------------------------------------------------------


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def analytics_dashboard(request):
    notice = ""
    error = ""
    if request.method == "POST":
        job_action = request.POST.get("job_action", "")
        if job_action == "recover_stale":
            recovered = job_queue.recover_stale_jobs(stale_after_seconds=60)
            notice = _("Recovered stale jobs.") if recovered else _("No stale jobs found.")
        elif job_action == "drain":
            stats = job_queue.drain_pending_jobs(owner=request.user, limit=50)
            notice = f"Processed {stats['processed']} jobs (completed={stats['completed']}, failed={stats['failed']})."
        elif job_action in {"cancel", "retry"}:
            job = get_object_or_404(ProcessingJob, pk=request.POST.get("job_id"), owner=request.user)
            try:
                if job_action == "cancel":
                    job_queue.cancel_job(job, request.user)
                    notice = _("Job cancelled.")
                else:
                    job_queue.retry_job(job, request.user)
                    job_queue.execute_job(job.pk)
                    notice = _("Job retried.")
            except WorkflowError as err:
                error = ENTERPRISE_ERRORS.get(err.code, str(err.code))

    docs = list(Document.objects.filter(owner=request.user))
    total_docs = len(docs)
    auto_docs = sum(1 for d in docs if d.risk_decision == Document.RiskDecision.AUTO_APPROVED)
    review_docs = sum(1 for d in docs if d.risk_decision == Document.RiskDecision.HUMAN_REVIEW or d.status == Document.Status.REVIEW)
    unknown_fmt_docs = sum(1 for d in docs if (d.confidence_summary or {}).get("unknown_format"))
    by_type = {}
    for code, label in DocumentType.choices:
        count = sum(1 for d in docs if d.document_type == code)
        if count:
            by_type[str(label)] = count

    cases = list(ReconciliationCase.objects.filter(owner=request.user))
    matched_cases = sum(1 for c in cases if c.status in {ReconciliationCase.Status.MATCHED, ReconciliationCase.Status.APPROVED})
    match_rate = round(matched_cases / len(cases) * 100, 1) if cases else 0.0
    auto_rate = round(auto_docs / total_docs * 100, 1) if total_docs else 0.0
    review_rate = round(review_docs / total_docs * 100, 1) if total_docs else 0.0

    calibration = compute_calibration_report(request.user)
    reliability_points = []
    for b in calibration.get("calibration_bins") or []:
        x = round(36 + float(b["avg_confidence"]) * 244, 1)
        y = round(176 - float(b["empirical_accuracy"]) * 156, 1)
        reliability_points.append({**b, "x": x, "y": y})
    jobs = list(ProcessingJob.objects.filter(owner=request.user).select_related("document", "batch")[:40])

    if request.GET.get("format") == "json":
        return JsonResponse({
            "total_documents": total_docs,
            "auto_approval_rate_pct": auto_rate,
            "human_review_rate_pct": review_rate,
            "unknown_format_count": unknown_fmt_docs,
            "reconciliation_cases": len(cases),
            "reconciliation_match_rate_pct": match_rate,
            "documents_by_type": by_type,
            "calibration": calibration,
        })

    return render(request, "documents/analytics_dashboard.html", {
        "total_docs": total_docs,
        "auto_rate": auto_rate,
        "review_rate": review_rate,
        "unknown_fmt_docs": unknown_fmt_docs,
        "match_rate": match_rate,
        "cases_total": len(cases),
        "by_type": by_type,
        "calibration": calibration,
        "reliability_points": reliability_points,
        "jobs": jobs,
        "notice": notice,
        "error": error,
    })


# ---------------------------------------------------------------------------
# 6. Guided Setup Wizard, Roles & 1-Click Demo Onboarding
# ---------------------------------------------------------------------------


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def setup_wizard(request):
    setup, _ = OrganizationSetup.objects.get_or_create(owner=request.user)
    notice = ""
    error = ""
    can_manage_roles = (request.user.get_username() != DEMO_USERNAME) and (
        request.user.is_staff or request.user.is_superuser or User.objects.count() <= 10
    )

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "save_org":
            setup.company_name = (request.POST.get("company_name") or "Acme Procurement").strip()[:160]
            setup.base_currency = (request.POST.get("base_currency") or "USD").strip().upper()[:3]
            setup.jurisdiction = (request.POST.get("jurisdiction") or "MX").strip().upper()[:8]
            setup.wizard_step = max(setup.wizard_step, 2)
            setup.save()
            notice = _("Organization profile saved.")
        elif action == "install_templates":
            created = ensure_procurement_templates(request.user)
            setup.wizard_step = max(setup.wizard_step, 3)
            setup.save(update_fields=["wizard_step", "updated_at"])
            notice = f"Procurement templates ready ({len(created)})."
        elif action == "toggle_reviewer":
            if not can_manage_roles:
                error = _("Role management is disabled for demo or restricted accounts.")
            else:
                target = User.objects.filter(pk=request.POST.get("user_id"), is_active=True).first()
                if target is None or target.get_username() == DEMO_USERNAME:
                    error = _("Selected user cannot be modified.")
                else:
                    group, _ = Group.objects.get_or_create(name=REVIEWER_GROUP)
                    if target.groups.filter(pk=group.pk).exists():
                        target.groups.remove(group)
                        notice = _("Reviewer role removed.")
                    else:
                        target.groups.add(group)
                        notice = _("Reviewer role granted.")
        elif action == "load_demo":
            result = load_enterprise_demo_dataset(request.user)
            setup.refresh_from_db()
            setup.wizard_step = 4
            setup.wizard_completed = True
            setup.save(update_fields=["wizard_step", "wizard_completed", "updated_at"])
            notice = f"Loaded {len(result['documents'])} procurement documents and {len(result['cases'])} reconciliation cases."

    users = list(User.objects.filter(is_active=True).prefetch_related("groups").order_by("username")[:25]) if can_manage_roles else []
    reviewer_ids = set(eligible_reviewers().values_list("pk", flat=True))
    return render(request, "documents/setup_wizard.html", {
        "setup": setup,
        "can_manage_roles": can_manage_roles,
        "users": users,
        "reviewer_ids": reviewer_ids,
        "vendor_count": Vendor.objects.filter(owner=request.user).count(),
        "policy_count": TolerancePolicy.objects.filter(owner=request.user).count(),
        "doc_count": Document.objects.filter(owner=request.user).count(),
        "case_count": ReconciliationCase.objects.filter(owner=request.user).count(),
        "notice": notice,
        "error": error,
    })
