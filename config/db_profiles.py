"""DPAPI-protected PostgreSQL connection profiles, diagnostics, and local detection."""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import subprocess
from ctypes import wintypes
from pathlib import Path
from time import monotonic
from uuid import uuid4

from config.deployment import is_allowed_database_host, is_loopback_host
from config.runtime_paths import get_data_dir

MAX_PROFILES = 5


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _windows_dpapi():
    if os.name != "nt":
        raise OSError("Windows DPAPI is only available on Windows.")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt.CryptProtectData.restype = wintypes.BOOL
    crypt.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt.CryptUnprotectData.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return crypt, kernel


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def _quarantine_unreadable(path: Path) -> Path | None:
    """Preserve ciphertext that the current Windows account cannot decrypt."""
    if not path.is_file():
        return None
    backup = path.with_name(f"{path.name}.unreadable-{uuid4().hex}")
    try:
        path.replace(backup)
    except OSError:
        return None
    return backup


def protect_bytes(payload: bytes, description: str = "DocOps Local Secret") -> bytes:
    if os.name != "nt":
        return payload
    crypt, kernel = _windows_dpapi()
    source, source_buffer = _blob(payload)
    protected = _DataBlob()
    if not crypt.CryptProtectData(
        ctypes.byref(source), description, None, None, None, 0x1, ctypes.byref(protected),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(protected.pbData, protected.cbData)
    finally:
        kernel.LocalFree(protected.pbData)
        del source_buffer


def unprotect_bytes(ciphertext: bytes) -> bytes:
    if os.name != "nt":
        return ciphertext
    crypt, kernel = _windows_dpapi()
    source, source_buffer = _blob(ciphertext)
    plain = _DataBlob()
    if not crypt.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(plain),
    ):
        raise OSError(ctypes.get_last_error(), "Windows DPAPI could not decrypt the protected file.")
    try:
        return ctypes.string_at(plain.pbData, plain.cbData)
    finally:
        kernel.LocalFree(plain.pbData)
        del source_buffer


def _write_protected_file(payload: bytes, path: Path, description: str) -> None:
    protected = protect_bytes(payload, description=description)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(protected)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read_protected_file(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    raw = path.read_bytes()
    try:
        return unprotect_bytes(raw)
    except OSError as exc:
        backup = _quarantine_unreadable(path)
        detail = f" Preserved original ciphertext as {backup.name}." if backup else ""
        raise OSError(
            f"Could not decrypt {path.name} with the current Windows account.{detail}"
        ) from exc


def default_profiles_path(data_dir: Path | None = None) -> Path:
    root = data_dir if data_dir is not None else get_data_dir()
    return root / "config" / "postgres-profiles.dpapi"


def load_or_create_local_secret_key(data_dir: Path | None = None) -> str:
    """Persist a unique local Django SECRET_KEY outside the repository and app bundle."""
    root = data_dir if data_dir is not None else get_data_dir()
    secret_path = root / "config" / "django-secret.dpapi"
    try:
        existing = _read_protected_file(secret_path)
        if existing:
            key = existing.decode("utf-8").strip()
            if len(key) >= 50:
                return key
    except OSError:
        pass
    new_key = secrets.token_urlsafe(48)
    _write_protected_file(new_key.encode("utf-8"), secret_path, "DocOps Django Secret Key")
    return new_key


def _normalize_profile(profile: dict) -> dict:
    host = str(profile.get("host") or "127.0.0.1").strip()
    port_raw = str(profile.get("port") or "5432").strip()
    dbname = str(profile.get("dbname") or "docops_qa").strip()
    user = str(profile.get("user") or "docops_qa").strip()
    password = str(profile.get("password") or "")
    sslmode = str(profile.get("sslmode") or ("prefer" if is_loopback_host(host) else "verify-full")).strip().lower()
    sslrootcert = str(profile.get("sslrootcert") or "").strip()
    name = str(profile.get("name") or f"{dbname} ({user}@{host}:{port_raw})").strip()[:80]

    try:
        port_num = int(port_raw)
    except ValueError as exc:
        raise ValueError("Port must be an integer between 1 and 65535.") from exc
    if not 1 <= port_num <= 65535:
        raise ValueError("Port must be an integer between 1 and 65535.")
    if not host or not is_allowed_database_host(host):
        raise ValueError("Host must be loopback, a private IPv4/IPv6 address, or a valid hostname.")
    if not dbname or not user:
        raise ValueError("Database name and user are required.")
    if sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        raise ValueError("Unsupported PostgreSQL sslmode.")
    if not is_loopback_host(host) and sslmode in {"disable", "allow"}:
        raise ValueError("Remote PostgreSQL connections require TLS (prefer/require/verify-ca/verify-full).")

    return {
        "id": str(profile.get("id") or uuid4().hex),
        "name": name,
        "host": host,
        "port": str(port_num),
        "dbname": dbname,
        "user": user,
        "password": password,
        "sslmode": sslmode,
        "sslrootcert": sslrootcert,
        "scope": "local" if is_loopback_host(host) else "external",
    }


def _decode_store(payload: bytes | None) -> dict:
    if not payload:
        return {"version": 1, "active_id": "", "profiles": []}
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("profiles"), list):
        raise ValueError("Invalid PostgreSQL profiles file format.")
    return {
        "version": 1,
        "active_id": str(data.get("active_id") or ""),
        "profiles": [item for item in data["profiles"] if isinstance(item, dict) and item.get("id")],
    }


def _save_store(store: dict, path: Path) -> None:
    payload = json.dumps(store, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _write_protected_file(payload, path, "DocOps PostgreSQL Profiles")


def list_profiles(path: Path | None = None) -> tuple[str, list[dict]]:
    """Return (active_id, sanitized_profiles) with passwords stripped."""
    target = path if path is not None else default_profiles_path()
    store = _decode_store(_read_protected_file(target))
    sanitized = [
        {k: v for k, v in item.items() if k != "password"}
        for item in store["profiles"]
    ]
    return store["active_id"], sanitized


def save_profile(profile: dict, *, set_active: bool = True, path: Path | None = None) -> dict:
    """Create or update a PostgreSQL profile and encrypt it with DPAPI."""
    target = path if path is not None else default_profiles_path()
    normalized = _normalize_profile(profile)
    store = _decode_store(_read_protected_file(target))
    existing = [item for item in store["profiles"] if item.get("id") != normalized["id"]]
    # If updating without a new password, preserve previous stored password.
    previous = next((item for item in store["profiles"] if item.get("id") == normalized["id"]), None)
    if previous and not normalized["password"] and previous.get("password"):
        normalized["password"] = previous["password"]
    profiles = [normalized, *existing][:MAX_PROFILES]
    active_id = normalized["id"] if set_active or not store["active_id"] else store["active_id"]
    if active_id not in {item["id"] for item in profiles}:
        active_id = profiles[0]["id"]
    _save_store({"version": 1, "active_id": active_id, "profiles": profiles}, target)
    return {k: v for k, v in normalized.items() if k != "password"}


def set_active_profile(profile_id: str, path: Path | None = None) -> bool:
    target = path if path is not None else default_profiles_path()
    store = _decode_store(_read_protected_file(target))
    if not any(item.get("id") == profile_id for item in store["profiles"]):
        return False
    store["active_id"] = profile_id
    _save_store(store, target)
    return True


def get_active_profile(path: Path | None = None) -> dict | None:
    target = path if path is not None else default_profiles_path()
    store = _decode_store(_read_protected_file(target))
    if not store["profiles"]:
        return None
    active_id = store["active_id"]
    match = next((item for item in store["profiles"] if item.get("id") == active_id), None)
    return match or store["profiles"][0]


def delete_profile(profile_id: str, path: Path | None = None) -> bool:
    target = path if path is not None else default_profiles_path()
    store = _decode_store(_read_protected_file(target))
    remaining = [item for item in store["profiles"] if item.get("id") != profile_id]
    if len(remaining) == len(store["profiles"]):
        return False
    if not remaining:
        target.unlink(missing_ok=True)
        return True
    active_id = store["active_id"]
    if active_id == profile_id:
        active_id = remaining[0]["id"]
    _save_store({"version": 1, "active_id": active_id, "profiles": remaining}, target)
    return True


def test_connection(profile: dict, *, timeout: int = 5) -> dict:
    """Validate a PostgreSQL connection without leaking credentials in diagnostics."""
    try:
        normalized = _normalize_profile(profile)
    except ValueError as exc:
        return {"ok": False, "category": "invalid_config", "message": str(exc), "latency_ms": 0}

    import psycopg

    started = monotonic()
    kwargs = {
        "host": normalized["host"],
        "port": int(normalized["port"]),
        "dbname": normalized["dbname"],
        "user": normalized["user"],
        "password": normalized["password"],
        "connect_timeout": timeout,
        "sslmode": normalized["sslmode"],
    }
    if normalized["sslrootcert"]:
        kwargs["sslrootcert"] = normalized["sslrootcert"]

    try:
        with psycopg.connect(**kwargs) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1, current_setting('server_version')")
                row = cur.fetchone()
        latency_ms = round((monotonic() - started) * 1000)
        version = str(row[1]).split()[0] if row and len(row) > 1 else ""
        return {
            "ok": True,
            "category": "ok",
            "server_version": version,
            "latency_ms": latency_ms,
            "message": f"Connected to PostgreSQL {version} in {latency_ms} ms.".strip(),
        }
    except Exception as exc:
        latency_ms = round((monotonic() - started) * 1000)
        text = str(exc).lower()
        if "password authentication failed" in text or "no password supplied" in text:
            category = "auth_failed"
            message = "Authentication failed. Check the PostgreSQL username and password."
        elif "does not exist" in text and "database" in text:
            category = "missing_db"
            message = f"Database '{normalized['dbname']}' does not exist on {normalized['host']}:{normalized['port']}."
        elif "ssl" in text or "certificate" in text:
            category = "tls_error"
            message = "TLS certificate validation failed. Check SSL mode and root certificate path."
        elif "connection refused" in text or "could not connect" in text or "timeout" in text:
            category = "unreachable"
            message = (
                f"PostgreSQL is not reachable at {normalized['host']}:{normalized['port']}. "
                "Verify that the PostgreSQL service is running."
            )
        else:
            category = "connection_error"
            message = "PostgreSQL connection failed. Check host, port, database name, and credentials."
        return {"ok": False, "category": category, "message": message, "latency_ms": latency_ms}


def detect_local_postgres() -> dict:
    """Detect local PostgreSQL installations and listening loopback ports (non-destructive)."""
    installations = []
    if os.name == "nt":
        base = Path(r"C:\Program Files\PostgreSQL")
        if base.is_dir():
            for entry in sorted(base.iterdir(), reverse=True):
                bin_dir = entry / "bin"
                if (bin_dir / "pg_ctl.exe").is_file() or (bin_dir / "psql.exe").is_file():
                    installations.append({"version": entry.name, "bin": str(bin_dir)})

    listening_ports = []
    for port in (5432, 5433, 56438):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.35):
                listening_ports.append(port)
        except OSError:
            pass

    services = []
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["sc", "query", "type=", "service", "state=", "all"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=4, check=False,
            )
            current_name = ""
            for line in (proc.stdout or "").splitlines():
                stripped = line.strip()
                if stripped.startswith("SERVICE_NAME:"):
                    current_name = stripped.split(":", 1)[1].strip()
                elif stripped.startswith("STATE") and current_name and "postgres" in current_name.lower():
                    state = "RUNNING" if "RUNNING" in stripped else "STOPPED"
                    services.append({"name": current_name, "state": state})
                    current_name = ""
        except (OSError, subprocess.SubprocessError):
            pass

    return {
        "installations": installations,
        "listening_ports": listening_ports,
        "services": services,
    }
