import pytest

from documents.domain import normalize, normalize_value, parse, stacked_review_issues, validate


def test_amount_formats_and_tolerance():
    assert normalize("total", "1.234,55") == "1234.55"
    assert normalize("total", "1,234.555") == "1234.56"
    assert normalize("total", "1e4") is None
    assert normalize("total", "-1.25") is None
    assert normalize("issue_date", "29/02/2024") == "2024-02-29"
    assert normalize("issue_date", "29/02/2025") is None
    assert {"field": "total", "code": "inconsistent_total"} not in validate(
        {"subtotal": "10.00", "tax": "1.00", "total": "11.01"}
    )
    assert {"field": "total", "code": "inconsistent_total"} in validate(
        {"subtotal": "10.00", "tax": "1.00", "total": "11.02"}
    )


def test_conflicting_and_low_confidence_fields_keep_their_evidence():
    lines = [
        {"text": "Total: 1.00", "page": 1, "method": "native"},
        {"text": "Amount Due: 2.00", "page": 2, "method": "ocr", "confidence": 97},
        {"text": "Supplier: Synthetic Co", "page": 2, "method": "ocr", "confidence": 50},
    ]
    values, evidence, issues = parse(lines)
    assert values == {"supplier": "Synthetic Co"}
    assert [entry["page"] for entry in evidence["total"]] == [1, 2]
    assert {"field": "total", "code": "ambiguous"} in issues
    assert {"field": "supplier", "code": "low_ocr_confidence"} in issues


@pytest.mark.parametrize(
    ("other", "expected_value", "expected_issue"),
    (
        ([], "10.00", "confirm_stacked_value"),
        ([("Tax Amount: 10.00", 52)], "10.00", "confirm_stacked_value"),
        ([("Tax Amount: 10.00", 90)], "10.00", None),
        ([("Tax Amount: 11.00", 90)], None, "ambiguous"),
    ),
)
def test_stacked_review_requires_independent_field_evidence(other, expected_value, expected_issue):
    lines = [{"text": "Tax: 10.00", "page": 1, "method": "ocr", "confidence": 97,
              "layout": "stacked"}]
    lines.extend({"text": text, "page": 1, "method": "ocr", "confidence": confidence}
                 for text, confidence in other)
    values, evidence, issues = parse(lines)
    issues.extend(stacked_review_issues(values, evidence))
    assert values.get("tax") == expected_value
    assert [item["code"] for item in issues if item["field"] == "tax"] == (
        [expected_issue] if expected_issue else []
    )
    assert len(evidence["tax"]) == len(lines)



def test_custom_template_parses_spanish_labels_dates_and_mexican_amounts():
    schema = {
        "ocr_languages": "spa",
        "fields": [
            {"key": "po", "label": "Número de pedido", "aliases": ["Orden de compra", "PO Number"],
             "data_type": "order_number", "required": True},
            {"key": "vendor", "label": "Proveedor", "aliases": ["Razón social", "Supplier"],
             "data_type": "supplier", "required": True},
            {"key": "date", "label": "Fecha de emisión", "aliases": ["Fecha de pedido"],
             "data_type": "date", "required": True},
            {"key": "currency", "label": "Moneda", "aliases": ["Divisa"],
             "data_type": "currency", "required": True},
            {"key": "subtotal", "label": "Subtotal", "aliases": ["Importe antes de impuestos"],
             "data_type": "amount", "required": True},
            {"key": "tax", "label": "IVA", "aliases": ["Impuesto"],
             "data_type": "amount", "required": True},
            {"key": "total", "label": "Total a pagar", "aliases": ["Importe total"],
             "data_type": "amount", "required": True},
            {"key": "cost_center", "label": "Centro de costos", "aliases": ["Cost center"],
             "data_type": "text", "required": False},
        ],
    }
    lines = [
        {"text": "Orden de compra: oc-2026-041", "page": 1, "method": "native"},
        {"text": "Razón social: Suministros del Pacífico", "page": 1, "method": "native"},
        {"text": "Fecha de emisión: 31/12/2026", "page": 1, "method": "native"},
        {"text": "Moneda: MXN", "page": 1, "method": "native"},
        {"text": "Subtotal: 1.000,00", "page": 1, "method": "native"},
        {"text": "IVA: 160,00", "page": 1, "method": "native"},
        {"text": "Total a pagar: 1.160,00", "page": 1, "method": "native"},
        {"text": "Centro de costos: Planta Norte", "page": 1, "method": "native"},
    ]
    values, evidence, issues = parse(lines, schema=schema)
    assert values == {
        "po": "OC-2026-041",
        "vendor": "Suministros del Pacífico",
        "date": "2026-12-31",
        "currency": "MXN",
        "subtotal": "1000.00",
        "tax": "160.00",
        "total": "1160.00",
        "cost_center": "Planta Norte",
    }
    assert issues == []
    assert evidence["vendor"][0]["raw"] == "Suministros del Pacífico"


def test_custom_template_validates_only_required_fields_and_declared_money_rules():
    schema = {
        "fields": [
            {"key": "supplier", "label": "Supplier", "aliases": [], "data_type": "supplier", "required": True},
            {"key": "delivery_address", "label": "Delivery address", "aliases": [], "data_type": "text", "required": False},
        ],
    }
    values, evidence, issues = parse([
        {"text": "Supplier: Demo Supply", "page": 1, "method": "native"},
    ], schema=schema)
    assert values == {"supplier": "Demo Supply"}
    assert issues == []



@pytest.mark.parametrize(
    ("value", "date_order", "expected"),
    [
        ("03/04/2026", "dmy", "2026-04-03"),
        ("03/04/2026", "mdy", "2026-03-04"),
        ("31/04/2026", "dmy", None),
        ("31/04/2026", "auto", None),
        ("03/04/2026", "auto", None),
        ("31/12/2026", "auto", "2026-12-31"),
        ("31 de diciembre de 2026", "auto", "2026-12-31"),
        ("December 31, 2026", "auto", "2026-12-31"),
        ("2026-12-31", "auto", "2026-12-31"),
    ],
)
def test_template_date_order_never_guesses_ambiguous_numeric_dates(value, date_order, expected):
    assert normalize_value("date", value, "date", date_order=date_order) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("MXN $1,234.50", "1234.50"),
        ("$ 1.234,50", "1234.50"),
        ("1 234,50", "1234.50"),
        ("€1.234,50", "1234.50"),
    ],
)
def test_amount_normalizer_accepts_common_currency_symbols_and_spacing(raw, expected):
    assert normalize_value("total", raw, "amount") == expected



def test_auto_date_template_flags_ambiguous_numeric_date_for_review():
    schema = {
        "date_order": "auto",
        "fields": [
            {"key": "issue_date", "label": "Fecha", "aliases": ["Date"],
             "data_type": "date", "required": True},
        ],
    }
    values, evidence, issues = parse([
        {"text": "Fecha: 03/04/2026", "page": 1, "method": "native"},
    ], schema=schema)
    assert values == {}
    assert evidence["issue_date"][0]["raw"] == "03/04/2026"
    assert issues == [{"field": "issue_date", "code": "ambiguous_date"}]



@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Peso mexicano", "MXN"),
        ("Pesos mexicanos", "MXN"),
        ("Dólar estadounidense", "USD"),
        ("Euros", "EUR"),
    ],
)
def test_currency_names_normalize_to_iso_codes(raw, expected):
    assert normalize_value("currency", raw, "currency") == expected
