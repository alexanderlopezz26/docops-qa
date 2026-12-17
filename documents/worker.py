import json
import os
import re
import sys
from pathlib import Path
from time import monotonic

from .domain import (
    ALLOWED_OCR_LANGUAGES, MAX_PAGES, MAX_POINTS, MAX_TEXT,
    field_lookup, normalize_label, normalize_value, parse, schema_fields,
)
from .limits import limit_worker
from .ocr_engines import OCREngineError, get_ocr_engine

OCR_SECONDS = 8
OCR_TOTAL_SECONDS = 24
RASTER_SCALE = 3


class ProcessingError(Exception):
    pass


def ocr_lines(page, page_number, folder, deadline, *, recover_orientation, schema=None):
    engine = get_ocr_engine()
    if not engine.is_available():
        raise ProcessingError("ocr_unavailable")
    started = monotonic()
    if started >= deadline:
        raise ProcessingError("ocr_timeout")
    from PIL import Image, ImageFilter, ImageOps

    deadline = min(deadline, started + OCR_SECONDS)
    raster = folder / "page.png"
    bitmap = page.render(scale=RASTER_SCALE, grayscale=True)
    try:
        image = ImageOps.autocontrast(bitmap.to_pil(), cutoff=1)
        darkest, lightest = image.getextrema()
        # Apply gentle sharpening only on low-contrast scans to keep crisp scans untouched.
        if lightest - darkest < 180 and darkest != lightest:
            image = image.filter(ImageFilter.SHARPEN)
    finally:
        bitmap.close()
    image.save(raster)
    primary = read_ocr(engine, raster, page_number, deadline, schema=schema)
    if not recover_orientation:
        return primary
    _, evidence, _ = parse(primary, schema=schema)
    # Keep the first reading if it found any field evidence, including invalid values.
    if any(evidence.values()) or darkest == lightest:
        return primary

    for angle, operation in (
        (180, Image.Transpose.ROTATE_180),
        (90, Image.Transpose.ROTATE_90),
        (270, Image.Transpose.ROTATE_270),
    ):
        if monotonic() >= deadline:
            break
        image.transpose(operation).save(raster)
        try:
            rotated = read_ocr(engine, raster, page_number, deadline, schema=schema)
        except ProcessingError:
            break
        _, _, issues = parse(rotated, schema=schema)
        if not issues:
            # A retry must produce one coherent order within the original OCR budget.
            return [dict(line, rotation_degrees=angle) for line in rotated]
    return primary


def read_ocr(engine, raster, page_number, deadline, *, schema=None):
    languages = os.environ.get("DOCOPS_OCR_LANGS", "eng")
    if languages not in ALLOWED_OCR_LANGUAGES:
        raise ProcessingError("ocr_language_unsupported")
    try:
        lines, positions = engine.run_tsv(raster, page_number, languages, deadline, psm="6")
    except OCREngineError as err:
        raise ProcessingError(str(err)) from None

    joined = join_stacked_fields(lines, positions, schema)
    # Multi-PSM fallback for multi-column / tabular scans when PSM 6 finds < 2 fields.
    if engine.name == "tesseract" and (deadline - monotonic()) > 2.0:
        vals, _, _ = parse(joined, schema=schema)
        if len(vals) < 2:
            try:
                alt_lines, alt_positions = engine.run_tsv(raster, page_number, languages, deadline, psm="4")
                alt_joined = join_stacked_fields(alt_lines, alt_positions, schema)
                alt_vals, _, _ = parse(alt_joined, schema=schema)
                if len(alt_vals) > len(vals):
                    return alt_joined
            except OCREngineError:
                pass
    return joined


def join_stacked_fields(lines, positions, schema=None):
    matches = {}
    fields = set()
    lookup = field_lookup(schema)
    specs = {item["key"]: item for item in schema_fields(schema)}
    for index, (label_line, value_line) in enumerate(zip(lines, lines[1:])):
        label = label_line["text"].rstrip()
        if not label.endswith(":"):
            continue
        field = lookup.get(normalize_label(label[:-1]))
        # A free-form supplier or an isolated number is too weak to establish a layout.
        date_order = schema.get("date_order", "dmy") if isinstance(schema, dict) else "dmy"
        if (field is None or field == "supplier"
                or normalize_value(
                    field, value_line["text"], specs[field].get("data_type"), date_order=date_order,
                ) is None):
            continue
        block, label_box = positions[index]
        next_block, value_box = positions[index + 1]
        if block != next_block or label_box is None or value_box is None:
            continue
        left, top, height = label_box
        value_left, value_top, value_height = value_box
        line_height = max(height, value_height)
        if not (0 <= value_top - (top + height) <= line_height
                and abs(value_left - left) <= line_height / 2):
            continue
        merged = dict(
            label_line,
            text=f'{label} {value_line["text"]}',
            layout="stacked",
            confidence=min(label_line["confidence"], value_line["confidence"]),
        )
        if "bbox" in label_line and "bbox" in value_line:
            lb, vb = label_line["bbox"], value_line["bbox"]
            merged["bbox"] = [min(lb[0], vb[0]), min(lb[1], vb[1]), max(lb[2], vb[2]), max(lb[3], vb[3])]
        matches[index] = merged
        fields.add(field)
    if len(fields) < 2:
        return lines
    return [matches.get(index, line) for index, line in enumerate(lines)]


def extract_native_spatial_lines(text_page, page_number, page_w, page_h):
    """Extract native PDF lines using PDFium text rects with normalized [x0, y0, x1, y1] coordinates."""
    if not hasattr(text_page, "count_rects"):
        return []
    rect_count = text_page.count_rects()
    if rect_count <= 0 or page_w <= 0 or page_h <= 0:
        return []

    raw_rects = []
    for idx in range(rect_count):
        left, bottom, right, top = text_page.get_rect(idx)
        text = " ".join(text_page.get_text_bounded(left, bottom, right, top).split())
        if not text:
            continue
        y0 = max(0.0, page_h - top)
        y1 = min(float(page_h), page_h - bottom)
        raw_rects.append({
            "text": text,
            "x0": left,
            "y0": y0,
            "x1": right,
            "y1": y1,
            "y_mid": (y0 + y1) / 2.0,
            "height": max(4.0, y1 - y0),
        })

    if not raw_rects:
        return []

    raw_rects.sort(key=lambda item: (round(item["y_mid"], 1), item["x0"]))
    rows = []
    for rect in raw_rects:
        placed = False
        for row in reversed(rows[-4:]):
            tol = max(rect["height"], row["avg_h"]) * 0.65
            if abs(rect["y_mid"] - row["y_mid"]) <= tol:
                row["rects"].append(rect)
                n = len(row["rects"])
                row["y_mid"] = (row["y_mid"] * (n - 1) + rect["y_mid"]) / n
                row["avg_h"] = (row["avg_h"] * (n - 1) + rect["height"]) / n
                placed = True
                break
        if not placed:
            rows.append({"y_mid": rect["y_mid"], "avg_h": rect["height"], "rects": [rect]})

    rows.sort(key=lambda row: row["y_mid"])
    lines = []
    for row in rows:
        ordered = sorted(row["rects"], key=lambda item: item["x0"])
        segments = [
            {
                "text": item["text"],
                "bbox": [
                    round(max(0.0, item["x0"] / page_w), 4),
                    round(max(0.0, item["y0"] / page_h), 4),
                    round(min(1.0, item["x1"] / page_w), 4),
                    round(min(1.0, item["y1"] / page_h), 4),
                ],
            }
            for item in ordered
        ]
        full_bbox = [
            min(seg["bbox"][0] for seg in segments),
            min(seg["bbox"][1] for seg in segments),
            max(seg["bbox"][2] for seg in segments),
            max(seg["bbox"][3] for seg in segments),
        ]
        lines.append({
            "text": " ".join(seg["text"] for seg in segments),
            "page": page_number,
            "method": "native",
            "bbox": full_bbox,
            "segments": segments,
        })
    return lines


def examine(folder, mode, page_number, schema=None):
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    try:
        pdf = pdfium.PdfDocument(folder / "source.pdf")
    except pdfium.PdfiumError as error:
        code = "encrypted_pdf" if error.err_code == raw.FPDF_ERR_PASSWORD else "invalid_pdf"
        return {"error": code}
    try:
        if raw.FPDF_GetSecurityHandlerRevision(pdf) >= 0:
            return {"error": "encrypted_pdf"}
        return read_pages(pdf, folder, mode, page_number, schema)
    finally:
        pdf.close()


def read_pages(pdf, folder, mode, selected, schema=None):
    count = len(pdf)
    if not 1 <= count <= MAX_PAGES:
        return {"error": "page_limit"}
    if mode == "preview" and not 1 <= selected <= count:
        return {"error": "invalid_page"}
    text_size = 0
    lines = []
    methods = set()
    ocr_error = ""
    deadline = monotonic() + OCR_TOTAL_SECONDS
    pages = [selected] if mode == "preview" else range(1, count + 1)
    for number in pages:
        page = pdf[number - 1]
        try:
            width, height = page.get_size()
            if not (0 < width <= MAX_POINTS and 0 < height <= MAX_POINTS):
                return {"error": "dimension_limit"}
            if mode == "preview":
                bitmap = page.render(scale=1.25)
                try:
                    bitmap.to_pil().save(folder / "preview.png")
                finally:
                    bitmap.close()
                return {"page_count": count}
            text_page = page.get_textpage()
            try:
                if text_page.count_chars() > MAX_TEXT - text_size:
                    return {"error": "text_limit"}
                text = text_page.get_text_bounded()
                spatial = extract_native_spatial_lines(text_page, number, width, height)
            finally:
                text_page.close()
            text_size += len(text)
            page_lines = spatial or [
                {"text": line, "page": number, "method": "native"}
                for line in text.splitlines()
            ]
            # Decide per page so a native cover can coexist with scanned order lines.
            if mode == "extract" and len(re.findall(r"\w", text)) < 35 and not ocr_error:
                try:
                    page_lines = ocr_lines(
                        page, number, folder, deadline,
                        recover_orientation=count == 1, schema=schema,
                    ) or page_lines
                    methods.add("ocr")
                except ProcessingError as error:
                    ocr_error = str(error)
            lines.extend(page_lines)
            methods.update(line["method"] for line in page_lines)
        finally:
            page.close()
    if sum(len(line["text"]) for line in lines) > MAX_TEXT:
        return {"error": "text_limit"}
    return {"lines": lines, "page_count": count, "method": "+".join(sorted(methods)) or "native",
            "ocr_error": ocr_error}


def main():
    folder = Path(sys.argv[1])
    try:
        limit_worker()
    except OSError:
        result = {"error": "worker_limits_unavailable"}
    else:
        try:
            schema_path = folder / "template-schema.json"
            schema = json.loads(schema_path.read_text(encoding="utf-8")) if schema_path.is_file() else None
            result = examine(folder, sys.argv[2], int(sys.argv[3]), schema)
        except MemoryError:
            result = {"error": "memory_limit"}
        except Exception:
            result = {"error": "worker_failed"}
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
