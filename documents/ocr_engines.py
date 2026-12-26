"""Pluggable local OCR engine adapters for DocOps.

Default engine is Tesseract (Apache-2.0, zero Python framework bloat, fits within
the 512 MiB worker Job Object bound). An optional RapidOCR (ONNX PP-OCRv4,
Apache-2.0) adapter is supported when installed, avoiding vendor lock-in.
"""

import csv
import os
import shutil
import subprocess
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from time import monotonic

from .domain import ALLOWED_OCR_LANGUAGES


class OCREngineError(Exception):
    pass


@lru_cache(maxsize=8)
def _installed_tesseract_langs(command: str) -> frozenset[str]:
    output = subprocess.run(
        [command, "--list-langs"],
        capture_output=True, text=True, check=True,
        timeout=3,
    ).stdout.splitlines()
    return frozenset(line.strip() for line in output if line.strip())


class TesseractEngine:
    name = "tesseract"

    def __init__(self, command: str | None = None):
        self.command = command or os.environ.get("DOCOPS_TESSERACT") or shutil.which("tesseract")

    def is_available(self) -> bool:
        return bool(self.command)

    def _check_languages(self, languages: str, remaining: float) -> None:
        if languages not in ALLOWED_OCR_LANGUAGES:
            raise OCREngineError("ocr_language_unsupported")
        if remaining <= 0:
            raise OCREngineError("ocr_timeout")
        try:
            installed = _installed_tesseract_langs(self.command)
        except (OSError, subprocess.SubprocessError):
            _installed_tesseract_langs.cache_clear()
            raise OCREngineError("ocr_unavailable") from None
        if not set(languages.split("+")).issubset(installed):
            raise OCREngineError("ocr_language_missing")

    def run_tsv(self, raster: Path, page_number: int, languages: str, deadline: float, *, psm: str = "6"):
        if not self.command:
            raise OCREngineError("ocr_unavailable")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise OCREngineError("ocr_timeout")
        self._check_languages(languages, remaining)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise OCREngineError("ocr_timeout")

        output = raster.parent / f"ocr_psm{psm}.tsv"
        try:
            with output.open("wb") as stream:
                subprocess.run(
                    [self.command, str(raster), "stdout", "-l", languages, "--psm", psm, "tsv"],
                    stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                    check=True, timeout=remaining,
                )
        except subprocess.TimeoutExpired:
            raise OCREngineError("ocr_timeout") from None
        except OSError:
            raise OCREngineError("ocr_unavailable") from None
        except subprocess.CalledProcessError:
            raise OCREngineError("ocr_failed") from None

        if output.stat().st_size > 256 * 1024:
            raise OCREngineError("text_limit")

        entries = defaultdict(list)
        boxes = {}
        page_w = page_h = 0
        with output.open(encoding="utf-8", errors="replace", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            if not reader.fieldnames or "level" not in reader.fieldnames or "text" not in reader.fieldnames:
                raise OCREngineError("ocr_failed")
            for row in reader:
                if row["level"] == "1":
                    page_w = max(page_w, int(row.get("width") or 0))
                    page_h = max(page_h, int(row.get("height") or 0))
                key = tuple(row[column] for column in ("block_num", "par_num", "line_num"))
                if row["level"] == "4":
                    boxes[key] = tuple(int(row[column]) for column in ("left", "top", "width", "height"))
                elif row["level"] == "5" and row["text"].strip():
                    entries[key].append((row["text"], float(row["conf"])))

        lines = []
        positions = []
        for key, words in entries.items():
            box = boxes.get(key)
            line = {
                "text": " ".join(word for word, _ in words),
                "page": page_number,
                "method": "ocr",
                "confidence": round(min(score for _, score in words), 1),
            }
            if box and page_w > 0 and page_h > 0:
                left, top, width, height = box
                line["bbox"] = [
                    round(max(0.0, left / page_w), 4),
                    round(max(0.0, top / page_h), 4),
                    round(min(1.0, (left + width) / page_w), 4),
                    round(min(1.0, (top + height) / page_h), 4),
                ]
            lines.append(line)
            positions.append((key[0], (box[0], box[1], box[3]) if box else None))
        return lines, positions


class RapidOCREngine:
    """Optional Apache-2.0 ONNX PP-OCR adapter when rapidocr_onnxruntime is installed."""

    name = "rapidocr"

    def is_available(self) -> bool:
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True
        except ImportError:
            return False

    def run_tsv(self, raster: Path, page_number: int, languages: str, deadline: float, *, psm: str = "6"):
        if monotonic() >= deadline:
            raise OCREngineError("ocr_timeout")
        try:
            from PIL import Image
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            raise OCREngineError("ocr_unavailable") from None

        with Image.open(raster) as img:
            page_w, page_h = img.size
        ocr = RapidOCR()
        result, _ = ocr(str(raster))
        lines = []
        positions = []
        for idx, item in enumerate(result or []):
            poly, text, conf = item
            xs = [pt[0] for pt in poly]
            ys = [pt[1] for pt in poly]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            line = {
                "text": str(text).strip(),
                "page": page_number,
                "method": "ocr",
                "confidence": round(float(conf) * 100.0, 1),
                "bbox": [
                    round(max(0.0, x0 / page_w), 4),
                    round(max(0.0, y0 / page_h), 4),
                    round(min(1.0, x1 / page_w), 4),
                    round(min(1.0, y1 / page_h), 4),
                ],
            }
            lines.append(line)
            positions.append((str(idx), (int(x0), int(y0), max(1, int(y1 - y0)))))
        return lines, positions


def get_ocr_engine():
    preference = (os.environ.get("DOCOPS_OCR_ENGINE") or "tesseract").strip().lower()
    if preference == "rapidocr":
        engine = RapidOCREngine()
        if engine.is_available():
            return engine
    if preference == "auto":
        tess = TesseractEngine()
        if tess.is_available():
            return tess
        rapid = RapidOCREngine()
        if rapid.is_available():
            return rapid
        return tess
    return TesseractEngine()
