import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

FIELDS = {
    "order_number": (
        "PO Number", "Order Reference", "Purchase Order ID", "Número de orden",
        "Numero de orden", "Número de pedido", "Numero de pedido", "Orden de compra",
        "Folio de compra", "Folio OC", "PO #", "PO No", "Order No", "Order ID",
        "Purchase Order No", "Purchase Order #", "No de orden", "No de pedido",
    ),
    "supplier": (
        "Supplier", "Vendor Name", "Seller", "Proveedor", "Nombre del proveedor",
        "Razón social", "Razon social", "Vendedor", "Vendor", "Customer Name",
    ),
    "issue_date": (
        "Issue Date", "Dated", "Order Date", "Fecha de emisión", "Fecha de emision",
        "Fecha de pedido", "Fecha de orden", "Date", "Fecha", "PO Date",
    ),
    "currency": ("Currency", "ISO Currency", "Payment Currency", "Moneda", "Divisa"),
    "subtotal": (
        "Subtotal", "Net Amount", "Before Tax", "Importe antes de impuestos",
        "Subtotal sin impuestos", "Sub Total", "Net Total",
    ),
    "tax": ("Tax", "Tax Amount", "Sales Tax", "IVA", "Impuesto", "Impuestos", "VAT"),
    "total": (
        "Total", "Amount Due", "Grand Total", "Importe total", "Total a pagar",
        "Total de la orden", "Total de la compra", "Total Due", "Balance Due",
    ),
}
LABELS = {field: aliases[0] for field, aliases in FIELDS.items()}
AMOUNTS = ("subtotal", "tax", "total")
CENT = Decimal("0.01")
LINE_TOLERANCE = Decimal("0.02")
PDF_LIMIT = 8 * 1024 * 1024
MAX_PAGES = 8
MAX_POINTS = 1600
MAX_TEXT = 30_000
OCR_THRESHOLD = 55
EXTRACTOR_VERSION = "5"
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

# Column role aliases for structured PO line-item table detection (EN + ES).
TABLE_COLUMN_ALIASES = {
    "sku": {"item", "sku", "clave", "codigo", "code", "ref", "reference", "referencia",
            "product id", "item no", "part no", "part number", "articulo", "id"},
    "description": {"description", "product", "product description", "descripcion",
                    "concepto", "item description", "details", "detalle", "producto"},
    "quantity": {"qty", "quantity", "cant", "cantidad", "units", "unidades"},
    "unit_price": {"unit price", "price", "p unitario", "precio unitario", "precio",
                   "rate", "unit cost", "costo unitario"},
    "discount": {"discount", "disc", "descuento", "desc"},
    "line_total": {"line total", "amount", "importe", "total", "ext price", "extended price",
                   "subtotal", "line amount", "total linea"},
}
TABLE_STOP_LABELS = {
    "subtotal", "sub total", "net amount", "before tax", "tax", "sales tax", "iva",
    "vat", "impuesto", "impuestos", "total", "grand total", "amount due", "total due",
    "total a pagar", "importe total", "balance due", "notes", "notas", "terms",
}


def normalize_label(value):
    value = unicodedata.normalize("NFKD", str(value).casefold())
    value = "".join(character for character in value if not unicodedata.combining(character))
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split()).strip()


def _strip_rate_suffix(normalized):
    """Strip trailing tax/percentage suffixes like '16', '8 25', '21' from 'iva 16' or 'sales tax 8'."""
    stripped = re.sub(r"\s+[0-9]{1,2}(?:\s+[0-9]{1,2})?$", "", normalized).strip()
    return stripped or normalized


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


def _lookup_field(lookup, raw_label):
    normalized = normalize_label(raw_label)
    if not normalized:
        return None
    if normalized in lookup:
        return lookup[normalized]
    stripped = _strip_rate_suffix(normalized)
    if stripped != normalized and stripped in lookup:
        return lookup[stripped]
    return None


def parse_amount(value):
    value = value.strip().replace("\u00a0", "").replace(" ", "")
    value = re.sub(r"(?i)^(?:MXN|USD|EUR|GBP|CAD)|(?:MXN|USD|EUR|GBP|CAD)$", "", value)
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


def validate(values, schema=None, line_items=None):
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

    # Line-item arithmetic and subtotal reconciliation checks.
    if line_items:
        line_sum = Decimal("0.00")
        has_math_error = False
        valid_sum = True
        for item in line_items:
            try:
                qty = Decimal(item["quantity"]) if item.get("quantity") else None
                price = Decimal(item["unit_price"]) if item.get("unit_price") else None
                discount = Decimal(item["discount"]) if item.get("discount") else Decimal("0.00")
                lt = Decimal(item["line_total"]) if item.get("line_total") else None
            except (InvalidOperation, TypeError):
                valid_sum = False
                continue
            if lt is not None:
                line_sum += lt
            else:
                valid_sum = False
            if qty is not None and price is not None and lt is not None and not item.get("computed_total"):
                expected_lt = (qty * price - discount).quantize(CENT, rounding=ROUND_HALF_UP)
                if abs(expected_lt - lt) > LINE_TOLERANCE:
                    has_math_error = True
        if has_math_error:
            issues.append(issue("line_items", "inconsistent_line_item"))
        if (
            valid_sum
            and "subtotal" in specs
            and specs["subtotal"].get("data_type") == "amount"
            and values.get("subtotal")
        ):
            try:
                if abs(line_sum - Decimal(values["subtotal"])) > LINE_TOLERANCE:
                    issues.append(issue("subtotal", "inconsistent_subtotal_lines"))
            except (InvalidOperation, TypeError):
                pass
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


def _make_match(line, field, raw, spec, date_order, *, bbox=None, layout=None):
    match = {
        "raw": raw.strip(),
        "value": normalize_value(field, raw, spec.get("data_type"), date_order=date_order),
        "page": line["page"],
        "method": line["method"],
        "confidence": line.get("confidence"),
    }
    box = bbox or line.get("bbox")
    if box:
        match["bbox"] = box
    if layout:
        match["layout"] = layout
    elif "layout" in line:
        match["layout"] = line["layout"]
    if "rotation_degrees" in line:
        match["rotation_degrees"] = line["rotation_degrees"]
    return match


def _prefix_match_segment(text, lookup, specs, date_order):
    """Match colon-less 'Label Value' like 'PO # PO-2026-0001' or 'Order No. PO-2026-0019'."""
    cleaned = text.strip()
    if not cleaned:
        return None, None
    # Sort aliases longest-first so 'purchase order no' matches before 'order no'.
    for norm_alias, field in sorted(lookup.items(), key=lambda pair: len(pair[0]), reverse=True):
        tokens = norm_alias.split()
        if not tokens:
            continue
        # Require whitespace (optionally preceded by '.', '#', ':') between label and value
        # so hyphenated codes like 'PO-2026-0007' are never misread as 'PO' + '2026-0007'.
        pattern = r"^\s*" + r"[\s.\-/#]*".join(re.escape(tok) for tok in tokens) + r"(?:[\s.#:]*\s+|#)\s*(.+)$"
        m = re.match(pattern, cleaned, flags=re.IGNORECASE)
        if not m:
            continue
        remainder = m.group(1).strip()
        if not remainder:
            continue
        spec = specs[field]
        if normalize_value(field, remainder, spec.get("data_type"), date_order=date_order) is not None:
            return field, remainder
    return None, None


def _is_table_header_line(line):
    segs = line.get("segments")
    if segs and len(segs) >= 2:
        roles = _map_table_columns(segs)
        return len(roles) >= 2 and ("quantity" in roles or "unit_price" in roles or "line_total" in roles)
    return False


def _map_table_columns(segments):
    """Map segment indices to canonical line-item column roles."""
    mapped = {}
    for idx, seg in enumerate(segments):
        norm = normalize_label(seg["text"])
        if not norm:
            continue
        for role, aliases in TABLE_COLUMN_ALIASES.items():
            if norm in aliases and role not in mapped:
                mapped[role] = (idx, seg["bbox"])
                break
    return mapped


def _infer_currency_from_evidence(evidence):
    """Infer ISO currency code from amount raw strings when no explicit Currency field exists."""
    codes = set()
    for field in ("total", "subtotal", "tax"):
        for match in evidence.get(field, ()):
            raw = match.get("raw", "")
            for code in ("EUR", "USD", "MXN", "GBP", "CAD"):
                if re.search(rf"\b{code}\b", raw, flags=re.IGNORECASE):
                    codes.add(code)
            if "€" in raw:
                codes.add("EUR")
            elif "£" in raw:
                codes.add("GBP")
    if len(codes) == 1:
        return next(iter(codes))
    return None


def parse(lines, confidence_floor=OCR_THRESHOLD, schema=None):
    fields = schema_fields(schema)
    lookup = field_lookup(schema)
    specs = {item["key"]: item for item in fields}
    evidence = {item["key"]: [] for item in fields}
    date_order = schema.get("date_order", "dmy") if isinstance(schema, dict) else "dmy"

    # Identify line indices that belong to table headers so they are not misread as scalar header fields.
    table_header_indexes = {idx for idx, ln in enumerate(lines) if _is_table_header_line(ln)}

    # Pass 1: Inline colon matches (per-segment if spatial segments exist, otherwise whole line).
    for idx, line in enumerate(lines):
        if idx in table_header_indexes:
            continue
        segments = line.get("segments")
        units = segments if segments else [{"text": line["text"], "bbox": line.get("bbox")}]
        matched_units = set()
        for unit_idx, unit in enumerate(units):
            label, separator, raw = unit["text"].partition(":")
            if not separator or not raw.strip():
                continue
            field = _lookup_field(lookup, label)
            if field not in specs:
                continue
            evidence[field].append(
                _make_match(line, field, raw, specs[field], date_order, bbox=unit.get("bbox"))
            )
            matched_units.add(unit_idx)

        # Pass 2: Two-cell horizontal 'Label' | 'Value' (e.g. 'Subtotal' | '$1,250.00', 'IVA 16%' | '$250.00').
        if not matched_units and segments and len(segments) == 2:
            left_text, right_text = segments[0]["text"], segments[1]["text"]
            field = _lookup_field(lookup, left_text)
            if field in specs:
                val = normalize_value(field, right_text, specs[field].get("data_type"), date_order=date_order)
                if val is not None:
                    lb, rb = segments[0].get("bbox"), segments[1].get("bbox")
                    box = [min(lb[0], rb[0]), min(lb[1], rb[1]), max(lb[2], rb[2]), max(lb[3], rb[3])] if (lb and rb) else line.get("bbox")
                    evidence[field].append(
                        _make_match(line, field, right_text, specs[field], date_order, bbox=box)
                    )
                    continue

        # Pass 3: Colon-less prefix inside any unmatched segment (e.g. 'PO # PO-2026-0001', 'Order No. PO-2026-0019').
        for unit_idx, unit in enumerate(units):
            if unit_idx in matched_units or ":" in unit["text"]:
                continue
            field, remainder = _prefix_match_segment(unit["text"], lookup, specs, date_order)
            if field in specs and remainder:
                evidence[field].append(
                    _make_match(line, field, remainder, specs[field], date_order, bbox=unit.get("bbox"))
                )

    # Pass 4: Stacked / tabular column headers without colons (e.g. 'Order ID | Order Date | Customer Name'
    # directly above '10248 | 2016-07-04 | Paul Henriot', or 'PURCHASE ORDER NO.' above 'PO-2026-0001').
    for idx in range(len(lines) - 1):
        if idx in table_header_indexes:
            continue
        top_line, bot_line = lines[idx], lines[idx + 1]
        if top_line.get("page") != bot_line.get("page"):
            continue
        top_segs = top_line.get("segments")
        bot_segs = bot_line.get("segments")
        if not top_segs or not bot_segs:
            continue
        # Check if every (or at least one) top segment is a pure label without value.
        for t_seg in top_segs:
            if ":" in t_seg["text"] and t_seg["text"].partition(":")[2].strip():
                continue
            field = _lookup_field(lookup, t_seg["text"])
            if field not in specs or evidence[field]:
                continue
            tb = t_seg.get("bbox")
            if not tb:
                continue
            # Find the closest bottom segment aligned horizontally under t_seg.
            best_seg = None
            best_dist = 0.14
            for b_seg in bot_segs:
                bb = b_seg.get("bbox")
                if not bb:
                    continue
                overlap = min(tb[2], bb[2]) - max(tb[0], bb[0])
                x_dist = abs(tb[0] - bb[0])
                if overlap > 0 or x_dist <= best_dist:
                    score = 0.0 if overlap > 0 else x_dist
                    if best_seg is None or score < best_dist:
                        best_dist = score
                        best_seg = b_seg
            if best_seg is not None:
                val = normalize_value(field, best_seg["text"], specs[field].get("data_type"), date_order=date_order)
                if val is not None:
                    bb = best_seg["bbox"]
                    box = [min(tb[0], bb[0]), min(tb[1], bb[1]), max(tb[2], bb[2]), max(tb[3], bb[3])]
                    evidence[field].append(
                        _make_match(bot_line, field, best_seg["text"], specs[field], date_order, bbox=box)
                    )

    # Pass 5: Infer currency from explicit ISO code / symbol in amount fields if currency is missing.
    if "currency" in specs and not evidence["currency"]:
        inferred = _infer_currency_from_evidence(evidence)
        if inferred:
            # Anchor evidence to the first amount match that carried the currency code.
            anchor = next(
                (m for f in ("total", "subtotal", "tax") for m in evidence.get(f, ()) if m.get("value")),
                None,
            )
            evidence["currency"].append({
                "raw": inferred,
                "value": inferred,
                "page": anchor["page"] if anchor else 1,
                "method": anchor["method"] if anchor else "native",
                "confidence": anchor.get("confidence") if anchor else None,
                **({"bbox": anchor["bbox"]} if anchor and "bbox" in anchor else {}),
            })

    values = {}
    issues = []
    for field, matches in evidence.items():
        candidates = {match["value"] for match in matches}
        if len(candidates) > 1:
            issues.append(issue(field, "ambiguous"))
        elif candidates == {None}:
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


def _assign_segment_to_column(seg_bbox, col_centers):
    """Assign a cell segment to the nearest table column by horizontal overlap/distance."""
    sx0, _, sx1, _ = seg_bbox
    s_mid = (sx0 + sx1) / 2.0
    best_role = None
    best_score = float("inf")
    for role, (cx0, cx1) in col_centers.items():
        c_mid = (cx0 + cx1) / 2.0
        overlap = min(sx1, cx1) - max(sx0, cx0)
        dist = 0.0 if overlap > 0 else min(abs(sx0 - cx0), abs(sx1 - cx1), abs(s_mid - c_mid))
        if dist < best_score:
            best_score = dist
            best_role = role
    return best_role if best_score <= 0.18 else None


def extract_line_items(lines):
    """Extract structured purchase-order line items from spatial table rows."""
    items = []
    active_cols = None
    col_order = []

    for line in lines:
        segments = line.get("segments") or []
        if not segments:
            continue

        # Detect new or repeated table header row (e.g., on page 2 of a multi-page PO).
        mapped = _map_table_columns(segments)
        if len(mapped) >= 2 and ("quantity" in mapped or "unit_price" in mapped or "line_total" in mapped):
            active_cols = {role: (bbox[0], bbox[2]) for role, (_, bbox) in mapped.items()}
            col_order = [role for role, _ in sorted(mapped.items(), key=lambda kv: kv[1][0])]
            continue

        if not active_cols:
            continue

        first_norm = _strip_rate_suffix(normalize_label(segments[0]["text"]))
        if first_norm in TABLE_STOP_LABELS or re.fullmatch(r"page\s+\d+(?:\s+of\s+\d+)?", first_norm):
            # Stop at totals block; allow continuation if another page header appears later.
            if first_norm in TABLE_STOP_LABELS:
                active_cols = None
            continue

        # Assign segments to columns: exact index match when counts match, else X-alignment.
        row_cells = {}
        if len(segments) == len(col_order):
            for role, seg in zip(col_order, segments):
                row_cells[role] = seg["text"].strip()
        else:
            for seg in segments:
                role = _assign_segment_to_column(seg["bbox"], active_cols)
                if role:
                    row_cells[role] = (row_cells.get(role, "") + " " + seg["text"].strip()).strip()

        qty = parse_amount(row_cells.get("quantity", "")) if row_cells.get("quantity") else None
        unit_price = parse_amount(row_cells.get("unit_price", "")) if row_cells.get("unit_price") else None
        discount = parse_amount(row_cells.get("discount", "")) if row_cells.get("discount") else None
        line_total = parse_amount(row_cells.get("line_total", "")) if row_cells.get("line_total") else None

        # A valid line item needs at least a numeric quantity/price/total and some description or SKU.
        if not (qty or unit_price or line_total):
            continue
        description = row_cells.get("description", "").strip()
        sku = row_cells.get("sku", "").strip()
        if not description and not sku:
            continue

        computed_total = False
        if line_total is None and qty is not None and unit_price is not None:
            disc = Decimal(discount) if discount else Decimal("0.00")
            calc = (Decimal(qty) * Decimal(unit_price) - disc).quantize(CENT, rounding=ROUND_HALF_UP)
            line_total = str(max(Decimal("0.00"), calc))
            computed_total = True

        items.append({
            "sku": sku[:60],
            "description": description[:200],
            "quantity": qty or "",
            "unit_price": unit_price or "",
            "discount": discount or "",
            "line_total": line_total or "",
            "computed_total": computed_total,
            "page": line.get("page", 1),
            **({"bbox": line["bbox"]} if "bbox" in line else {}),
        })

    return items
