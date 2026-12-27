"""Exception workbench and approval service with Segregation of Duties (SoD) and optimistic locking."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .calibration import resolve_policy
from .models import (
    AuditEvent,
    Document,
    ExceptionComment,
    ExceptionTicket,
    ReconciliationCase,
)
from .reviewers import eligible_reviewers, is_reviewer
from .services import WorkflowError

User = get_user_model()


def _priority_from_discrepancies(case: ReconciliationCase) -> str:
    severities = set(case.discrepancies.values_list("severity", flat=True))
    if "critical" in severities or case.status == ReconciliationCase.Status.DUPLICATE:
        return ExceptionTicket.Priority.CRITICAL
    if "high" in severities:
        return ExceptionTicket.Priority.HIGH
    if "medium" in severities:
        return ExceptionTicket.Priority.MEDIUM
    return ExceptionTicket.Priority.LOW


def _requires_segregation(owner, *, vendor=None, total_amount: Decimal | None = None, category: str = "") -> bool:
    if category in {ExceptionTicket.Category.DUPLICATE, ExceptionTicket.Category.FISCAL}:
        return True
    pol = resolve_policy(owner, vendor=vendor)
    if pol is None:
        return True
    if total_amount is None:
        return True
    return total_amount >= pol.require_segregation_above


def open_reconciliation_exception(case: ReconciliationCase, actor) -> ExceptionTicket:
    """Create or update an exception ticket for a reconciliation case with discrepancies."""
    existing = ExceptionTicket.objects.filter(
        reconciliation_case=case,
        status__in=(ExceptionTicket.Status.OPEN, ExceptionTicket.Status.IN_REVIEW, ExceptionTicket.Status.ESCALATED),
    ).first()
    if existing is not None:
        return existing

    discrepancies = list(case.discrepancies.all())
    category = (
        ExceptionTicket.Category.DUPLICATE
        if any(d.code == "duplicate_invoice" for d in discrepancies)
        else ExceptionTicket.Category.RECONCILIATION
    )
    priority = _priority_from_discrepancies(case)
    try:
        inv_total = Decimal(str((case.summary or {}).get("invoice_total") or "0"))
    except InvalidOperation:
        inv_total = Decimal("0")

    requires_sod = _requires_segregation(case.owner, vendor=case.vendor, total_amount=inv_total, category=category)
    top_codes = ", ".join(sorted({d.code for d in discrepancies})[:4]) or case.status
    title = f"Reconciliation {case.get_status_display()}: {top_codes}"[:200]
    description = "\n".join(f"- [{d.severity.upper()}] {d.explanation}" for d in discrepancies[:8])

    ticket = ExceptionTicket.objects.create(
        owner=case.owner,
        reconciliation_case=case,
        document=case.invoices.first() or case.purchase_orders.first(),
        category=category,
        priority=priority,
        status=ExceptionTicket.Status.OPEN,
        prepared_by=actor,
        requires_segregation=requires_sod,
        title=title,
        description=description,
        evidence={
            "match_type": case.match_type,
            "summary": case.summary,
            "discrepancy_codes": [d.code for d in discrepancies],
        },
    )
    ExceptionComment.objects.create(
        ticket=ticket,
        author=actor,
        event_type="opened",
        body=f"Opened automatically from reconciliation case ({len(discrepancies)} findings).",
    )
    return ticket


def open_document_exception(
    document: Document,
    actor,
    *,
    category: str = ExceptionTicket.Category.EXTRACTION,
    priority: str = ExceptionTicket.Priority.HIGH,
    title: str = "",
    description: str = "",
    evidence: dict[str, Any] | None = None,
) -> ExceptionTicket:
    """Open an exception ticket linked to a single document (extraction, fiscal, or policy)."""
    try:
        total_amt = Decimal(str((document.values or {}).get("total") or "0"))
    except InvalidOperation:
        total_amt = None
    requires_sod = _requires_segregation(document.owner, vendor=document.vendor, total_amount=total_amt, category=category)
    ticket = ExceptionTicket.objects.create(
        owner=document.owner,
        document=document,
        category=category,
        priority=priority,
        status=ExceptionTicket.Status.OPEN,
        prepared_by=actor,
        requires_segregation=requires_sod,
        title=(title or f"Document exception: {document.source_name}")[:200],
        description=description,
        evidence=evidence or {"issues": document.issues},
    )
    ExceptionComment.objects.create(
        ticket=ticket,
        author=actor,
        event_type="opened",
        body=description or "Exception ticket opened for review.",
    )
    return ticket


def can_view_ticket(ticket: ExceptionTicket, user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return (
        ticket.owner_id == user.pk
        or ticket.assigned_to_id == user.pk
        or ticket.escalated_to_id == user.pk
        or (is_reviewer(user) and ticket.status in {
            ExceptionTicket.Status.OPEN,
            ExceptionTicket.Status.IN_REVIEW,
            ExceptionTicket.Status.ESCALATED,
        })
    )


def actor_prepared_or_modified(ticket: ExceptionTicket, actor) -> bool:
    """Return True if actor prepared, uploaded, or modified the underlying document(s)."""
    if ticket.prepared_by_id == actor.pk:
        return True
    docs = []
    if ticket.document_id:
        docs.append(ticket.document)
    if ticket.reconciliation_case_id:
        case = ticket.reconciliation_case
        docs.extend(case.purchase_orders.all())
        docs.extend(case.invoices.all())
        docs.extend(case.receipts.all())
    doc_ids = {d.pk for d in docs}
    if not doc_ids:
        return False
    return AuditEvent.objects.filter(
        document_id__in=doc_ids,
        actor=actor,
        action__in=("uploaded", "corrected"),
    ).exists()


def _lock_ticket(ticket_id, revision: int) -> ExceptionTicket:
    ticket = ExceptionTicket.objects.select_for_update().get(pk=ticket_id)
    if type(revision) is not int or ticket.revision != revision:
        raise WorkflowError("stale_revision", 409)
    return ticket


@transaction.atomic
def assign_ticket(ticket: ExceptionTicket, actor, revision: int, username: str) -> ExceptionTicket:
    locked = _lock_ticket(ticket.pk, revision)
    if not can_view_ticket(locked, actor):
        raise WorkflowError("not_found", 404)
    if locked.status in {ExceptionTicket.Status.APPROVED, ExceptionTicket.Status.REJECTED}:
        raise WorkflowError("invalid_document_state", 409)

    target = eligible_reviewers().filter(username=(username or "").strip()).first()
    if target is None:
        target = User.objects.filter(is_active=True, username=(username or "").strip()).first()
    if target is None:
        raise WorkflowError("invalid_reviewer", 400)
    if locked.requires_segregation and target.pk == locked.prepared_by_id:
        raise WorkflowError("segregation_of_duties_violation", 403)

    locked.assigned_to = target
    locked.status = ExceptionTicket.Status.IN_REVIEW
    locked.revision += 1
    locked.save(update_fields=["assigned_to", "status", "revision", "updated_at"])
    ExceptionComment.objects.create(
        ticket=locked,
        author=actor,
        event_type="assign",
        body=f"Assigned to {target.get_username()}.",
    )
    return locked


@transaction.atomic
def add_comment(ticket: ExceptionTicket, actor, body: str) -> ExceptionComment:
    if not can_view_ticket(ticket, actor):
        raise WorkflowError("not_found", 404)
    cleaned = (body or "").strip()
    if not 2 <= len(cleaned) <= 2000:
        raise WorkflowError("review_reason_required", 400)
    return ExceptionComment.objects.create(
        ticket=ticket,
        author=actor,
        event_type="comment",
        body=cleaned,
    )


@transaction.atomic
def escalate_ticket(
    ticket: ExceptionTicket,
    actor,
    revision: int,
    supervisor_username: str,
    reason: str,
) -> ExceptionTicket:
    locked = _lock_ticket(ticket.pk, revision)
    if not can_view_ticket(locked, actor):
        raise WorkflowError("not_found", 404)
    if locked.status in {ExceptionTicket.Status.APPROVED, ExceptionTicket.Status.REJECTED}:
        raise WorkflowError("invalid_document_state", 409)
    cleaned_reason = (reason or "").strip()
    if not 3 <= len(cleaned_reason) <= 400:
        raise WorkflowError("review_reason_required", 400)
    supervisor = User.objects.filter(is_active=True, username=(supervisor_username or "").strip()).first()
    if supervisor is None or supervisor.pk == actor.pk:
        raise WorkflowError("invalid_reviewer", 400)

    locked.escalated_to = supervisor
    locked.assigned_to = supervisor
    locked.status = ExceptionTicket.Status.ESCALATED
    locked.priority = ExceptionTicket.Priority.CRITICAL
    locked.revision += 1
    locked.save(update_fields=["escalated_to", "assigned_to", "status", "priority", "revision", "updated_at"])
    ExceptionComment.objects.create(
        ticket=locked,
        author=actor,
        event_type="escalate",
        body=f"Escalated to {supervisor.get_username()}: {cleaned_reason}",
    )
    return locked


@transaction.atomic
def decide_ticket(
    ticket: ExceptionTicket,
    actor,
    revision: int,
    *,
    decision: str,
    note: str,
) -> ExceptionTicket:
    """Approve or reject an exception ticket with strict Segregation of Duties & revision lock."""
    locked = _lock_ticket(ticket.pk, revision)
    if not can_view_ticket(locked, actor):
        raise WorkflowError("not_found", 404)
    if locked.status in {ExceptionTicket.Status.APPROVED, ExceptionTicket.Status.REJECTED}:
        raise WorkflowError("invalid_document_state", 409)
    if decision not in {"approve", "reject"}:
        raise WorkflowError("invalid_fields", 400)

    cleaned_note = (note or "").strip()
    if not 3 <= len(cleaned_note) <= 400:
        raise WorkflowError("review_reason_required", 400)

    # Enforce Segregation of Duties on approvals for restricted policies.
    if decision == "approve" and locked.requires_segregation and actor_prepared_or_modified(locked, actor):
        raise WorkflowError("segregation_of_duties_violation", 403)

    now = timezone.now()
    locked.status = (
        ExceptionTicket.Status.APPROVED if decision == "approve" else ExceptionTicket.Status.REJECTED
    )
    locked.decided_by = actor
    locked.decided_at = now
    locked.resolution_note = cleaned_note
    locked.revision += 1
    locked.save(update_fields=["status", "decided_by", "decided_at", "resolution_note", "revision", "updated_at"])

    if locked.reconciliation_case_id:
        case = ReconciliationCase.objects.select_for_update().get(pk=locked.reconciliation_case_id)
        if decision == "approve":
            case.status = ReconciliationCase.Status.APPROVED
            case.approved_by = actor
            case.approved_at = now
            case.discrepancies.update(resolved=True)
        else:
            case.status = ReconciliationCase.Status.REJECTED
        case.revision += 1
        case.save(update_fields=["status", "approved_by", "approved_at", "revision", "updated_at"])

    ExceptionComment.objects.create(
        ticket=locked,
        author=actor,
        event_type=decision,
        body=cleaned_note,
    )
    if locked.document_id:
        AuditEvent.objects.create(
            document=locked.document,
            actor=actor,
            action=f"exception_{decision}d",
            details={"ticket_id": str(locked.pk), "note": cleaned_note},
        )
    return locked
