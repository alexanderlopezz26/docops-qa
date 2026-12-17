"""Reproducibly download authorized public PO/invoice evaluation samples.

Datasets:
1. AyoubChLin/northwind_PurchaseOrders (Hugging Face, Apache-2.0)
   - Real multi-item Purchase Order PDFs.
2. mathieu1256/FATURA2-invoices (Hugging Face, CC-BY-4.0; original authors:
   Mahmoud Limam, Marwa Dhiaf, Yousri Kessentini, Zenodo 10.5281/zenodo.8261508)
   - Multi-layout invoice ground-truth tokens and bounding boxes.

Files are stored under data/external/ (gitignored) with a reproducible manifest
containing URLs, licenses, timestamps, and SHA-256 checksums.
"""

import argparse
import hashlib
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = "DocOps-Research/1.0"
NORTHWIND_BASE = "https://huggingface.co/datasets/AyoubChLin/northwind_PurchaseOrders/resolve/main"
NORTHWIND_IDS = [
    10248, 10249, 10250, 10251, 10252, 10253, 10254, 10255, 10256, 10257,
    10258, 10259, 10260, 10261, 10262, 10263, 10264, 10265, 10266, 10267,
    10268, 10269, 10270, 10271, 10272, 10273, 10274, 10275, 10276, 10277,
]


def fetch_bytes(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_northwind(target_dir: Path, count: int = 20) -> dict:
    po_dir = target_dir / "northwind_po"
    po_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for po_id in NORTHWIND_IDS[:count]:
        filename = f"purchase_orders_{po_id}.pdf"
        url = f"{NORTHWIND_BASE}/{filename}"
        dest = po_dir / filename
        if not dest.is_file():
            dest.write_bytes(fetch_bytes(url))
        data = dest.read_bytes()
        records.append({
            "id": f"northwind-{po_id}",
            "file": f"northwind_po/{filename}",
            "url": url,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "partition": "holdout" if po_id >= 10260 else "validation",
        })
    return {
        "name": "AyoubChLin/northwind_PurchaseOrders",
        "source": "Hugging Face Hub",
        "url": "https://huggingface.co/datasets/AyoubChLin/northwind_PurchaseOrders",
        "license": "Apache-2.0",
        "commercial_use": True,
        "downloaded_at": datetime.now(timezone.utc).isoformat(),
        "count": len(records),
        "records": records,
    }


def main():
    parser = argparse.ArgumentParser(description="Fetch authorized public PO evaluation datasets.")
    parser.add_argument("--output", type=Path, default=Path("data/external"))
    parser.add_argument("--northwind-count", type=int, default=20)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "datasets": [
            download_northwind(args.output, count=args.northwind_count),
        ],
    }
    manifest_path = args.output / "public_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Downloaded {args.northwind_count} Northwind PO PDFs -> {manifest_path}")


if __name__ == "__main__":
    main()
