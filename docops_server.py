"""Production-grade local/portable Waitress WSGI server and CLI bridge for DocOps QA."""
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import random
import secrets
import signal
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.cloudflare_tunnel import (  # noqa: E402
    clear_tunnel_config,
    discover_cloudflared,
    load_tunnel_config,
    save_tunnel_config,
)
from config.db_profiles import (  # noqa: E402
    delete_profile,
    detect_local_postgres,
    ensure_managed_local_postgres,
    get_active_profile,
    list_profiles,
    load_or_create_local_secret_key,
    save_profile,
    set_active_profile,
    stop_managed_local_postgres,
    test_connection,
)
from config.deployment import is_loopback_host  # noqa: E402
from config.runtime_paths import (  # noqa: E402
    discover_tesseract,
    ensure_data_layout,
    get_data_dir,
    is_writable_directory,
)


def _apply_runtime_environment(data_dir: Path, *, remote_host: str = "") -> dict:
    """Populate environment variables from saved local profiles without overriding explicit env."""
    layout = ensure_data_layout(data_dir)
    os.environ["DOCOPS_DATA_DIR"] = str(layout["root"])
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("DOCOPS_DEPLOYMENT_MODE", "local")

    if not os.environ.get("DOCOPS_SECRET_KEY"):
        os.environ["DOCOPS_SECRET_KEY"] = load_or_create_local_secret_key(layout["root"])

    if not os.environ.get("DOCOPS_TESSERACT"):
        tess_exe, tessdata = discover_tesseract(BASE_DIR, layout["root"])
        if tess_exe:
            os.environ["DOCOPS_TESSERACT"] = tess_exe
        if tessdata and not os.environ.get("TESSDATA_PREFIX"):
            os.environ["TESSDATA_PREFIX"] = tessdata

    active_profile = None
    if not os.environ.get("DOCOPS_DB_PASSWORD"):
        profiles_path = layout["root"] / "config" / "postgres-profiles.dpapi"
        try:
            active_profile = get_active_profile(profiles_path)
            os.environ.pop("DOCOPS_DB_PROFILE_QUARANTINED", None)
        except OSError as exc:
            active_profile = None
            os.environ["DOCOPS_DB_PROFILE_QUARANTINED"] = "1"
            logging.getLogger("docops.server").warning(
                "DPAPI PostgreSQL profile could not be decrypted and was quarantined: %s",
                type(exc).__name__,
            )
        if active_profile is None or active_profile.get("managed_local"):
            try:
                managed = ensure_managed_local_postgres(layout["root"])
                if managed is not None:
                    active_profile = managed
            except Exception as exc:
                logging.getLogger("docops.server").warning(
                    "Managed local PostgreSQL setup skipped/failed: %s", type(exc).__name__,
                )
        if active_profile:
            os.environ["DOCOPS_DB_HOST"] = active_profile["host"]
            os.environ["DOCOPS_DB_PORT"] = active_profile["port"]
            os.environ["DOCOPS_DB_NAME"] = active_profile["dbname"]
            os.environ["DOCOPS_DB_USER"] = active_profile["user"]
            os.environ["DOCOPS_DB_PASSWORD"] = active_profile["password"]
            os.environ["DOCOPS_ACTIVE_DB_PROFILE"] = active_profile["name"]
            if not is_loopback_host(active_profile["host"]):
                os.environ["DOCOPS_ALLOW_EXTERNAL_DB"] = "1"
                os.environ["DOCOPS_DB_SSLMODE"] = active_profile.get("sslmode", "verify-full")
                if active_profile.get("sslrootcert"):
                    os.environ["DOCOPS_DB_SSLROOTCERT"] = active_profile["sslrootcert"]

    if remote_host:
        os.environ["DOCOPS_REMOTE_ENABLED"] = "1"
        os.environ["DOCOPS_REMOTE_HOST"] = remote_host

    return layout


class _ShutdownMiddleware:
    """Intercepts authenticated loopback-only control requests (shutdown + dynamic remote tunnel)."""

    def __init__(self, app, token: str, trigger_shutdown):
        self.app = app
        self.token = token
        self.trigger_shutdown = trigger_shutdown

    def _authorized_loopback(self, environ) -> bool:
        remote_addr = (environ.get("REMOTE_ADDR") or "").strip()
        provided = (environ.get("HTTP_X_DOCOPS_SHUTDOWN_TOKEN") or "").strip()
        return remote_addr in {"127.0.0.1", "::1"} and bool(self.token) and hmac.compare_digest(provided, self.token)

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO")
        method = environ.get("REQUEST_METHOD")

        if path == "/__docops_shutdown" and method == "POST":
            if self._authorized_loopback(environ):
                start_response("200 OK", [("Content-Type", "application/json")])
                threading.Timer(0.15, self.trigger_shutdown).start()
                return [b'{"status":"stopping"}']
            start_response("403 Forbidden", [("Content-Type", "application/json")])
            return [b'{"error":"forbidden"}']

        if path == "/__docops_remote" and method == "POST":
            if not self._authorized_loopback(environ):
                start_response("403 Forbidden", [("Content-Type", "application/json")])
                return [b'{"error":"forbidden"}']
            try:
                length = int(environ.get("CONTENT_LENGTH") or "0")
                raw = environ["wsgi.input"].read(min(max(length, 0), 8192))
                payload = json.loads(raw.decode("utf-8")) if raw else {}
                self._apply_remote_update(payload)
            except Exception as exc:
                start_response("400 Bad Request", [("Content-Type", "application/json")])
                return [json.dumps({"error": str(exc)}).encode("utf-8")]
            start_response("200 OK", [("Content-Type", "application/json")])
            return [b'{"status":"updated"}']

        return self.app(environ, start_response)

    @staticmethod
    def _apply_remote_update(payload: dict) -> None:
        from django.conf import settings

        from config.deployment import validate_allowed_hosts
        from documents.middleware import configure_remote_pin

        enabled = bool(payload.get("enabled", False))
        base_hosts = ["127.0.0.1", "localhost", "[::1]"]
        if not enabled:
            os.environ.pop("DOCOPS_REMOTE_ENABLED", None)
            os.environ.pop("DOCOPS_REMOTE_HOST", None)
            settings.ALLOWED_HOSTS = list(base_hosts)
            settings.CSRF_TRUSTED_ORIGINS = []
            settings.SECURE_PROXY_SSL_HEADER = None
            configure_remote_pin(enabled=False)
            return

        host = str(payload.get("host") or "").strip().lower()
        validated = validate_allowed_hosts((host,))
        exact_host = validated[0]
        pin = str(payload.get("pin") or "").strip()

        os.environ["DOCOPS_REMOTE_ENABLED"] = "1"
        os.environ["DOCOPS_REMOTE_HOST"] = exact_host
        settings.ALLOWED_HOSTS = [*base_hosts, exact_host]
        settings.CSRF_TRUSTED_ORIGINS = [f"https://{exact_host}"]
        settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
        configure_remote_pin(enabled=bool(pin), host=exact_host, pin=pin)


def _is_transient_pg_error(exc: Exception) -> bool:
    text = str(exc).lower()
    non_transient = (
        "password authentication failed",
        "authentication failed",
        "does not exist",
        "permission denied",
        "ssl is required",
        "no pg_hba.conf entry",
    )
    if any(tok in text for tok in non_transient):
        return False
    transient = (
        "starting up",
        "in recovery mode",
        "connection refused",
        "could not connect",
        "connection failed",
        "timeout",
        "timed out",
        "server closed the connection",
        "connection reset",
    )
    return any(tok in text for tok in transient) or exc.__class__.__name__ == "OperationalError"


def wait_for_database_ready(
    data_root: Path,
    probe_fn,
    *,
    max_attempts: int = 5,
    base_delay: float = 0.6,
    sleep_fn=time.sleep,
) -> bool:
    """Retry transient PostgreSQL startup errors with exponential backoff and jitter."""
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            probe_fn()
            return True
        except Exception as exc:
            if attempt + 1 >= attempts or not _is_transient_pg_error(exc):
                raise
            if attempt == 0:
                try:
                    ensure_managed_local_postgres(data_root)
                except Exception:
                    pass
            delay = base_delay * (2 ** attempt) + random.uniform(0.0, 0.25)
            sleep_fn(delay)
    return False


def cmd_serve(args) -> int:
    data_dir = Path(args.data_dir).resolve() if args.data_dir else get_data_dir()
    early_layout = ensure_data_layout(data_dir)
    log_file = early_layout["logs"] / "docops-server.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler(sys.stderr)],
    )
    logger = logging.getLogger("docops.server")
    layout = _apply_runtime_environment(data_dir, remote_host=args.remote_host or "")

    import django
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application
    from waitress.server import create_server

    django.setup()

    if args.migrate:
        try:
            from django.db import connections
            wait_for_database_ready(
                layout["root"],
                lambda: connections["default"].ensure_connection(),
                max_attempts=5,
                base_delay=0.6,
            )
            call_command("migrate", interactive=False, verbosity=1)
        except Exception as exc:
            logger.warning("Automatic migration check could not complete: %s", type(exc).__name__)

    shutdown_token = os.environ.get("DOCOPS_SHUTDOWN_TOKEN") or secrets.token_hex(24)
    server_holder = {}

    def _stop():
        srv = server_holder.get("server")
        if srv is not None:
            srv.close()
        os._exit(0)

    wsgi_app = _ShutdownMiddleware(get_wsgi_application(), shutdown_token, _stop)
    server = create_server(
        wsgi_app,
        host=args.host,
        port=args.port,
        threads=args.threads,
        ident="DocOps-QA",
        trusted_proxy="127.0.0.1",
        trusted_proxy_count=1,
        trusted_proxy_headers={"x-forwarded-proto", "x-forwarded-for"},
    )
    server_holder["server"] = server

    def _handle_signal(_signum, _frame):
        logger.info("Received shutdown signal, stopping DocOps QA.")
        server.close()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("DocOps QA listening on http://%s:%s (data_dir=%s)", args.host, args.port, layout["root"])
    try:
        server.run()
    finally:
        server.close()
    return 0


def cmd_doctor(args) -> int:
    data_dir = Path(args.data_dir).resolve() if args.data_dir else get_data_dir()
    writable = is_writable_directory(data_dir)
    tess_exe, tessdata = discover_tesseract(BASE_DIR, data_dir)
    cloudflared = discover_cloudflared(BASE_DIR, data_dir)
    pg_local = detect_local_postgres()

    profiles_path = data_dir / "config" / "postgres-profiles.dpapi"
    profile_error = ""
    active_id = ""
    profiles = []
    db_test = {"ok": False, "category": "not_configured", "message": "No PostgreSQL profile configured yet."}
    try:
        active_id, profiles = list_profiles(profiles_path)
        active = get_active_profile(profiles_path)
        if active:
            db_test = test_connection(active, timeout=4)
    except OSError as exc:
        profile_error = str(exc)

    tunnel = {}
    try:
        tunnel = load_tunnel_config(data_dir / "config" / "cloudflare-tunnel.dpapi", include_token=False)
    except OSError as exc:
        tunnel = {"enabled": False, "error": str(exc)}

    import django

    report = {
        "python": ".".join(map(str, sys.version_info[:3])),
        "django": django.get_version(),
        "data_dir": str(data_dir),
        "data_dir_writable": writable,
        "tesseract": {"available": bool(tess_exe), "path": tess_exe, "tessdata": tessdata},
        "cloudflared": {"available": bool(cloudflared), "path": cloudflared},
        "local_postgres": pg_local,
        "active_profile_id": active_id,
        "profiles_count": len(profiles),
        "profile_error": profile_error,
        "database_check": db_test,
        "cloudflare_tunnel": tunnel,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_self_test(args) -> int:
    from importlib.metadata import version as pkg_version

    import django
    import PIL
    import psycopg
    import pypdfium2
    import reportlab
    import waitress  # noqa: F401
    import whitenoise  # noqa: F401

    static_css = BASE_DIR / "static" / "app.css"
    collected_css = BASE_DIR / "staticfiles" / "app.css"
    if not static_css.is_file() and not collected_css.is_file():
        print("Missing static/app.css asset.", file=sys.stderr)
        return 2

    print(json.dumps({
        "ok": True,
        "python": ".".join(map(str, sys.version_info[:3])),
        "django": django.get_version(),
        "psycopg": psycopg.__version__,
        "pillow": PIL.__version__,
        "pypdfium2": getattr(pypdfium2, "__version__", "ok"),
        "reportlab": reportlab.__version__,
        "waitress": pkg_version("waitress"),
        "whitenoise": pkg_version("whitenoise"),
    }))
    return 0


def cmd_profile(args) -> int:
    data_dir = Path(args.data_dir).resolve() if args.data_dir else get_data_dir()
    path = data_dir / "config" / "postgres-profiles.dpapi"

    if args.profile_action == "list":
        active_id, profiles = list_profiles(path)
        print(json.dumps({"active_id": active_id, "profiles": profiles}, ensure_ascii=False))
        return 0
    if args.profile_action == "save":
        payload = json.loads(sys.stdin.read())
        saved = save_profile(payload, set_active=True, path=path)
        print(json.dumps({"ok": True, "profile": saved}, ensure_ascii=False))
        return 0
    if args.profile_action == "test":
        payload = json.loads(sys.stdin.read())
        if not payload.get("password") and payload.get("id"):
            active = get_active_profile(path)
            if active and active.get("id") == payload.get("id"):
                payload["password"] = active.get("password", "")
        result = test_connection(payload, timeout=5)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if args.profile_action == "activate":
        ok = set_active_profile(args.profile_id, path=path)
        print(json.dumps({"ok": ok}))
        return 0 if ok else 1
    if args.profile_action == "delete":
        ok = delete_profile(args.profile_id, path=path)
        print(json.dumps({"ok": ok}))
        return 0 if ok else 1
    return 2


def cmd_cloudflare(args) -> int:
    data_dir = Path(args.data_dir).resolve() if args.data_dir else get_data_dir()
    path = data_dir / "config" / "cloudflare-tunnel.dpapi"

    if args.cf_action == "status":
        cfg = load_tunnel_config(path, include_token=False)
        cfg["cloudflared_path"] = discover_cloudflared(BASE_DIR, data_dir)
        print(json.dumps(cfg, ensure_ascii=False))
        return 0
    if args.cf_action == "save":
        payload = json.loads(sys.stdin.read())
        saved = save_tunnel_config(payload, path=path)
        print(json.dumps({"ok": True, "config": saved}, ensure_ascii=False))
        return 0
    if args.cf_action == "clear":
        clear_tunnel_config(path)
        print(json.dumps({"ok": True}))
        return 0
    return 2


def cmd_stop_managed_db(args) -> int:
    data_dir = Path(args.data_dir).resolve() if args.data_dir else get_data_dir()
    stopped = stop_managed_local_postgres(data_dir)
    print(json.dumps({"stopped": stopped}))
    return 0


def cmd_provision_local_db(args) -> int:
    data_dir = Path(args.data_dir).resolve() if args.data_dir else get_data_dir()
    profile = ensure_managed_local_postgres(data_dir)
    if profile is None:
        print(json.dumps({"ok": False, "message": "Local PostgreSQL binaries were not detected on this computer."}))
        return 1
    sanitized = {k: v for k, v in profile.items() if k != "password"}
    print(json.dumps({"ok": True, "profile": sanitized, "message": f"Connected to managed PostgreSQL on 127.0.0.1:{sanitized['port']}."}))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="docops_server.py")
    parser.add_argument("--data-dir", default="", help="Persistent data directory outside app bundle.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--threads", type=int, default=4)
    p_serve.add_argument("--migrate", action="store_true")
    p_serve.add_argument("--remote-host", default="")

    sub.add_parser("doctor")
    sub.add_parser("self-test")
    sub.add_parser("stop-managed-db")
    sub.add_parser("provision-local-db")

    p_prof = sub.add_parser("profile")
    p_prof.add_argument("profile_action", choices=["list", "save", "test", "activate", "delete"])
    p_prof.add_argument("--id", dest="profile_id", default="")

    p_cf = sub.add_parser("cloudflare")
    p_cf.add_argument("cf_action", choices=["status", "save", "clear"])

    args = parser.parse_args(argv)
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "self-test":
        return cmd_self_test(args)
    if args.command == "stop-managed-db":
        return cmd_stop_managed_db(args)
    if args.command == "provision-local-db":
        return cmd_provision_local_db(args)
    if args.command == "profile":
        return cmd_profile(args)
    if args.command == "cloudflare":
        return cmd_cloudflare(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
