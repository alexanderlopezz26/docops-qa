import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from documents.domain import FIELDS, OCR_THRESHOLD, parse
from documents.extraction import extract, run_worker

THRESHOLDS = (0, 55, 70, 85)
CLEAN = {"native", "scan", "mixed"}


def percentile(samples, level):
    if not samples:
        return None
    return sorted(samples)[math.ceil(len(samples) * level) - 1]


def ratio(numerator, denominator):
    return {
        "numerator": numerator, "denominator": denominator,
        "rate": round(numerator / denominator, 5) if denominator else None,
    }


def is_deferred(result):
    return bool(result.get("error") or result["issues"])


def score(pairs):
    field_hits = Counter()
    all_hits = review = failed = ocr_issue = known = known_routed = 0
    true_positive = false_positive = false_negative = critical_passes = 0
    latencies = []
    for row, result in pairs:
        values = result.get("values", {})
        correct = {key for key in FIELDS if row["expected"][key] == values.get(key)}
        field_hits.update(correct)
        all_hits += len(correct) == len(FIELDS)
        failed += bool(result.get("error"))
        ocr_issue += bool(result.get("ocr_error"))
        routed = is_deferred(result)
        review += routed and not result.get("error", False)
        known += row["known_review"]
        known_routed += row["known_review"] and routed
        needs_review = row["known_review"] or len(correct) != len(FIELDS)
        true_positive += routed and needs_review
        false_positive += routed and not needs_review
        false_negative += not routed and needs_review
        critical_passes += not routed and len(correct) != len(FIELDS)
        latencies.append(result["duration_ms"])
    count = len(pairs)
    return {
        "documents": count,
        "field_accuracy": ratio(sum(field_hits.values()), count * len(FIELDS)),
        "per_field": {key: ratio(field_hits[key], count) for key in FIELDS},
        "exact_documents": ratio(all_hits, count),
        "review_precision": ratio(true_positive, true_positive + false_positive),
        "review_recall": ratio(true_positive, true_positive + false_negative),
        "known_defect_recall": ratio(known_routed, known),
        "review_queue_rate": ratio(review, count),
        "exception_rate": ratio(review + failed, count),
        "processing_failure_rate": ratio(failed, count),
        "ocr_error_rate": ratio(ocr_issue, count),
        "critical_errors_not_deferred": critical_passes,
        "required_review_not_deferred": false_negative,
        "latency_ms": {"p50": percentile(latencies, .5), "p95": percentile(latencies, .95)},
    }


def inputs(directory, partition):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    rows = [row for row in manifest["documents"] if row["partition"] == partition]
    if not rows:
        raise ValueError(f"Empty partition {partition}")
    unique = []
    duplicates = 0
    for row in rows:
        content = (directory / row["file"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != row["sha256"]:
            raise ValueError(f"Checksum changed for {row['id']}")
        if "duplicate_of" in row:
            duplicates += 1
        else:
            unique.append((row, content))
    return manifest["seed"], unique, duplicates


def evaluate(directory, partition, confidence=OCR_THRESHOLD):
    seed, sources, duplicates = inputs(directory, partition)
    output = {"seed": seed, "partition": partition, "duplicates_excluded": duplicates,
              "confidence_floor": confidence, "methods": {}}
    for name, ocr in (("native", False), ("native_plus_ocr", True)):
        pairs = [(row, extract(content, ocr=ocr, confidence_floor=confidence))
                 for row, content in sources]
        output["methods"][name] = {
            "all": score(pairs),
            "clean_supported": score([pair for pair in pairs if pair[0]["scenario"] in CLEAN]),
            "by_scenario": {
                scenario: score([pair for pair in pairs if pair[0]["scenario"] == scenario])
                for scenario in sorted({row["scenario"] for row, _ in sources})
            },
        }
    return output


def calibrate(directory):
    seed, sources, duplicates = inputs(directory, "calibration")
    raw = [(row, run_worker(content, "extract")[0]) for row, content in sources]
    report = {}
    for threshold in THRESHOLDS:
        pairs = []
        for row, result in raw:
            candidate = dict(result, duration_ms=0)
            if "error" not in candidate:
                values, _, issues = parse(candidate.pop("lines"), confidence_floor=threshold)
                if candidate.get("ocr_error"):
                    issues.append({"field": "", "code": candidate["ocr_error"]})
                candidate.update(values=values, issues=issues)
            pairs.append((row, candidate))
        report[threshold] = score(pairs)
        del report[threshold]["latency_ms"]

    # Prioritize correct routing, then avoid unnecessary review. Retain the strongest tied cutoff.
    selected = min(THRESHOLDS, key=lambda floor: (
        report[floor]["required_review_not_deferred"],
        report[floor]["review_queue_rate"]["numerator"], -floor,
    ))
    return {"seed": seed, "partition": "calibration", "duplicates_excluded": duplicates,
            "selected": selected, "thresholds": report}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate automatic extraction and review routing.")
    parser.add_argument("--dataset", type=Path, default=Path("data/generated"))
    parser.add_argument("--partition", choices=("development", "calibration", "test"), required=True)
    parser.add_argument("--confidence", type=int, default=OCR_THRESHOLD, choices=range(101), metavar="0..100")
    parser.add_argument("--calibrate", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.calibrate and args.partition != "calibration":
        parser.error("--calibrate requires --partition calibration")
    result = calibrate(args.dataset) if args.calibrate else evaluate(args.dataset, args.partition, args.confidence)
    payload = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
        print(f"Report written to {args.output}")
    else:
        print(payload, end="")
