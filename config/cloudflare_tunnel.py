"""Opt-in Cloudflare Tunnel + Cloudflare Access configuration and process helper."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from config.db_profiles import _read_protected_file, _write_protected_file
from config.deployment import validate_allowed_hosts
from config.runtime_paths import APP_ROOT, get_data_dir


def default_tunnel_config_path(data_dir: Path | None = None) -> Path:
    root = data_dir if data_dir is not None else get_data_dir()
    return root / "config" / "cloudflare-tunnel.dpapi"


def load_tunnel_config(path: Path | None = None, *, include_token: bool = False) -> dict:
    """Load saved Cloudflare Tunnel config. Token is stripped unless include_token=True."""
    target = path if path is not None else default_tunnel_config_path()
    default = {
        "enabled": False,
        "mode": "named",
        "hostname": "",
        "require_cf_access": True,
        "cf_access_team_domain": "",
        "cf_access_aud": "",
        "has_token": False,
    }
    raw = _read_protected_file(target)
    if not raw:
        return {**default, "token": ""} if include_token else default
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        return {**default, "token": ""} if include_token else default
    token = str(data.get("token") or "")
    result = {
        "enabled": bool(data.get("enabled", False)),
        "mode": data.get("mode") if data.get("mode") in {"named", "quick"} else "named",
        "hostname": str(data.get("hostname") or "").strip(),
        "require_cf_access": bool(data.get("require_cf_access", True)),
        "cf_access_team_domain": str(data.get("cf_access_team_domain") or "").strip(),
        "cf_access_aud": str(data.get("cf_access_aud") or "").strip(),
        "has_token": bool(token),
    }
    if include_token:
        result["token"] = token
    return result


def save_tunnel_config(config: dict, path: Path | None = None) -> dict:
    """Validate and store Cloudflare Tunnel settings encrypted with Windows DPAPI."""
    target = path if path is not None else default_tunnel_config_path()
    mode = str(config.get("mode") or "named").strip().lower()
    if mode not in {"named", "quick"}:
        raise ValueError("Tunnel mode must be 'named' or 'quick'.")

    hostname = str(config.get("hostname") or "").strip()
    if mode == "named" and hostname:
        validate_allowed_hosts((hostname,))

    team_domain = str(config.get("cf_access_team_domain") or "").strip()
    if team_domain and not team_domain.startswith("https://"):
        raise ValueError("Cloudflare Access team domain must start with https://.")

    previous = load_tunnel_config(target, include_token=True)
    token = str(config.get("token") or "").strip()
    if not token and previous.get("token") and not config.get("clear_token"):
        token = previous["token"]

    stored = {
        "version": 1,
        "enabled": bool(config.get("enabled", False)),
        "mode": mode,
        "hostname": hostname,
        "require_cf_access": bool(config.get("require_cf_access", True)),
        "cf_access_team_domain": team_domain,
        "cf_access_aud": str(config.get("cf_access_aud") or "").strip(),
        "token": token,
    }
    payload = json.dumps(stored, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _write_protected_file(payload, target, "DocOps Cloudflare Tunnel")
    return {k: v for k, v in stored.items() if k not in {"token", "version"}} | {"has_token": bool(token)}


def clear_tunnel_config(path: Path | None = None) -> None:
    target = path if path is not None else default_tunnel_config_path()
    target.unlink(missing_ok=True)


def discover_cloudflared(app_root: Path | None = None, data_dir: Path | None = None) -> str:
    root = app_root if app_root is not None else APP_ROOT
    data = data_dir if data_dir is not None else get_data_dir()
    local_app = Path(os.environ.get("LOCALAPPDATA") or data.parent)
    candidates = [
        root.parent / "tools" / "cloudflared.exe",
        root / "tools" / "cloudflared.exe",
        data / "tools" / "cloudflared.exe",
        local_app / "DocOps" / "tools" / "cloudflared.exe",
        local_app / "AutoPack" / "tools" / "cloudflared.exe",
        Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
        Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("cloudflared") or ""


def verify_cloudflared_signature(exe_path: Path) -> bool:
    """Verify Authenticode signature on Windows before launching cloudflared.exe."""
    if os.name != "nt":
        return exe_path.is_file()
    if not exe_path.is_file():
        return False
    try:
        shell_exe = shutil.which("pwsh") or "powershell.exe"
        env = os.environ.copy()
        if Path(shell_exe).name.lower() == "powershell.exe":
            env.pop("PSModulePath", None)
        proc = subprocess.run(
            [
                shell_exe, "-NoProfile", "-NonInteractive", "-Command",
                f"$s = Get-AuthenticodeSignature -LiteralPath '{str(exe_path).replace(chr(39), chr(39)*2)}'; "
                "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'Cloudflare') { exit 0 } else { exit 1 }",
            ],
            capture_output=True, text=True, timeout=25, check=False, env=env,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def build_tunnel_launch(cloudflared_exe: str, local_port: int, config: dict) -> tuple[list[str], dict[str, str]]:
    """Build cloudflared arguments and environment without exposing tokens in argv.

    Only the local Django HTTP loopback endpoint is ever targeted; PostgreSQL ports
    are never exposed.
    """
    if not 1 <= int(local_port) <= 65535:
        raise ValueError("Invalid local HTTP port.")
    mode = config.get("mode", "named")
    env = {}
    if mode == "named":
        token = str(config.get("token") or "").strip()
        if not token:
            raise ValueError("A Cloudflare Tunnel token is required for named tunnel mode.")
        env["TUNNEL_TOKEN"] = token
        args = [cloudflared_exe, "tunnel", "--no-autoupdate", "--protocol", "http2", "run"]
        return args, env

    args = [
        cloudflared_exe, "tunnel", "--no-autoupdate", "--protocol", "http2",
        "--url", f"http://127.0.0.1:{int(local_port)}",
    ]
    return args, env
