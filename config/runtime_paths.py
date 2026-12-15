"""Resolve persistent data, log and configuration directories outside the app bundle."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent


def get_data_dir(environ=None) -> Path:
    """Return the persistent user data directory, separated from the portable app folder."""
    env = os.environ if environ is None else environ
    configured = (env.get("DOCOPS_DATA_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()

    if os.name == "nt":
        local_app_data = (env.get("LOCALAPPDATA") or "").strip()
        if local_app_data and not (APP_ROOT / ".git").exists():
            return Path(local_app_data) / "DocOps" / "data"

    return APP_ROOT / ".runtime"


def ensure_data_layout(data_dir: Path | None = None) -> dict[str, Path]:
    root = data_dir if data_dir is not None else get_data_dir()
    paths = {
        "root": root,
        "config": root / "config",
        "logs": root / "logs",
        "tools": root / "tools",
    }
    for folder in paths.values():
        folder.mkdir(parents=True, exist_ok=True)
    return paths


def is_writable_directory(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".docops-write-test-{secrets.token_hex(6)}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def discover_tesseract(app_root: Path | None = None, data_dir: Path | None = None, environ=None) -> tuple[str, str]:
    """Return (tesseract_exe, tessdata_dir) if found in env, portable bundle, or standard paths."""
    import shutil

    env = os.environ if environ is None else environ
    configured = (env.get("DOCOPS_TESSERACT") or "").strip()
    tessdata_env = (env.get("TESSDATA_PREFIX") or "").strip()
    if configured and Path(configured).is_file():
        return configured, tessdata_env

    root = app_root if app_root is not None else APP_ROOT
    data = data_dir if data_dir is not None else get_data_dir(env)
    candidates = [
        root.parent / "tools" / "tesseract" / "tesseract.exe",
        root / "tools" / "tesseract" / "tesseract.exe",
        data / "tools" / "tesseract" / "tesseract.exe",
        root / ".runtime" / "ocr" / "Library" / "bin" / "tesseract.exe",
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            tessdata = tessdata_env
            if not tessdata:
                for rel in (candidate.parent / "tessdata", candidate.parent.parent / "share" / "tessdata",
                            candidate.parent.parent.parent / "share" / "tessdata"):
                    if rel.is_dir():
                        tessdata = str(rel)
                        break
            return str(candidate), tessdata

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path, tessdata_env
    return "", tessdata_env
