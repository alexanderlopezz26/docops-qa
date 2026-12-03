import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

FIELDS = {
    "order_number": ("PO Number", "Order Reference", "Purchase Order ID", "Número de orden",
                     "Numero de orden", "Número de pedido", "Numero de pedido", "Orden de compra",
                     "Folio de compra"),
    "supplier": ("Supplier", "Vendor Name", "Seller", "Proveedor", "Nombre del proveedor",
                 "Razón social", "Razon social", "Vendedor"),
    "issue_date": ("Issue Date", "Dated", "Order Date", "Fecha de emisión", "Fecha de emision",
                   "Fecha de pedido", "Fecha de orden"),
    "currency": ("Currency", "ISO Currency", "Payment Currency", "Moneda", "Divisa"),
    "subtotal": ("Subtotal", "Net Amount", "Before Tax", "Importe antes de impuestos",
                 "Importe antes de impuestos", "Subtotal sin impuestos"),
    "tax": ("Tax", "Tax Amount", "Sales Tax", "IVA", "Impuesto", "Impuestos", "VAT"),
    "total": ("Total", "Amount Due", "Grand Total", "Importe total", "Total a pagar",
              "Total de la orden", "Total de la compra"),
}
LABELS = {field: aliases[0] for field, aliases in FIELDS.items()}
AMOUNTS = ("subtotal", "tax", "total")
CENT = Decimal("0.01")
PDF_LIMIT = 8 * 1024 * 1024
MAX_PAGES = 8
MAX_POINTS = 1600
MAX_TEXT = 30_000
OCR_THRESHOLD = 55
EXTRACTOR_VERSION = "4"
ALLOWED_OCR_LANGUAGES = frozenset({"eng", "spa", "spa+eng"})

DEFAULT_TEMPLATE_FIELDS = [
    {"key": "order_number", "label": "PO Number", "aliases": list(FIELDS["order_number"]),
     "data_type": "order_number", "required": True, "position": 0},
    {"key": "supplier", "label": "Supplier", "aliases": list(FIELDS["supplier"]),
     "data_type": "supplier", "required": True, "position": 1},
    {"key": "issue_date", "label": "Issue Date", "aliases": list(FIELDS["issue_date"]),
     "data_type": "date", "required": True, "position": 2},
    {"key": "currency", "label": "Currency", "aliases": list(FIELDS["currency"]),
     "data_type": "currency", "required": True, "position": 3},
    {"key": "subtotal", "label": "Subtotal", "aliases": list(FIELDS["subtotal"]),
     "data_type": "amount", "required": True, "position": 4},
    {"key": "tax", "label": "Tax / IVA", "aliases": list(FIELDS["tax"]),
     "data_type": "amount", "required": True, "position": 5},
    {"key": "total", "label": "Total", "aliases": list(FIELDS["total"]),
     "data_type": "amount", "required": True, "position": 6},
]


def normalize_label(value):
    value = unicodedata.normalize("NFKD", str(value).casefold())
    value = "".join(character for character in value if not unicodedata.combining(character))
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split()).strip()


def schema_fields(schema=None):
    if not schema:
        return [dict(item) for item in DEFAULT_TEMPLATE_FIELDS]
    fields = schema.get("fields", []) if isinstance(schema, dict) else schema
    if not isinstance(fields, list) or not fields:
        return [dict(item) for item in DEFAULT_TEMPLATE_FIELDS]
    return fields


def field_lookup(schema=None):
    lookup = {}
    for item in schema_fields(schema):
        key = item.get("key")
        aliases = [item.get("label", ""), *(item.get("aliases") or [])]
        for alias in aliases:
            normalized = normalize_label(alias)
            if normalized:
                lookup[normalized] = key
    return lookup


def parse_amount(value):
    value = value.strip().replace("\u00a0", "").replace(" ", "")
    value = re.sub(r"(?i)^(?:MXN|USD|EUR)|(?:MXN|USD|EUR)$", "", value)
    value = value.replace("$", "").replace("€", "").replace("£", "")
    value = value.strip()
    if not re.fullmatch(r"[0-9][0-9.,]{0,18}", value):
        return None
    if "," in value and "." in value:
        decimal_separator = "," if value.rfind(",") > value.rfind(".") else "."
        grouping_separator = "." if decimal_separator == "," else ","
        value = value.replace(grouping_separator, "").replace(decimal_separator, ".")
    elif "," in value:
        tail = value.rsplit(",", 1)[1]
        value = value.replace(",", ".") if len(tail) in {1, 2} else value.replace(",", "")
    elif "." in value:
        tail = value.rsplit(".", 1)[1]
        if len(tail) == 3 and value.count(".") == 1:
            value = value.replace(".", "")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or amount > Decimal("999999999.99"):
            return None
        return str(amount.quantize(CENT, rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def ambiguous_numeric_date(value):
    match = re.fullmatch(r"([0-9]{1,2})[/-]([0-9]{1,2})[/-]([0-9]{4})", value.strip())
    if not match:
        return False
    first, second, _ = map(int, match.groups())
    return 1 <= first <= 12 and 1 <= second <= 12 and first != second


def normalize_date(value, date_order="dmy"):
    # ISO and year-first dates are unambiguous.
    for pattern, fmt in (
        (r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "%Y-%m-%d"),
        (r"[0-9]{4}/[0-9]{2}/[0-9]{2}", "%Y/%m/%d"),
    ):
        if re.fullmatch(pattern, value):
            try:
                return datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                return None

    numeric = re.fullmatch(r"([0-9]{1,2})[/-]([0-9]{1,2})[/-]([0-9]{4})", value)
    if numeric:
        first, second, year = map(int, numeric.groups())
        if date_order == "dmy":
            day, month = first, second
        elif date_order == "mdy":
            month, day = first, second
        elif date_order == "auto":
            if first > 12 and 1 <= second <= 12:
                day, month = first, second
            elif second > 12 and 1 <= first <= 12:
                month, day = first, second
            else:
                return None
        else:
            return None
        try:
            return datetime(year, month, day).date().isoformat()
        except ValueError:
            return None

    months = {
        "enero": 1, "ene": 1, "january": 1, "jan": 1,
        "febrero": 2, "feb": 2, "february": 2,
        "marzo": 3, "mar": 3, "march": 3,
        "abril": 4, "abr": 4, "april": 4, "apr": 4,
        "mayo": 5, "may": 5,
        "junio": 6, "jun": 6, "june": 6,
        "julio": 7, "jul": 7, "july": 7,
        "agosto": 8, "ago": 8, "august": 8, "aug": 8,
        "septiembre": 9, "setiembre": 9, "sep": 9, "sept": 9, "september": 9,
        "octubre": 10, "oct": 10, "october": 10,
        "noviembre": 11, "nov": 11, "november": 11,
        "diciembre": 12, "dic": 12, "december": 12, "dec": 12,
    }
    words = [word for word in normalize_label(value).split() if word not in {"de", "del", "of", "the"}]
    month_indexes = [index for index, word in enumerate(words) if word in months]
    year_indexes = [index for index, word in enumerate(words) if re.fullmatch(r"[0-9]{4}", word)]
    if len(month_indexes) == 1 and len(year_indexes) == 1:
        month_index, year_index = month_indexes[0], year_indexes[0]
        day_values = [int(word) for index, word in enumerate(words)
                      if index not in {month_index, year_index} and re.fullmatch(r"[0-9]{1,2}", word)]
        if len(day_values) == 1:
            try:
                return datetime(int(words[year_index]), months[words[month_index]], day_values[0]).date().isoformat()
            except ValueError:
                return None
    return None


def normalize_value(field, raw, data_type=None, *, date_order="dmy"):
    value = " ".join(str(raw).split())
    kind = data_type or {
        "order_number": "order_number", "supplier": "supplier", "issue_date": "date",
        "currency": "currency", "subtotal": "amount", "tax": "amount", "total": "amount",
    }.get(field, "text")
    if not value or len(value) > 200 or not all(character.isprintable() for character in value):
        return None
    if kind == "order_number":
        return value.upper() if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/_-]{1,39}", value) else None
    if kind == "supplier":
        return value if len(value) >= 2 else None
    if kind in {"text", "identifier"}:
        if kind == "identifier" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/_ .-]{0,79}", value):
            return None
        return value
    if kind == "currency":
        normalized = normalize_label(value)
        common = {
            "peso mexicano": "MXN", "pesos mexicanos": "MXN", "peso mexicano mxn": "MXN",
            "dolar estadounidense": "USD", "dolares estadounidenses": "USD",
            "us dollar": "USD", "us dollars": "USD", "dollar": "USD", "dollars": "USD",
            "euro": "EUR", "euros": "EUR",
        }
        if normalized in common:
            return common[normalized]
        code = value.upper()
        return code if re.fullmatch(r"[A-Z]{3}", code) else None
    if kind == "date":
        return normalize_date(value, date_order)
    if kind in {"amount", "number"}:
        return parse_amount(value)
    return None


def normalize(field, raw):
    # Preserve the historical day/month/year convention for legacy callers.
    return normalize_value(field, raw, date_order="dmy")

def issue(field, code):
    return {"field": field, "code": code}


def validate(values, schema=None):
    fields = schema_fields(schema)
    specs = {item["key"]: item for item in fields}
    issues = [issue(item["key"], "missing") for item in fields
              if item.get("required", True) and not values.get(item["key"])]
    # Arithmetic checks apply only when the template explicitly marks all three fields as amounts.
    monetary_fields = ("subtotal", "tax", "total")
    if all(field in specs and specs[field].get("data_type") == "amount" for field in monetary_fields):
        if all(values.get(field) for field in monetary_fields):
            try:
                subtotal, tax, total = (Decimal(values[field]) for field in monetary_fields)
                if abs(subtotal + tax - total) > CENT:
                    issues.append(issue("total", "inconsistent_total"))
            except (InvalidOperation, TypeError):
                issues.append(issue("total", "invalid"))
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
            issues.append(issue(field, "confirm_stacked_value"))
    return issues


def parse(lines, confidence_floor=OCR_THRESHOLD, schema=None):
    fields = schema_fields(schema)
    lookup = field_lookup(schema)
    specs = {item["key"]: item for item in fields}
    evidence = {item["key"]: [] for item in fields}
    for line in lines:
        label, separator, raw = line["text"].partition(":")
        if not separator or not raw.strip():
            continue
        field = lookup.get(normalize_label(label))
        if field not in specs:
            continue
        spec = specs[field]
        date_order = schema.get("date_order", "dmy") if isinstance(schema, dict) else "dmy"
        match = {
            "raw": raw.strip(),
            "value": normalize_value(field, raw, spec.get("data_type"), date_order=date_order),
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
        candidates = {match["value"] for match in matches}
        if len(candidates) > 1:
            issues.append(issue(field, "ambiguous"))
        elif candidates == {None}:
            date_order = schema.get("date_order", "dmy") if isinstance(schema, dict) else "dmy"
            if specs[field].get("data_type") == "date" and date_order == "auto" and any(
                ambiguous_numeric_date(match["raw"]) for match in matches
            ):
                issues.append(issue(field, "ambiguous_date"))
            else:
                issues.append(issue(field, "invalid"))
        elif candidates:
            values[field] = next(iter(candidates))
            if all(
                match["confidence"] is not None and match["confidence"] < confidence_floor
                for match in matches
            ):
                issues.append(issue(field, "low_ocr_confidence"))
    reported = {entry["field"] for entry in issues if entry["code"] in {"ambiguous", "ambiguous_date", "invalid"}}
    issues.extend(entry for entry in validate(values, schema) if entry["field"] not in reported)
    return values, evidence, issues
