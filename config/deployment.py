import os
import re
from ipaddress import ip_address, ip_network
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured


def csv_values(value):
    return tuple(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))


IPV4_PRIVATE_DATABASE_NETWORKS = tuple(
    ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
    )
)
IPV6_UNIQUE_LOCAL_DATABASE_NETWORK = ip_network("fc00::/7")
DNS_LABEL_PATTERN = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
)


def _ip_address_from_host(host):
    if not isinstance(host, str):
        return None

    candidate = host.strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]

    try:
        return ip_address(candidate)
    except ValueError:
        return None


def is_loopback_host(host):
    if not isinstance(host, str):
        return False

    candidate = host.strip()
    if candidate.lower() == "localhost":
        return True

    address = _ip_address_from_host(candidate)
    if address is None or getattr(address, "scope_id", None):
        return False

    return address.is_loopback


def is_valid_database_dns_host(host):
    # Validate DNS hostname syntax without performing DNS resolution.
    if not isinstance(host, str) or not host or host != host.strip():
        return False

    hostname = host[:-1] if host.endswith(".") else host

    if (
        not hostname
        or len(hostname) > 253
        or re.fullmatch(r"[0-9.]+", hostname)
    ):
        return False

    labels = hostname.split(".")
    return all(
        len(label) <= 63 and DNS_LABEL_PATTERN.fullmatch(label)
        for label in labels
    )


def is_allowed_database_host(host):
    # Allow loopback, RFC1918 IPv4, IPv6 ULA, or valid private DNS names.
    address = _ip_address_from_host(host)

    if address is None:
        return is_valid_database_dns_host(host)

    if getattr(address, "scope_id", None):
        return False

    if address.is_loopback:
        return True

    if address.version == 4:
        return any(
            address in network
            for network in IPV4_PRIVATE_DATABASE_NETWORKS
        )

    return address in IPV6_UNIQUE_LOCAL_DATABASE_NETWORK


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
            or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*", host)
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

    database_url = env.get("DATABASE_URL", "").strip()
    url_sslmode = ""
    if database_url.startswith(("postgres://", "postgresql://")):
        parsed_db = urlsplit(database_url)
        query_db = parse_qs(parsed_db.query)
        db_host = (parsed_db.hostname or "127.0.0.1").strip()
        db_port = str(parsed_db.port or 5432)
        db_name = unquote(parsed_db.path.lstrip("/")).strip() or "docops_qa"
        db_user = unquote(parsed_db.username or "").strip() or "docops_qa"
        db_password = unquote(parsed_db.password or "")
        if "sslmode" in query_db and query_db["sslmode"]:
            url_sslmode = query_db["sslmode"][0].strip().lower()
    else:
        db_host = env.get("DOCOPS_DB_HOST", "127.0.0.1").strip()
        db_port = env.get("DOCOPS_DB_PORT", "5432").strip()
        db_name = env.get("DOCOPS_DB_NAME", "docops_qa").strip()
        db_user = env.get("DOCOPS_DB_USER", "docops_qa").strip()
        db_password = env.get("DOCOPS_DB_PASSWORD", "")

    system_ca = "/etc/ssl/certs/ca-certificates.crt"
    default_root_cert = (
        system_ca
        if env.get("DOCOPS_USE_SYSTEM_CA") == "1" and Path(system_ca).is_file()
        else ""
    )

    try:
        port_number = int(db_port)
    except ValueError as error:
        raise ImproperlyConfigured("DOCOPS_DB_PORT must be an integer between 1 and 65535.") from error
    if not 1 <= port_number <= 65535:
        raise ImproperlyConfigured("DOCOPS_DB_PORT must be an integer between 1 and 65535.")

    if mode == "local":
        allow_external_db = env.get("DOCOPS_ALLOW_EXTERNAL_DB") == "1"
        database_options = {"connect_timeout": 5}
        if not is_loopback_host(db_host):
            if not allow_external_db:
                raise ImproperlyConfigured(
                    "Local mode only permits a loopback PostgreSQL host. Use server mode for a remote database."
                )
            if not is_allowed_database_host(db_host):
                raise ImproperlyConfigured(
                    "External PostgreSQL host must be a private IPv4/IPv6 address or a valid DNS hostname."
                )
            sslmode = env.get("DOCOPS_DB_SSLMODE", url_sslmode or "verify-full").strip().lower()
            if sslmode not in {"require", "verify-ca", "verify-full"}:
                raise ImproperlyConfigured(
                    "External PostgreSQL connections in local mode require TLS (require, verify-ca, or verify-full)."
                )
            database_options["sslmode"] = sslmode
            root_certificate = env.get("DOCOPS_DB_SSLROOTCERT", "").strip() or default_root_cert
            if sslmode in {"verify-ca", "verify-full"}:
                if not root_certificate or not Path(root_certificate).is_file():
                    raise ImproperlyConfigured(
                        "DOCOPS_DB_SSLMODE=verify-full/verify-ca requires an existing DOCOPS_DB_SSLROOTCERT file."
                    )
                database_options["sslrootcert"] = str(Path(root_certificate).resolve())
            elif root_certificate:
                if not Path(root_certificate).is_file():
                    raise ImproperlyConfigured("Configured DOCOPS_DB_SSLROOTCERT file does not exist.")
                database_options["sslrootcert"] = str(Path(root_certificate).resolve())

        allowed_hosts = ["127.0.0.1", "localhost", "[::1]"]
        csrf_origins = []
        trusted_proxy = False
        remote_enabled = env.get("DOCOPS_REMOTE_ENABLED") == "1"
        remote_host = env.get("DOCOPS_REMOTE_HOST", "").strip()
        if remote_enabled:
            validated = validate_allowed_hosts(csv_values(remote_host))
            if len(validated) != 1:
                raise ImproperlyConfigured("DOCOPS_REMOTE_HOST must be a single exact hostname.")
            host_value = validated[0]
            allowed_hosts.append(host_value)
            csrf_origins.append(f"https://{host_value}")
            trusted_proxy = True

        return {
            "mode": mode,
            "debug": env.get("DOCOPS_DEBUG") == "1",
            "secret_key": env.get("DOCOPS_SECRET_KEY", ""),
            "allowed_hosts": allowed_hosts,
            "csrf_trusted_origins": csrf_origins,
            "database": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": db_name,
                "USER": db_user,
                "PASSWORD": db_password,
                "HOST": db_host,
                "PORT": db_port,
                "CONN_MAX_AGE": 60,
                "CONN_HEALTH_CHECKS": True,
                "OPTIONS": database_options,
            },
            "trusted_proxy": trusted_proxy,
            "hsts_include_subdomains": False,
        }

    secret_key = env.get("DOCOPS_SECRET_KEY", "")
    if len(secret_key) < 50:
        raise ImproperlyConfigured("Server mode requires a unique DOCOPS_SECRET_KEY with at least 50 characters.")
    if env.get("DOCOPS_DEBUG") == "1":
        raise ImproperlyConfigured("DOCOPS_DEBUG=1 is forbidden in server mode.")
    if not db_host or not db_name or not db_user or not db_password:
        raise ImproperlyConfigured("Server mode requires private PostgreSQL host, database, runtime user and password settings.")
    if not is_allowed_database_host(db_host):
        raise ImproperlyConfigured(
            "A shared-server PostgreSQL host must be loopback, an RFC1918 IPv4 "
            "address, an IPv6 unique-local address, or a syntactically valid DNS hostname. "
            "DNS hostnames are not resolved here: verify that all "
            "answers are approved private addresses and enforce network ACLs/firewall."
        )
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
        sslmode = env.get("DOCOPS_DB_SSLMODE", url_sslmode or "verify-full").strip().lower()
        root_certificate = env.get("DOCOPS_DB_SSLROOTCERT", "").strip() or default_root_cert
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
            "ENGINE": "django.db.backends.postgresql",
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
