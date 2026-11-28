from documents.domain import normalize, parse, validate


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
