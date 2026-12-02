import os
import re
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


def csv_values(value):
    return tuple(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))


def is_loopback_host(host):
    if host.lower() == "localhost":
        return True
    try:
        return ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def is_public_ip(host):
    try:
        address = ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_global


def validate_allowed_hosts(hosts):
    if not hosts:
        raise ImproperlyConfigured("DOCOPS_ALLOWED_HOSTS must contain at least one exact hostname.")
    for host in hosts:
        if (
            host != host.strip()
            or host == "*"
            or "*" in host
            or "/" in host
            or ":" in host
            or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*", host)
        ):
            raise ImproperlyConfigured("DOCOPS_ALLOWED_HOSTS must contain valid exact hostnames without schemes, ports or wildcards.")
    return hosts


def validate_csrf_origins(origins, allowed_hosts):
    if not origins:
        raise ImproperlyConfigured("DOCOPS_CSRF_TRUSTED_ORIGINS must contain at least one HTTPS origin.")
    for origin in origins:
        parsed = urlsplit(origin)
        try:
            valid_port = parsed.port is None or 1 <= parsed.port <= 65535
        except ValueError:
            valid_port = False
        if (
            not valid_port
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
            or "*" in origin
        ):
            raise ImproperlyConfigured("Every CSRF trusted origin must be an exact HTTPS origin without a path or wildcard.")
        if parsed.hostname.lower() not in {host.lower() for host in allowed_hosts}:
            raise ImproperlyConfigured("Every CSRF trusted origin hostname must also appear in DOCOPS_ALLOWED_HOSTS.")
    return origins


def deployment_config(environ=None):
    env = os.environ if environ is None else environ
    mode = env.get("DOCOPS_DEPLOYMENT_MODE", "local").strip().lower()
    if mode not in {"local", "server"}:
        raise ImproperlyConfigured("DOCOPS_DEPLOYMENT_MODE must be 'local' or 'server'.")

    db_host = env.get("DOCOPS_DB_HOST", "127.0.0.1").strip()
    db_port = env.get("DOCOPS_DB_PORT", "5432").strip()
    db_name = env.get("DOCOPS_DB_NAME", "docops_qa").strip()
    db_user = env.get("DOCOPS_DB_USER", "docops_qa").strip()
    db_password = env.get("DOCOPS_DB_PASSWORD", "")

    try:
        port_number = int(db_port)
    except ValueError as error:
        raise ImproperlyConfigured("DOCOPS_DB_PORT must be an integer between 1 and 65535.") from error
    if not 1 <= port_number <= 65535:
        raise ImproperlyConfigured("DOCOPS_DB_PORT must be an integer between 1 and 65535.")

    if mode == "local":
        if not is_loopback_host(db_host):
            raise ImproperlyConfigured(
                "Local mode only permits a loopback PostgreSQL host. Use server mode for a remote database."
            )
        return {
            "mode": mode,
            "debug": env.get("DOCOPS_DEBUG") == "1",
            "secret_key": env.get("DOCOPS_SECRET_KEY", ""),
            "allowed_hosts": ["127.0.0.1", "localhost", "[::1]"],
            "csrf_trusted_origins": [],
            "database": {
                "NAME": db_name,
                "USER": db_user,
                "PASSWORD": db_password,
                "HOST": db_host,
                "PORT": db_port,
                "OPTIONS": {"connect_timeout": 5},
            },
            "trusted_proxy": False,
            "hsts_include_subdomains": False,
        }

    secret_key = env.get("DOCOPS_SECRET_KEY", "")
    if len(secret_key) < 50:
        raise ImproperlyConfigured("Server mode requires a unique DOCOPS_SECRET_KEY with at least 50 characters.")
    if env.get("DOCOPS_DEBUG") == "1":
        raise ImproperlyConfigured("DOCOPS_DEBUG=1 is forbidden in server mode.")
    if not db_host or not db_name or not db_user or not db_password:
        raise ImproperlyConfigured("Server mode requires private PostgreSQL host, database, runtime user and password settings.")
    if is_public_ip(db_host):
        raise ImproperlyConfigured("A shared-server PostgreSQL host must be loopback or private-network DNS/IP, never a public IP address.")
    if db_user.lower() in {"postgres", "docops_local_admin", "docops_migrator", "docops_owner", "docops_admin"}:
        raise ImproperlyConfigured("The Django runtime must use a restricted application database role, never an administrator or migration role.")

    hosts = validate_allowed_hosts(csv_values(env.get("DOCOPS_ALLOWED_HOSTS", "")))
    origins = validate_csrf_origins(csv_values(env.get("DOCOPS_CSRF_TRUSTED_ORIGINS", "")), hosts)

    if env.get("DOCOPS_TRUST_PROXY") != "1":
        raise ImproperlyConfigured(
            "Server mode requires an explicitly trusted HTTPS reverse proxy (DOCOPS_TRUST_PROXY=1)."
        )

    database_options = {"connect_timeout": 5}
    if not is_loopback_host(db_host):
        sslmode = env.get("DOCOPS_DB_SSLMODE", "verify-full").strip().lower()
        root_certificate = env.get("DOCOPS_DB_SSLROOTCERT", "").strip()
        if sslmode != "verify-full" or not root_certificate or not Path(root_certificate).is_file():
            raise ImproperlyConfigured(
                "A remote PostgreSQL host requires DOCOPS_DB_SSLMODE=verify-full and an existing DOCOPS_DB_SSLROOTCERT file."
            )
        database_options.update(sslmode=sslmode, sslrootcert=str(Path(root_certificate).resolve()))

    return {
        "mode": mode,
        "debug": False,
        "secret_key": secret_key,
        "allowed_hosts": list(hosts),
        "csrf_trusted_origins": list(origins),
        "database": {
            "NAME": db_name,
            "USER": db_user,
            "PASSWORD": db_password,
            "HOST": db_host,
            "PORT": db_port,
            "OPTIONS": database_options,
        },
        "trusted_proxy": True,
        "hsts_include_subdomains": env.get("DOCOPS_HSTS_INCLUDE_SUBDOMAINS") == "1",
    }
