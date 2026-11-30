"""Evaluate orthogonal scan rotation on synthetic orders with new families."""

import argparse
import hashlib
import io
import json
import random
from itertools import product
from pathlib import Path

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from documents.domain import FIELDS
from documents.extraction import extract
from scripts.evaluate_extraction import score
from scripts.generate_documents import expected, order_lines, scan

PARTITIONS = {"development": (410921, 12000), "validation": (850337, 13000)}
SCENARIOS = {
    "upright": (0, "scan"),
    "sideways_left": (90, "scan"),
    "upside_down": (180, "scan"),
    "sideways_right": (270, "scan"),
    "degraded_sideways": (90, "degraded"),
    "rotated_missing_tax": (270, "missing"),
    "rotated_inconsistent_total": (180, "inconsistent"),
}


def scanned_order(values, template, angle, scenario, rng):
    lines = order_lines(values, template, scenario)
    image = scan(lines, template, scenario == "degraded", rng)
    if angle:
        image = image.transpose({
            90: Image.Transpose.ROTATE_90,
            180: Image.Transpose.ROTATE_180,
            270: Image.Transpose.ROTATE_270,
        }[angle])
    width, height = (480, 540) if angle in (90, 270) else (540, 480)
    stream = io.BytesIO()
    pdf = Canvas(stream, pagesize=(width, height), invariant=1)
    pdf.drawImage(ImageReader(image), 0, 0, width, height)
    pdf.showPage()
    pdf.save()
    return stream.getvalue()


def evaluate(partition):
    seed, first = PARTITIONS[partition]
    rng = random.Random(seed)
    pairs = []
    cases = []
    for number, (name, template) in enumerate(product(SCENARIOS, range(3)), first):
        angle, scenario = SCENARIOS[name]
        values = expected(number, rng)
        content = scanned_order(values, template, angle, scenario, rng)
        row = {"expected": values, "known_review": scenario in {"missing", "inconsistent"}}
        result = extract(content)
        pairs.append((row, result))
        cases.append({
            "id": values["order_number"],
            "scenario": name,
            "sha256": hashlib.sha256(content).hexdigest(),
            "correct_fields": [field for field in FIELDS if result.get("values", {}).get(field) == values[field]],
            "issues": result.get("issues", []),
            "error": result.get("error"),
            "duration_ms": result["duration_ms"],
        })
    return {
        "partition": partition,
        "seed": seed,
        "overall": score(pairs),
        "by_scenario": {
            name: score([pair for case, pair in zip(cases, pairs, strict=True) if case["scenario"] == name])
            for name in SCENARIOS
        },
        "cases": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partition", required=True, choices=PARTITIONS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    payload = json.dumps(evaluate(args.partition), indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
