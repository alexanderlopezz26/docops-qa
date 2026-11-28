import argparse
import hashlib
import io
import json
import random
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageEnhance, ImageFilter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from documents.domain import FIELDS

SEED = 730031
SCENARIOS = ("native", "native", "native", "scan", "scan", "degraded",
             "missing", "inconsistent", "ambiguous", "corrupt", "unsupported", "mixed")
PARTITIONS = ("development",) * 5 + ("calibration",) * 2 + ("test",) * 2


def expected(number, rng):
    cents = rng.randint(1500, 98_000)
    subtotal = Decimal(cents) / 100
    tax = (subtotal * Decimal(".16")).quantize(Decimal(".01"))
    return {
        "order_number": f"PO-{number:05}",
        "supplier": f"{rng.choice(('Cobalt', 'Juniper', 'Birch', 'Amber', 'Maple'))} Demo Supply",
        "issue_date": (date(2025, 1, 1) + timedelta(days=number * 2)).isoformat(),
        "currency": rng.choice(("USD", "MXN", "EUR")),
        "subtotal": f"{subtotal:.2f}",
        "tax": f"{tax:.2f}",
        "total": f"{subtotal + tax:.2f}",
    }


def order_lines(values, template, scenario):
    lines = []
    for field, aliases in FIELDS.items():
        if scenario == "missing" and field == "tax":
            continue
        value = values[field]
        if scenario == "inconsistent" and field == "total":
            value = f"{Decimal(value) + 5:.2f}"
        if field == "issue_date" and template == 1:
            value = date.fromisoformat(value).strftime("%d/%m/%Y")
        if field == "issue_date" and template == 2:
            value = value.replace("-", "/")
        if field in ("subtotal", "tax", "total") and template == 2:
            value = value.replace(".", ",")
        label = "Synthetic item " + field if scenario == "unsupported" else aliases[template]
        lines.append(f"{label}: {value}")
        if scenario == "ambiguous" and field == "total":
            duplicate = f"{Decimal(values[field]) + 9:.2f}"
            lines.append(f"{label}: {duplicate}")
    return lines


def native_pdf(lines, template):
    stream = io.BytesIO()
    pdf = Canvas(stream, pagesize=(540, 480), invariant=1)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(44, 421, ("PURCHASE ORDER", "PROCUREMENT FORM", "ORDER SUMMARY")[template])
    pdf.setStrokeColorRGB(0.2, 0.3, 0.45)
    pdf.line(44, 402, 496, 402)
    pdf.setFont(("Helvetica", "Courier", "Times-Roman")[template], 17)
    for index, line in enumerate(lines):
        pdf.drawString(55 + 10 * template, 370 - index * 34, line)
    pdf.showPage()
    pdf.save()
    return stream.getvalue()


def scan(lines, template, degraded, rng):
    with pdfium.PdfDocument(native_pdf(lines, template)) as source:
        with closing(source[0]) as page:
            with closing(page.render(scale=2.5 if not degraded else 1.4, grayscale=True)) as bitmap:
                image = bitmap.to_pil().copy()
    if degraded:
        image = ImageEnhance.Contrast(image).enhance(0.42)
        image = image.rotate(rng.choice((-3, -2, 2, 3)), fillcolor=180)
        noise = Image.frombytes("L", image.size, rng.randbytes(image.width * image.height))
        image = Image.blend(image, noise, 0.20).filter(ImageFilter.GaussianBlur(0.9))
    return image


def make_pdf(values, template, scenario, rng):
    if scenario == "corrupt":
        return f"%PDF-1.7\nSynthetic broken file {values['order_number']}\n".encode()
    lines = order_lines(values, template, scenario)
    if scenario not in {"scan", "degraded", "mixed"}:
        return native_pdf(lines, template)
    stream = io.BytesIO()
    pdf = Canvas(stream, pagesize=(540, 480), invariant=1)
    if scenario == "mixed":
        pdf.setFont("Helvetica", 17)
        for index, line in enumerate(lines[:3]):
            pdf.drawString(55, 370 - index * 34, line)
        pdf.showPage()
        lines = lines[3:]
    image = scan(lines, template, scenario == "degraded", rng)
    pdf.drawImage(ImageReader(image), 0, 0, 540, 480)
    pdf.showPage()
    pdf.save()
    return stream.getvalue()


def generate(output, seed=SEED):
    output.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    manifest = []
    for scenario_index, scenario in enumerate(SCENARIOS):
        partitions = list(PARTITIONS)
        rng.shuffle(partitions)
        for slot, partition in enumerate(partitions):
            number = 1 + scenario_index * len(partitions) + slot
            family = f"po-{number:05}"
            template = (slot + scenario_index) % 3
            values = expected(number, rng)
            data = make_pdf(values, template, scenario, rng)
            row = {
                "id": family, "family": family, "file": f"{family}.pdf",
                "partition": partition, "template": template + 1, "scenario": scenario,
                "expected": values, "sha256": hashlib.sha256(data).hexdigest(),
                "known_review": scenario in {"missing", "inconsistent", "ambiguous",
                                             "corrupt", "unsupported"},
            }
            (output / row["file"]).write_bytes(data)
            manifest.append(row)
            if slot == 0:
                duplicate = f"{family}-copy"
                mirror = dict(row, id=duplicate, file=f"{duplicate}.pdf", duplicate_of=family)
                (output / mirror["file"]).write_bytes(data)
                manifest.append(mirror)
    (output / "manifest.json").write_text(
        json.dumps({"seed": seed, "documents": manifest}, indent=2) + "\n", encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate 120 synthetic purchase orders.")
    parser.add_argument("--output", type=Path, default=Path("data/generated"))
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    print(f"Generated {len(generate(args.output, args.seed))} documents in {args.output}")
