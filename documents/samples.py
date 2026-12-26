"""Realistic B2B sample PDF generator (zero external dependencies) for 1-click evaluation."""
from __future__ import annotations

SAMPLES: dict[str, dict[str, object]] = {
    "po_en": {
        "filename": "PO-2026-4812-Northwind.pdf",
        "lines": [
            "PURCHASE ORDER",
            "Order Number: PO-2026-4812",
            "Order Date: 2026-11-18",
            "Supplier: Northwind Industrial Supply Ltd.",
            "Currency: USD",
            "Optical Sensor Kit | Qty 4 | Unit Price 125.00 | Line Total 500.00",
            "Aluminum Mounting Rail | Qty 10 | Unit Price 32.50 | Line Total 325.00",
            "Subtotal: 825.00",
            "Tax: 66.00",
            "Total: 891.00",
        ],
    },
    "factura_es": {
        "filename": "OC-2026-9034-Aceros-Norte.pdf",
        "lines": [
            "ORDEN DE COMPRA",
            "Order Number: OC-2026-9034",
            "Order Date: 2026-11-22",
            "Supplier: Aceros Industriales del Norte S.A.",
            "Currency: EUR",
            "Rodamiento 6205-2RS | Qty 20 | Unit Price 14.50 | Line Total 290.00",
            "Banda Transportadora 4m | Qty 2 | Unit Price 210.00 | Line Total 420.00",
            "Subtotal: 710.00",
            "Tax: 149.10",
            "Total: 859.10",
        ],
    },
    "discrepancy_po": {
        "filename": "PO-2026-7741-Review-Required.pdf",
        "lines": [
            "PURCHASE ORDER (AUDIT CHECK)",
            "Order Number: PO-2026-7741",
            "Order Date: 2026-12-01",
            "Supplier: Meridian Packaging Corp.",
            "Currency: USD",
            "Stretch Film Roll 20in | Qty 12 | Unit Price 45.00 | Line Total 540.00",
            "Thermal Labels 10k | Qty 5 | Unit Price 36.00 | Line Total 180.00",
            "Subtotal: 720.00",
            "Tax: 57.60",
            "Total: 810.00",
        ],
    },
    "service_invoice_eu": {
        "filename": "INV-2026-5520-Helios-Robotics.pdf",
        "lines": [
            "COMMERCIAL INVOICE",
            "Order Number: INV-2026-5520",
            "Order Date: 2026-12-10",
            "Supplier: Helios Robotics GmbH",
            "Currency: EUR",
            "PLC Calibration Service | Qty 6 | Unit Price 180.00 | Line Total 1080.00",
            "Safety Relay Module | Qty 3 | Unit Price 140.00 | Line Total 420.00",
            "Subtotal: 1500.00",
            "Tax: 285.00",
            "Total: 1785.00",
        ],
    },
}


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _render_single_page_pdf(lines: list[str]) -> bytes:
    commands = ["BT", "/F1 12 Tf", "54 780 Td", "20 TL"]
    for idx, raw in enumerate(lines):
        escaped = _pdf_escape(raw)
        if idx == 0:
            commands.append(f"({escaped}) Tj")
        else:
            commands.append(f"T* ({escaped}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def build_sample_pdf(sample_key: str) -> tuple[str, bytes]:
    """Generate a clean, deterministic single-page PDF for the given sample key."""
    spec = SAMPLES.get(sample_key)
    if spec is None:
        raise ValueError("Unknown sample document key.")
    return str(spec["filename"]), _render_single_page_pdf([str(line) for line in spec["lines"]])
