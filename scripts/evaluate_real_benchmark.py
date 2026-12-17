"""Evaluate DocOps extraction on both external Northwind POs and realistic multi-vendor POs.

Reports:
- Per-field accuracy, exact document match
- Line-item row count & math extraction accuracy
- Review routing precision/recall & critical errors not deferred
- Latency (p50/p95) and throughput (docs/min)
- Separated by dataset and layout so averages never hide critical field failures.
"""

import argparse
import json
import math
from collections import Counter
from decimal import Decimal
from pathlib import Path

from documents.domain import FIELDS
from documents.extraction import extract


def percentile(samples, level):
    if not samples:
        return None
    return sorted(samples)[math.ceil(len(samples) * level) - 1]


def evaluate_realistic(dataset_dir: Path, partition: str = "all") -> dict:
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    docs = [d for d in manifest["documents"] if partition == "all" or d["partition"] == partition]
    by_layout = {}
    all_pairs = []

    for doc in docs:
        content = (dataset_dir / doc["file"]).read_bytes()
        result = extract(content, ocr=False)
        all_pairs.append((doc, result))
        by_layout.setdefault(doc["layout"], []).append((doc, result))

    def summarize(pairs):
        field_hits = Counter()
        exact_docs = 0
        item_count_hits = 0
        item_total_hits = 0
        tp = fp = fn = critical_passes = 0
        latencies = []

        for doc, res in pairs:
            values = res.get("values", {})
            expected = doc["expected"]
            correct = {k for k in FIELDS if expected.get(k) == values.get(k)}
            field_hits.update(correct)
            if len(correct) == len(FIELDS):
                exact_docs += 1

            extracted_items = res.get("line_items", [])
            exp_items = doc.get("expected_items", [])
            if len(extracted_items) == len(exp_items):
                item_count_hits += 1
                if all(
                    extracted_items[i].get("line_total") == exp_items[i]["line_total"]
                    for i in range(len(exp_items))
                ):
                    item_total_hits += 1

            routed = bool(res.get("error") or res.get("issues"))
            needs_review = doc["known_review"] or len(correct) != len(FIELDS)
            tp += int(routed and needs_review)
            fp += int(routed and not needs_review)
            fn += int((not routed) and needs_review)
            critical_passes += int((not routed) and (len(correct) != len(FIELDS) or doc["known_review"]))
            latencies.append(res.get("duration_ms", 0))

        n = len(pairs)
        total_ms = sum(latencies) or 1
        precision = round(tp / (tp + fp), 4) if (tp + fp) else None
        recall = round(tp / (tp + fn), 4) if (tp + fn) else None
        f1 = round(2 * precision * recall / (precision + recall), 4) if (precision and recall) else None
        return {
            "documents": n,
            "field_accuracy": round(sum(field_hits.values()) / (n * len(FIELDS)), 4) if n else 0.0,
            "per_field": {k: round(field_hits[k] / n, 4) if n else 0.0 for k in FIELDS},
            "exact_documents": round(exact_docs / n, 4) if n else 0.0,
            "line_item_count_accuracy": round(item_count_hits / n, 4) if n else 0.0,
            "line_item_total_accuracy": round(item_total_hits / n, 4) if n else 0.0,
            "review_precision": precision,
            "review_recall": recall,
            "review_f1": f1,
            "critical_errors_not_deferred": critical_passes,
            "latency_ms": {"p50": percentile(latencies, 0.5), "p95": percentile(latencies, 0.95)},
            "docs_per_min": round(n / (total_ms / 60_000), 1),
        }

    return {
        "partition": partition,
        "overall": summarize(all_pairs),
        "by_layout": {name: summarize(pairs) for name, pairs in sorted(by_layout.items())},
    }


def evaluate_northwind(external_dir: Path) -> dict:
    manifest_path = external_dir / "public_manifest.json"
    if not manifest_path.is_file():
        return {"error": "public_manifest.json not found"}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    northwind = manifest["datasets"][0]
    hits = Counter()
    item_hits = 0
    latencies = []
    n = len(northwind["records"])

    for rec in northwind["records"]:
        content = (external_dir / rec["file"]).read_bytes()
        res = extract(content, ocr=False)
        vals = res.get("values", {})
        if vals.get("order_number"):
            hits["order_number"] += 1
        if vals.get("issue_date"):
            hits["issue_date"] += 1
        if vals.get("supplier"):
            hits["supplier"] += 1
        if res.get("line_items"):
            item_hits += 1
        latencies.append(res.get("duration_ms", 0))

    total_ms = sum(latencies) or 1
    return {
        "dataset": northwind["name"],
        "license": northwind["license"],
        "documents": n,
        "order_number_rate": round(hits["order_number"] / n, 4) if n else 0.0,
        "issue_date_rate": round(hits["issue_date"] / n, 4) if n else 0.0,
        "supplier_rate": round(hits["supplier"] / n, 4) if n else 0.0,
        "line_items_detected_rate": round(item_hits / n, 4) if n else 0.0,
        "latency_ms": {"p50": percentile(latencies, 0.5), "p95": percentile(latencies, 0.95)},
        "docs_per_min": round(n / (total_ms / 60_000), 1),
    }


def main():
    parser = argparse.ArgumentParser(description="Run DocOps realistic PO benchmark.")
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--partition", choices=("all", "validation", "holdout"), default="all")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = {
        "northwind_apache2": evaluate_northwind(args.external_dir),
        "realistic_multi_vendor": evaluate_realistic(args.external_dir / "realistic_po", partition=args.partition),
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Benchmark report saved to {args.output}")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
