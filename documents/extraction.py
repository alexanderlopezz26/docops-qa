import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .domain import ALLOWED_OCR_LANGUAGES, PDF_LIMIT, extract_line_items, parse, validate

WORKER_SECONDS = 35
ROOT = Path(__file__).resolve().parent.parent


def run_worker(content, mode, *, page=1, schema=None):
    if len(content) > PDF_LIMIT:
        return {"error": "file_too_large"}, None
    allowed = {"path", "systemroot", "windir", "temp", "tmp", "tmpdir",
               "docops_tesseract", "docops_ocr_langs", "docops_ocr_engine", "tessdata_prefix", "ld_library_path"}
    env = {key: value for key, value in os.environ.items() if key.lower() in allowed}
    env["OMP_THREAD_LIMIT"] = "1"
    languages = schema.get("ocr_languages", "eng") if isinstance(schema, dict) else "eng"
    if languages not in ALLOWED_OCR_LANGUAGES:
        return {"error": "ocr_language_unsupported"}, None
    env["DOCOPS_OCR_LANGS"] = languages
    with TemporaryDirectory(prefix="docops-") as directory:
        folder = Path(directory)
        (folder / "source.pdf").write_bytes(content)
        if schema is not None:
            (folder / "template-schema.json").write_text(
                json.dumps(schema, ensure_ascii=False, separators=(",", ":")), encoding="utf-8",
            )
        with subprocess.Popen(
            [sys.executable, "-m", "documents.worker", directory, mode, str(page)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        ) as child:
            try:
                child.wait(timeout=WORKER_SECONDS)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    child.kill()
                else:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                child.wait()
                return {"error": "worker_timeout"}, None
        metadata = folder / "result.json"
        if child.returncode or not metadata.is_file():
            return {"error": "worker_failed"}, None
        result = json.loads(metadata.read_text(encoding="utf-8"))
        image = folder / "preview.png"
        return result, image.read_bytes() if mode == "preview" and image.is_file() else None


def extract(content, *, ocr=True, confidence_floor=None, template=None):
    started = monotonic()
    try:
        result, _ = run_worker(content, "extract" if ocr else "native", schema=template)
    except (OSError, ValueError):
        result = {"error": "worker_failed"}
    if "error" not in result:
        arguments = {} if confidence_floor is None else {"confidence_floor": confidence_floor}
        raw_lines = result.pop("lines")
        values, evidence, issues = parse(raw_lines, schema=template, **arguments)
        line_items = extract_line_items(raw_lines)
        if line_items:
            existing_codes = {(item["field"], item["code"]) for item in issues}
            for extra in validate(values, schema=template, line_items=line_items):
                if (extra["field"], extra["code"]) not in existing_codes:
                    issues.append(extra)
        if result.get("ocr_error"):
            issues.append({"field": "", "code": result["ocr_error"]})
        result.update(
            values=values,
            evidence=evidence,
            issues=issues,
            line_items=line_items,
            raw_lines=[{"text": ln.get("text", ""), "page": ln.get("page", 1)} for ln in raw_lines[:40]],
        )
    result["duration_ms"] = round((monotonic() - started) * 1000)
    return result
