import csv
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from time import monotonic

from .domain import (
    ALLOWED_OCR_LANGUAGES, MAX_PAGES, MAX_POINTS, MAX_TEXT,
    field_lookup, normalize_label, normalize_value, parse, schema_fields,
)
from .limits import limit_worker

OCR_SECONDS = 8
OCR_TOTAL_SECONDS = 24
RASTER_SCALE = 3


class ProcessingError(Exception):
    pass


def ocr_lines(page, page_number, folder, deadline, *, recover_orientation, schema=None):
    command = os.environ.get("DOCOPS_TESSERACT") or shutil.which("tesseract")
    if not command:
        raise ProcessingError("ocr_unavailable")
    started = monotonic()
    if started >= deadline:
        raise ProcessingError("ocr_timeout")
    from PIL import Image, ImageOps

    deadline = min(deadline, started + OCR_SECONDS)
    raster = folder / "page.png"
    bitmap = page.render(scale=RASTER_SCALE, grayscale=True)
    try:
        image = ImageOps.autocontrast(bitmap.to_pil(), cutoff=1)
    finally:
        bitmap.close()
    image.save(raster)
    primary = read_ocr(command, raster, page_number, deadline, schema=schema)
    if not recover_orientation:
        return primary
    _, evidence, _ = parse(primary, schema=schema)
    darkest, lightest = image.getextrema()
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
            rotated = read_ocr(command, raster, page_number, deadline, schema=schema)
        except ProcessingError:
            break
        _, _, issues = parse(rotated, schema=schema)
        if not issues:
            # A retry must produce one coherent order within the original OCR budget.
            return [dict(line, rotation_degrees=angle) for line in rotated]
    return primary


def read_ocr(command, raster, page_number, deadline, *, schema=None):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ProcessingError("ocr_timeout")
    folder = raster.parent
    output = folder / "ocr.tsv"
    languages = os.environ.get("DOCOPS_OCR_LANGS", "eng")
    if languages not in ALLOWED_OCR_LANGUAGES:
        raise ProcessingError("ocr_language_unsupported")
    try:
        installed = subprocess.run(
            [command, "--list-langs"], capture_output=True, text=True,
            check=True, timeout=min(remaining, 3),
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        raise ProcessingError("ocr_unavailable") from None
    if not set(languages.split("+")).issubset(set(installed)):
        raise ProcessingError("ocr_language_missing")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ProcessingError("ocr_timeout")
    try:
        with output.open("wb") as stream:
            subprocess.run(
                [command, str(raster), "stdout", "-l", languages, "--psm", "6", "tsv"],
                stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                check=True, timeout=remaining,
            )
    except subprocess.TimeoutExpired:
        raise ProcessingError("ocr_timeout") from None
    except OSError:
        raise ProcessingError("ocr_unavailable") from None
    except subprocess.CalledProcessError:
        raise ProcessingError("ocr_failed") from None
    if output.stat().st_size > 256 * 1024:
        raise ProcessingError("text_limit")
    entries = defaultdict(list)
    boxes = {}
    with output.open(encoding="utf-8", errors="replace", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            key = tuple(row[column] for column in ("block_num", "par_num", "line_num"))
            if row["level"] == "4":
                boxes[key] = tuple(int(row[column]) for column in ("left", "top", "height"))
            elif row["level"] == "5" and row["text"].strip():
                entries[key].append((row["text"], float(row["conf"])))
    # A weak word can invalidate an otherwise legible amount or identifier.
    lines = [
        {"text": " ".join(word for word, _ in words), "page": page_number, "method": "ocr",
         "confidence": round(min(score for _, score in words), 1)}
        for words in entries.values()
    ]
    positions = [(key[0], boxes.get(key)) for key in entries]
    return join_stacked_fields(lines, positions, schema)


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
        matches[index] = dict(
            label_line, text=f'{label} {value_line["text"]}', layout="stacked",
            confidence=min(label_line["confidence"], value_line["confidence"]),
        )
        fields.add(field)
    if len(fields) < 2:
        return lines
    return [matches.get(index, line) for index, line in enumerate(lines)]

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
            finally:
                text_page.close()
            text_size += len(text)
            page_lines = [{"text": line, "page": number, "method": "native"}
                          for line in text.splitlines()]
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
