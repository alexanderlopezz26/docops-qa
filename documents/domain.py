import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

FIELDS = {
    "order_number": ("PO Number", "Order Reference", "Purchase Order ID"),
    "supplier": ("Supplier", "Vendor Name", "Seller"),
    "issue_date": ("Issue Date", "Dated", "Order Date"),
    "currency": ("Currency", "ISO Currency", "Payment Currency"),
    "subtotal": ("Subtotal", "Net Amount", "Before Tax"),
    "tax": ("Tax", "Tax Amount", "Sales Tax"),
    "total": ("Total", "Amount Due", "Grand Total"),
}
LABELS = {field: aliases[0] for field, aliases in FIELDS.items()}
FIELD_BY_LABEL = {alias.casefold(): field for field, aliases in FIELDS.items() for alias in aliases}
AMOUNTS = ("subtotal", "tax", "total")
CENT = Decimal("0.01")
PDF_LIMIT = 8 * 1024 * 1024
MAX_PAGES = 8
MAX_POINTS = 1600
MAX_TEXT = 30_000
OCR_THRESHOLD = 55
EXTRACTOR_VERSION = "3"


def normalize(field, raw):
    value = " ".join(raw.split())
    if field == "order_number" and re.fullmatch(r"PO-[0-9]{5}", value.upper()):
        return value.upper()
    if field == "supplier" and 2 <= len(value) <= 100 and all(c.isprintable() for c in value):
        return value
    if field == "currency" and value.upper() in {"USD", "MXN", "EUR"}:
        return value.upper()
    if field == "issue_date":
        for pattern, fmt in (
            (r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "%Y-%m-%d"),
            (r"[0-9]{2}/[0-9]{2}/[0-9]{4}", "%d/%m/%Y"),
            (r"[0-9]{4}/[0-9]{2}/[0-9]{2}", "%Y/%m/%d"),
        ):
            if re.fullmatch(pattern, value):
                try:
                    return datetime.strptime(value, fmt).date().isoformat()
                except ValueError:
                    break
    if field in AMOUNTS and re.fullmatch(
        r"(?:[0-9]{1,9}(?:\.[0-9]{1,4})?|[0-9]{1,3}(?:,[0-9]{3}){1,2}(?:\.[0-9]{1,4})?|[0-9]{1,9},[0-9]{2}|[0-9]{1,3}(?:\.[0-9]{3}){1,2},[0-9]{2})",
        value,
    ):
        if "," in value and len(value.rsplit(",", 1)[1]) == 2:
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
        try:
            return str(Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP))
        except InvalidOperation:
            return None
    return None


def issue(field, code):
    return {"field": field, "code": code}


def validate(values):
    issues = [issue(field, "missing") for field in FIELDS if not values.get(field)]
    if all(values.get(field) for field in AMOUNTS):
        subtotal, tax, total = (Decimal(values[field]) for field in AMOUNTS)
        if abs(subtotal + tax - total) > CENT:
            issues.append(issue("total", "inconsistent_total"))
    return issues


def stacked_review_issues(values, evidence):
    issues = []
    for field, value in values.items():
        matches = [match for match in evidence.get(field, ()) if match["value"] == value]
        if any(match.get("layout") == "stacked" for match in matches) and not any(
            match.get("layout") != "stacked"
            and (match.get("confidence") is None or match["confidence"] >= OCR_THRESHOLD)
            for match in matches
        ):
            # OCR confidence covers the text, while geometry only proposes the association.
            issues.append(issue(field, "confirm_stacked_value"))
    return issues


def parse(lines, confidence_floor=OCR_THRESHOLD):
    evidence = {field: [] for field in FIELDS}
    for line in lines:
        label, separator, raw = line["text"].partition(":")
        if not separator or not raw.strip():
            continue
        field = FIELD_BY_LABEL.get(label.strip().casefold())
        if field is None:
            continue
        match = {
            "raw": raw.strip(),
            "value": normalize(field, raw),
            "page": line["page"],
            "method": line["method"],
            "confidence": line.get("confidence"),
        }
        for attribute in ("rotation_degrees", "layout"):
            if attribute in line:
                match[attribute] = line[attribute]
        evidence[field].append(match)

    values = {}
    issues = []
    for field, matches in evidence.items():
        # Only equivalent normalized values can collapse into one candidate.
        candidates = {match["value"] for match in matches}
        if len(candidates) > 1:
            issues.append(issue(field, "ambiguous"))
        elif candidates == {None}:
            issues.append(issue(field, "invalid"))
        elif candidates:
            values[field] = next(iter(candidates))
            if all(
                match["confidence"] is not None and match["confidence"] < confidence_floor
                for match in matches
            ):
                issues.append(issue(field, "low_ocr_confidence"))
    reported = {entry["field"] for entry in issues if entry["code"] in {"ambiguous", "invalid"}}
    issues.extend(entry for entry in validate(values) if entry["field"] not in reported)
    return values, evidence, issues
