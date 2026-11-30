"""Compare OCR on new synthetic layouts and negative controls."""

import argparse
import hashlib
import io
import json
import random
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFilter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from documents.domain import FIELDS
from documents.extraction import extract
from scripts.evaluate_extraction import score
from scripts.generate_documents import expected, order_lines

PARTITIONS = {"development": (392179, 15000), "validation": (468157, 16000)}
SCENARIOS = (
    "inline", "stacked", "stacked_degraded", "missing_tax",
    "inconsistent_total", "distant_number", "foreign_column", "isolated_pair",
)
DEFECTS = set(SCENARIOS[3:])


def layout_pdf(values, template, partition, scenario, rng):
    stream = io.BytesIO()
    pdf = Canvas(stream, pagesize=(530, 600), invariant=1)
    development = partition == "development"
    pdf.setFont("Helvetica-Bold", 21)
    pdf.drawString(48, 552, "SYNTHETIC ORDER" if development else "PURCHASING RECORD")
    lines = order_lines(values, template, "inconsistent" if scenario == "inconsistent_total" else "native")
    fields = dict(zip(FIELDS, lines, strict=True))
    order = tuple(FIELDS) if development else ("supplier", "currency", "order_number", "issue_date",
                                                "total", "subtotal", "tax")
    font = ("Helvetica", "Courier", "Times-Roman")[template]
    for index, field in enumerate(order):
        x = 55 if development or index < 4 else 106
        y = 503 - index * (61 if development else 56) - (26 if not development and index >= 4 else 0)
        label, _, value = fields[field].partition(":")
        pdf.setFont(font, 17)
        inline = scenario == "inline" or field == "supplier" or (scenario == "isolated_pair" and field != "tax")
        if inline:
            pdf.drawString(x, y, fields[field])
            continue
        pdf.drawString(x, y, f"{label}:")
        if field == "tax" and scenario == "missing_tax":
            continue
        if field == "tax" and scenario == "aligned_reference":
            # The separator makes this number a separate reference on the source.
            pdf.line(x - 4, y - 5, x + 86, y - 5)
        # The negative controls reuse a plausible tax amount as unrelated content.
        if field == "tax" and scenario == "distant_number":
            pdf.drawString(x, y - 40, value.strip())
        elif field == "tax" and scenario == "foreign_column":
            pdf.drawString(x + 160, y - 20, value.strip())
        else:
            pdf.drawString(x + (1 if not development else 0), y - 18, value.strip())
    pdf.showPage()
    pdf.save()

    with pdfium.PdfDocument(stream.getvalue()) as source:
        with closing(source[0]) as page, closing(page.render(scale=2.15, grayscale=True)) as bitmap:
            image = bitmap.to_pil().copy()
    if scenario == "stacked_degraded":
        # A horizontal lighting gradient, blur and mild skew affect the same scan.
        shade = Image.new("L", image.size)
        draw = ImageDraw.Draw(shade)
        for x in range(image.width):
            draw.line((x, 0, x, image.height), fill=108 + x * 147 // image.width)
        image = Image.blend(image, shade, 0.33).filter(ImageFilter.GaussianBlur(0.8))
        image = image.rotate(rng.choice((-1.3, 1.3)), fillcolor=225)
    stream = io.BytesIO()
    pdf = Canvas(stream, pagesize=(530, 600), invariant=1)
    pdf.drawImage(ImageReader(image), 0, 0, 530, 600)
    pdf.showPage()
    pdf.save()
    return stream.getvalue()


def evaluate(partition):
    seed, first = PARTITIONS[partition]
    rng = random.Random(seed)
    groups = defaultdict(list)
    cases = []
    for index, scenario in enumerate(SCENARIOS):
        for template in range(3):
            values = expected(first + index * 3 + template, rng)
            content = layout_pdf(values, template, partition, scenario, rng)
            result = extract(content)
            groups[scenario].append(({"expected": values, "known_review": scenario in DEFECTS}, result))
            cases.append({
                "id": values["order_number"], "scenario": scenario,
                "sha256": hashlib.sha256(content).hexdigest(),
                "correct": [field for field in FIELDS if result.get("values", {}).get(field) == values[field]],
                "issues": result.get("issues", []), "error": result.get("error"),
                "duration_ms": result["duration_ms"],
            })
    return {"partition": partition, "seed": seed,
            "overall": score([pair for group in groups.values() for pair in group]),
            "by_scenario": {name: score(group) for name, group in groups.items()}, "cases": cases}


def compare(baseline, candidate):
    recovered = Counter()
    regressed = Counter()
    recovered_orders = regressed_orders = 0
    for before, after in zip(baseline["cases"], candidate["cases"], strict=True):
        identity = ("id", "scenario", "sha256")
        if any(before[key] != after[key] for key in identity):
            raise ValueError("Baseline and candidate must contain the same ordered PDFs")
        old, new = set(before["correct"]), set(after["correct"])
        recovered.update(new - old)
        regressed.update(old - new)
        recovered_orders += len(old) < len(FIELDS) == len(new)
        regressed_orders += len(new) < len(FIELDS) == len(old)
    return {"fields_recovered": dict(recovered), "fields_regressed": dict(regressed),
            "orders_recovered": recovered_orders, "orders_regressed": regressed_orders}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partition", required=True, choices=PARTITIONS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--baseline", type=Path, help="Pair against a report for identical inputs.")
    args = parser.parse_args()
    report = evaluate(args.partition)
    if args.baseline:
        report["paired"] = compare(json.loads(args.baseline.read_text(encoding="utf-8")), report)
    payload = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
