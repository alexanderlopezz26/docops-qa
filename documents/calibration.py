"""Calibrated per-field confidence scoring, unknown-format detection, and risk routing.

Replaces arbitrary global confidence thresholds with field- and document-type-aware
calibrated probabilities, mandatory review for critical fields, empirical accuracy
tracking (ECE & false-accept rate), and auditable auto/review/reject policies.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from .domain import CENT, schema_fields
from .models import Document, DocumentType, FieldCalibrationMetric, TolerancePolicy, Vendor

# Field-specific default calibrated thresholds: (auto_threshold, review_threshold, is_critical)
DEFAULT_FIELD_PROFILES: dict[str, tuple[float, float, bool]] = {
    "total": (0.96, 0.80, True),
    "subtotal": (0.95, 0.78, True),
    "tax": (0.93, 0.75, False),
    "order_number": (0.94, 0.75, True),
    "invoice_number": (0.95, 0.78, True),
    "receipt_number": (0.93, 0.75, True),
    "credit_note_number": (0.94, 0.75, True),
    "delivery_note_number": (0.92, 0.72, False),
    "supplier": (0.90, 0.72, True),
    "tax_id": (0.95, 0.80, True),
    "issue_date": (0.92, 0.72, False),
    "currency": (0.92, 0.70, False),
}

# Document-type threshold adjustments (stricter for financial/fiscal settlement documents).
DOC_TYPE_ADJUSTMENTS: dict[str, float] = {
    DocumentType.SUPPLIER_INVOICE: 0.01,
    DocumentType.CREDIT_NOTE: 0.01,
    DocumentType.CFDI_XML: 0.00,
    DocumentType.PURCHASE_ORDER: 0.00,
    DocumentType.GOODS_RECEIPT: -0.01,
    DocumentType.DELIVERY_NOTE: -0.02,
    DocumentType.ACCOUNT_STATEMENT: 0.01,
}

HARD_REJECTION_CODES = frozenset({
    "invalid_pdf",
    "encrypted_pdf",
    "xml_xxe_rejected",
    "xml_malformed",
    "not_cfdi_comprobante",
    "xml_size_limit",
    "file_too_large",
    "page_limit",
    "dimension_limit",
})


def _calibrate_raw_ocr(raw_conf: float) -> float:
    """Piecewise empirical calibration mapping raw Tesseract/RapidOCR 0-100 score to [0.15, 0.94].

    Raw OCR word confidences are historically overconfident on scanned B2B documents;
    this monotonic mapping prevents naive 1:1 interpretation as calibrated probability.
    """
    score = max(0.0, min(100.0, float(raw_conf)))
    if score >= 95.0:
        return 0.90 + (score - 95.0) * 0.008  # 0.90 .. 0.94
    if score >= 85.0:
        return 0.82 + (score - 85.0) * 0.008  # 0.82 .. 0.90
    if score >= 70.0:
        return 0.68 + (score - 70.0) * 0.0093  # 0.68 .. 0.82
    if score >= 55.0:
        return 0.52 + (score - 55.0) * 0.0106  # 0.52 .. 0.68
    return max(0.15, 0.15 + (score / 55.0) * 0.37)


def resolve_policy(
    owner,
    *,
    vendor: Vendor | None = None,
    document_type: str = "",
    field_key: str = "",
) -> TolerancePolicy | None:
    """Resolve most specific active TolerancePolicy: field > doc_type > vendor > company default."""
    if owner is None:
        return None
    policies = list(TolerancePolicy.objects.filter(owner=owner, is_active=True).select_related("vendor"))
    if not policies:
        return None

    best = None
    best_rank = -1
    for pol in policies:
        if pol.vendor_id and (vendor is None or pol.vendor_id != vendor.pk):
            continue
        if pol.document_type and pol.document_type != document_type:
            continue
        if pol.field_key and pol.field_key != field_key:
            continue
        rank = (
            (8 if pol.field_key else 0)
            + (4 if pol.document_type else 0)
            + (2 if pol.vendor_id else 0)
            + 1
        )
        if rank > best_rank:
            best_rank = rank
            best = pol
    return best


def fit_empirical_calibrator(observations: list[dict[str, Any]], *, bins: int = 10) -> dict[str, Any]:
    """Fit a Laplace-smoothed reliability lookup table on a dedicated calibration split.

    Each observation requires {'predicted': float in [0, 1], 'was_correct': bool}.
    Must be fitted strictly on a calibration split disjoint from evaluation/test documents
    to prevent data leakage.
    """
    bucket_hits: dict[int, int] = defaultdict(int)
    bucket_totals: dict[int, int] = defaultdict(int)
    for row in observations:
        p = max(0.0, min(0.9999, float(row.get("predicted", 0.0))))
        idx = min(bins - 1, int(p * bins))
        bucket_totals[idx] += 1
        if row.get("was_correct"):
            bucket_hits[idx] += 1

    table: dict[int, float] = {}
    for idx in range(bins):
        n = bucket_totals[idx]
        if n > 0:
            # Laplace smoothing toward bin midpoint prevents extreme 0.0/1.0 probabilities on tiny bins.
            midpoint = (idx + 0.5) / bins
            table[idx] = round((bucket_hits[idx] + midpoint * 2.0) / (n + 2.0), 4)
    return {
        "bins": bins,
        "sample_size": len(observations),
        "table": table,
    }


def apply_empirical_calibrator(raw_score: float, calibrator: dict[str, Any] | None) -> tuple[float, bool]:
    """Apply a fitted empirical calibrator if the bin has observations. Returns (score, is_empirical)."""
    if not calibrator or not calibrator.get("table"):
        return round(max(0.0, min(0.995, float(raw_score))), 4), False
    bins = int(calibrator.get("bins") or 10)
    idx = min(bins - 1, int(max(0.0, min(0.9999, float(raw_score))) * bins))
    table = calibrator["table"]
    if idx in table:
        return float(table[idx]), True
    return round(max(0.0, min(0.995, float(raw_score))), 4), False


def _historical_precision(owner, vendor: Vendor | None, document_type: str, field_key: str) -> tuple[float | None, int]:
    """Return empirical precision and sample count from past human-verified metrics."""
    if owner is None:
        return None, 0
    qs = FieldCalibrationMetric.objects.filter(
        owner=owner, document_type=document_type, field_key=field_key,
    )
    if vendor is not None:
        vendor_qs = qs.filter(vendor=vendor)
        v_total = vendor_qs.count()
        if v_total >= 5:
            v_ok = vendor_qs.filter(was_correct=True).count()
            return v_ok / v_total, v_total
    total = qs.count()
    if total < 5:
        return None, total
    ok = qs.filter(was_correct=True).count()
    return ok / total, total


def calibrate_extraction(
    *,
    values: dict[str, Any],
    evidence: dict[str, list[dict[str, Any]]],
    issues: list[dict[str, Any]],
    document_type: str = DocumentType.PURCHASE_ORDER,
    schema: dict[str, Any] | None = None,
    vendor: Vendor | None = None,
    owner=None,
    error_code: str = "",
    empirical_calibrator: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute per-field calibrated confidence, unknown-format flag, and risk policy decision."""
    fields = schema_fields(schema)
    field_keys = [f["key"] for f in fields]
    required_keys = [f["key"] for f in fields if f.get("required", True)]
    doc_adj = DOC_TYPE_ADJUSTMENTS.get(document_type, 0.0)

    # Check if monetary arithmetic corroborates subtotal/tax/total.
    math_corroborated = False
    try:
        if all(values.get(k) for k in ("subtotal", "tax", "total")):
            if abs(Decimal(values["subtotal"]) + Decimal(values["tax"]) - Decimal(values["total"])) <= CENT:
                math_corroborated = True
    except (InvalidOperation, TypeError):
        math_corroborated = False

    issues_by_field: dict[str, list[str]] = defaultdict(list)
    for item in issues or []:
        issues_by_field[item.get("field") or ""].append(item.get("code") or "")

    base_policy = resolve_policy(owner, vendor=vendor, document_type=document_type)
    policy_critical = set(base_policy.critical_fields) if (base_policy and base_policy.critical_fields) else set()

    per_field: dict[str, dict[str, Any]] = {}
    critical_review_fields: list[str] = []
    below_threshold_fields: list[str] = []

    for key in field_keys:
        val = values.get(key)
        matches = [m for m in (evidence or {}).get(key, ()) if m.get("value") == val] if val else []
        f_policy = resolve_policy(owner, vendor=vendor, document_type=document_type, field_key=key) or base_policy
        def_auto, def_rev, def_crit = DEFAULT_FIELD_PROFILES.get(key, (0.90, 0.70, False))

        auto_thr = float(f_policy.min_confidence_auto) if (f_policy and f_policy.field_key == key) else min(0.99, max(0.50, def_auto + doc_adj))
        rev_thr = float(f_policy.min_confidence_review) if (f_policy and f_policy.field_key == key) else min(0.95, max(0.40, def_rev + doc_adj))
        if f_policy and not f_policy.field_key:
            auto_thr = max(auto_thr, float(f_policy.min_confidence_auto))
            rev_thr = max(rev_thr, float(f_policy.min_confidence_review))
        is_critical = def_crit or (key in policy_critical)

        is_empirical = False
        empirical_samples = 0
        if not val:
            score = 0.0
            raw_ocr = None
            method = "missing"
        else:
            raw_ocr = None
            best_score = 0.75
            method = "native"
            for m in matches:
                m_method = str(m.get("method") or "native")
                if m_method == "xml_cfdi40":
                    cand = 0.99
                elif m_method == "native" and m.get("confidence") is None:
                    cand = 0.96
                elif m.get("confidence") is not None:
                    raw_ocr = float(m["confidence"]) if raw_ocr is None else max(raw_ocr, float(m["confidence"]))
                    cand = _calibrate_raw_ocr(float(m["confidence"]))
                else:
                    cand = 0.85
                if m.get("layout") == "stacked":
                    cand -= 0.08
                if m.get("rotation_degrees"):
                    cand -= 0.03
                if cand > best_score:
                    best_score = cand
                    method = m_method

            if len(matches) >= 2:
                best_score += 0.02
            if math_corroborated and key in {"subtotal", "tax", "total"}:
                best_score += 0.03
            if vendor is not None and key in {"supplier", "tax_id"}:
                best_score += 0.03

            emp_prec, emp_n = _historical_precision(owner, vendor, document_type, key)
            empirical_samples = emp_n
            if emp_prec is not None and emp_n >= 5:
                weight = min(0.35, emp_n / 40.0)
                best_score = (1.0 - weight) * best_score + weight * emp_prec
                is_empirical = True
            elif empirical_calibrator:
                best_score, is_empirical = apply_empirical_calibrator(best_score, empirical_calibrator)
                empirical_samples = int(empirical_calibrator.get("sample_size") or 0)

            field_codes = issues_by_field.get(key, [])
            if any(c in {"ambiguous", "invalid", "inconsistent_total", "inconsistent_subtotal_lines"} for c in field_codes):
                best_score = min(best_score, 0.45)
            elif any(c in {"low_ocr_confidence", "confirm_stacked_value", "ambiguous_date"} for c in field_codes):
                best_score = min(best_score, max(0.50, rev_thr - 0.05))

            score = round(max(0.0, min(0.995, best_score)), 4)

        needs_review = False
        if val and score < auto_thr:
            needs_review = True
            below_threshold_fields.append(key)
        if is_critical and (not val or score < auto_thr):
            needs_review = True
            critical_review_fields.append(key)

        per_field[key] = {
            "calibrated_confidence": score,
            "calibration_basis": "empirical" if is_empirical else "heuristic_estimate",
            "empirical_samples": empirical_samples,
            "raw_ocr_confidence": raw_ocr,
            "method": method,
            "auto_threshold": round(auto_thr, 3),
            "review_threshold": round(rev_thr, 3),
            "is_critical": is_critical,
            "needs_review": needs_review,
        }

    # Unknown format detection: low coverage of required fields without a hard PDF crash.
    matched_required = sum(1 for k in required_keys if values.get(k))
    coverage = round(matched_required / len(required_keys), 4) if required_keys else 1.0
    unknown_format = (not error_code) and (
        (len(required_keys) >= 3 and coverage < 0.60)
        or (len(values) <= 1 and len(required_keys) >= 3)
    )

    populated_scores = [info["calibrated_confidence"] for k, info in per_field.items() if values.get(k)]
    overall_conf = round(sum(populated_scores) / len(populated_scores), 4) if populated_scores else 0.0
    any_empirical = any(info.get("calibration_basis") == "empirical" for info in per_field.values())

    # Risk-based routing decision: auto_approved | human_review | rejected
    reasons: list[str] = []
    if error_code in HARD_REJECTION_CODES:
        decision = Document.RiskDecision.REJECTED
        reasons.append(f"hard_error:{error_code}")
    else:
        if error_code:
            reasons.append(f"processing_error:{error_code}")
        if unknown_format:
            reasons.append("unknown_document_format")
        if issues:
            reasons.append(f"validation_issues:{len(issues)}")
        if critical_review_fields:
            reasons.append(f"critical_fields_review:{','.join(sorted(set(critical_review_fields)))}")
        if below_threshold_fields:
            reasons.append(f"below_calibrated_threshold:{','.join(sorted(set(below_threshold_fields)))}")

        # Check high-value / segregation threshold and explicit auto-approve policy opt-in.
        allow_auto = bool(base_policy and base_policy.allow_auto_approve)
        total_val = None
        if values.get("total"):
            try:
                total_val = Decimal(values["total"])
            except (InvalidOperation, TypeError):
                total_val = None
        if base_policy and total_val is not None and total_val > base_policy.require_segregation_above:
            reasons.append("exceeds_auto_approval_amount_limit")

        if owner is not None and Vendor.objects.filter(owner=owner, is_active=True).exists() and vendor is None:
            reasons.append("unknown_vendor")

        if not allow_auto:
            reasons.append("auto_approval_disabled_by_policy")

        if not reasons and allow_auto:
            decision = Document.RiskDecision.AUTO_APPROVED
        else:
            decision = Document.RiskDecision.HUMAN_REVIEW

    return {
        "overall_confidence": overall_conf,
        "calibration_basis": "empirical" if any_empirical else "heuristic_estimate",
        "required_coverage": coverage,
        "unknown_format": unknown_format,
        "risk_decision": decision,
        "policy_reasons": reasons,
        "per_field": per_field,
    }


def record_field_outcomes(document: Document, final_values: dict[str, Any], *, was_auto_accepted: bool = False) -> int:
    """Record calibrated confidence vs ground-truth human/approved outcomes for quality reporting."""
    latest_run = document.runs.first()
    if latest_run is None:
        return 0
    extracted_vals = latest_run.values or {}
    per_field = (document.confidence_summary or {}).get("per_field") or {}
    rows = []
    for key, info in per_field.items():
        if key not in extracted_vals and key not in final_values:
            continue
        predicted = extracted_vals.get(key)
        actual = final_values.get(key)
        rows.append(FieldCalibrationMetric(
            owner=document.owner,
            document=document,
            vendor=document.vendor,
            document_type=document.document_type,
            field_key=key,
            predicted_confidence=float(info.get("calibrated_confidence", 0.0)),
            raw_ocr_confidence=info.get("raw_ocr_confidence"),
            was_correct=(predicted == actual and actual is not None),
            was_auto_accepted=was_auto_accepted,
        ))
    if rows:
        FieldCalibrationMetric.objects.bulk_create(rows)
    return len(rows)


def compute_calibration_report(owner) -> dict[str, Any]:
    """Compute per-field, per-vendor, ECE, and false-accept rate analytics for an owner."""
    metrics = list(
        FieldCalibrationMetric.objects.filter(owner=owner).select_related("vendor")
    )
    if not metrics:
        return {
            "total_observations": 0,
            "overall_accuracy": None,
            "false_accept_rate": None,
            "expected_calibration_error": None,
            "brier_score": None,
            "calibration_basis": "uncalibrated_no_data",
            "by_field": {},
            "by_vendor": {},
            "calibration_bins": [],
        }

    total = len(metrics)
    correct = sum(1 for m in metrics if m.was_correct)
    auto_rows = [m for m in metrics if m.was_auto_accepted]
    false_accepts = sum(1 for m in auto_rows if not m.was_correct)
    brier_sum = sum((float(m.predicted_confidence) - (1.0 if m.was_correct else 0.0)) ** 2 for m in metrics)

    by_field_raw: dict[str, list[FieldCalibrationMetric]] = defaultdict(list)
    by_vendor_raw: dict[str, list[FieldCalibrationMetric]] = defaultdict(list)
    bins: dict[int, list[FieldCalibrationMetric]] = defaultdict(list)

    for m in metrics:
        by_field_raw[m.field_key].append(m)
        v_name = m.vendor.name if m.vendor else "Unassigned / Unknown"
        by_vendor_raw[v_name].append(m)
        bin_idx = min(9, int(max(0.0, min(0.9999, m.predicted_confidence)) * 10))
        bins[bin_idx].append(m)

    ece = 0.0
    cal_bins = []
    for idx in sorted(bins.keys()):
        group = bins[idx]
        avg_conf = sum(m.predicted_confidence for m in group) / len(group)
        emp_acc = sum(1 for m in group if m.was_correct) / len(group)
        ece += (len(group) / total) * abs(emp_acc - avg_conf)
        cal_bins.append({
            "range": f"{idx * 10}%-{(idx + 1) * 10}%",
            "count": len(group),
            "avg_confidence": round(avg_conf, 4),
            "empirical_accuracy": round(emp_acc, 4),
            "gap": round(emp_acc - avg_conf, 4),
        })

    def _summarize(group: list[FieldCalibrationMetric]) -> dict[str, Any]:
        n = len(group)
        ok = sum(1 for m in group if m.was_correct)
        auto_g = [m for m in group if m.was_auto_accepted]
        fa_g = sum(1 for m in auto_g if not m.was_correct)
        return {
            "count": n,
            "accuracy": round(ok / n, 4),
            "avg_confidence": round(sum(m.predicted_confidence for m in group) / n, 4),
            "false_accept_rate": round(fa_g / len(auto_g), 4) if auto_g else 0.0,
        }

    return {
        "total_observations": total,
        "overall_accuracy": round(correct / total, 4),
        "false_accept_rate": round(false_accepts / len(auto_rows), 4) if auto_rows else 0.0,
        "expected_calibration_error": round(ece, 4),
        "brier_score": round(brier_sum / total, 4),
        "calibration_basis": "empirical" if total >= 5 else "insufficient_samples",
        "by_field": {k: _summarize(v) for k, v in sorted(by_field_raw.items())},
        "by_vendor": {k: _summarize(v) for k, v in sorted(by_vendor_raw.items())},
        "calibration_bins": cal_bins,
    }
