from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from config.deployment import deployment_config
from documents.deployment_checks import shared_server_security_check


def server_environment(**overrides):
    values = {
        "DOCOPS_DEPLOYMENT_MODE": "server",
        "DOCOPS_SECRET_KEY": "s" * 60,
        "DOCOPS_ALLOWED_HOSTS": "docops.example.test,docs.example.test",
        "DOCOPS_CSRF_TRUSTED_ORIGINS": "https://docops.example.test",
        "DOCOPS_DB_HOST": "127.0.0.1",
        "DOCOPS_DB_PORT": "5432",
        "DOCOPS_DB_NAME": "docops",
        "DOCOPS_DB_USER": "docops_app",
        "DOCOPS_DB_PASSWORD": "private-runtime-password",
        "DOCOPS_TRUST_PROXY": "1",
    }
    values.update(overrides)
    return values


def test_local_mode_remains_loopback_only_and_preserves_existing_defaults():
    config = deployment_config({"DOCOPS_DEPLOYMENT_MODE": "local"})

    assert config["mode"] == "local"
    assert config["allowed_hosts"] == ["127.0.0.1", "localhost", "[::1]"]
    assert config["database"]["HOST"] == "127.0.0.1"
    assert config["database"]["ENGINE"] == "django.db.backends.postgresql"
    assert config["database"]["USER"] == "docops_qa"
    assert config["debug"] is False
    assert config["trusted_proxy"] is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"DOCOPS_SECRET_KEY": "short"},
        {"DOCOPS_DEBUG": "1"},
        {"DOCOPS_ALLOWED_HOSTS": "*"},
        {"DOCOPS_ALLOWED_HOSTS": "https://docops.example.test"},
        {"DOCOPS_CSRF_TRUSTED_ORIGINS": "http://docops.example.test"},
        {"DOCOPS_CSRF_TRUSTED_ORIGINS": "https://unlisted.example.test"},
        {"DOCOPS_TRUST_PROXY": "0"},
        {"DOCOPS_DB_USER": "postgres"},
        {"DOCOPS_DB_USER": "docops_migrator"},
        {"DOCOPS_DB_HOST": "8.8.8.8"},
        {"DOCOPS_DB_HOST": "169.254.1.10"},
        {"DOCOPS_DB_HOST": "224.0.0.1"},
        {"DOCOPS_DB_HOST": "0.0.0.0"},
        {"DOCOPS_DB_HOST": "100.64.0.1"},
        {"DOCOPS_DB_HOST": "255.255.255.255"},
        {"DOCOPS_DB_HOST": "::"},
        {"DOCOPS_DB_HOST": "fe80::1"},
        {"DOCOPS_DB_HOST": "ff02::1"},
        {"DOCOPS_DB_HOST": "2001:db8::1"},
        {"DOCOPS_DB_HOST": "bad host"},
        {"DOCOPS_DB_HOST": "postgres..internal"},
        {"DOCOPS_ALLOWED_HOSTS": "not a hostname"},
        {"DOCOPS_CSRF_TRUSTED_ORIGINS": "https://docops.example.test:bad"},
        {"DOCOPS_DB_PASSWORD": ""},
    ],
)
def test_server_mode_rejects_unsafe_or_incomplete_configuration(overrides):
    with pytest.raises(ImproperlyConfigured):
        deployment_config(server_environment(**overrides))


def test_remote_database_requires_certificate_verification(tmp_path):
    certificate = tmp_path / "postgres-ca.crt"
    certificate.write_text("synthetic test certificate", encoding="utf-8")
    config = deployment_config(server_environment(
        DOCOPS_DB_HOST="postgres.internal.example.test",
        DOCOPS_DB_SSLMODE="verify-full",
        DOCOPS_DB_SSLROOTCERT=str(certificate),
    ))

    assert config["database"]["HOST"] == "postgres.internal.example.test"
    assert config["database"]["OPTIONS"]["sslmode"] == "verify-full"
    assert config["database"]["OPTIONS"]["sslrootcert"] == str(certificate.resolve())


def test_private_ipv4_database_host_is_allowed_with_verified_tls(tmp_path):
    certificate = tmp_path / "postgres-ca.crt"
    certificate.write_text("synthetic test certificate", encoding="utf-8")
    config = deployment_config(server_environment(
        DOCOPS_DB_HOST="10.20.30.40",
        DOCOPS_DB_SSLMODE="verify-full",
        DOCOPS_DB_SSLROOTCERT=str(certificate),
    ))
    assert config["database"]["HOST"] == "10.20.30.40"


def test_private_ipv6_ula_database_host_is_allowed_with_verified_tls(tmp_path):
    certificate = tmp_path / "postgres-ca.crt"
    certificate.write_text("synthetic test certificate", encoding="utf-8")
    config = deployment_config(server_environment(
        DOCOPS_DB_HOST="fd12:3456:789a::10",
        DOCOPS_DB_SSLMODE="verify-full",
        DOCOPS_DB_SSLROOTCERT=str(certificate),
    ))

    assert config["database"]["HOST"] == "fd12:3456:789a::10"
    assert config["database"]["OPTIONS"]["sslmode"] == "verify-full"


@pytest.mark.parametrize(
    "host",
    ["localhost", "LOCALHOST", "127.0.0.2", "127.255.255.254", "::1", "[::1]"],
)
def test_server_mode_allows_loopback_database_hosts_without_remote_tls(host):
    config = deployment_config(server_environment(DOCOPS_DB_HOST=host))

    assert config["database"]["HOST"] == host
    assert "sslmode" not in config["database"]["OPTIONS"]


def test_remote_database_rejects_missing_or_unverified_certificate(tmp_path):
    missing = tmp_path / "missing.crt"
    with pytest.raises(ImproperlyConfigured):
        deployment_config(server_environment(
            DOCOPS_DB_HOST="postgres.internal.example.test",
            DOCOPS_DB_SSLMODE="require",
            DOCOPS_DB_SSLROOTCERT=str(missing),
        ))


def test_server_mode_forces_secure_defaults_and_exact_origins():
    config = deployment_config(server_environment())

    assert config["debug"] is False
    assert config["allowed_hosts"] == ["docops.example.test", "docs.example.test"]
    assert config["csrf_trusted_origins"] == ["https://docops.example.test"]
    assert config["trusted_proxy"] is True
    assert config["database"]["ENGINE"] == "django.db.backends.postgresql"
    assert config["database"]["OPTIONS"]["connect_timeout"] == 5


def test_deploy_check_rejects_insecure_shared_server_settings():
    with override_settings(
        DOCOPS_DEPLOYMENT_MODE="server",
        DEBUG=True,
        SECRET_KEY="short",
        ALLOWED_HOSTS=["*"],
        CSRF_TRUSTED_ORIGINS=["http://docops.example.test"],
        SESSION_COOKIE_SECURE=False,
        CSRF_COOKIE_SECURE=False,
        SESSION_COOKIE_HTTPONLY=False,
        CSRF_COOKIE_HTTPONLY=False,
        SESSION_COOKIE_SAMESITE="None",
        CSRF_COOKIE_SAMESITE="None",
        SECURE_CONTENT_TYPE_NOSNIFF=False,
        X_FRAME_OPTIONS="SAMEORIGIN",
        SECURE_REFERRER_POLICY="unsafe-url",
        SECURE_SSL_REDIRECT=False,
        SECURE_HSTS_SECONDS=0,
        SECURE_PROXY_SSL_HEADER=None,
        USE_X_FORWARDED_HOST=True,
        DATABASES={"default": {"USER": "postgres", "HOST": "postgres.internal"}},
    ):
        errors = shared_server_security_check(None)

    assert {error.id for error in errors} == {
        "docops.E001", "docops.E002", "docops.E003", "docops.E004",
        "docops.E005", "docops.E006", "docops.E007", "docops.E008", "docops.E009",
        "docops.E010", "docops.E011", "docops.E012", "docops.E013", "docops.E014",
    }


def test_deploy_check_is_quiet_for_local_mode():
    with override_settings(DOCOPS_DEPLOYMENT_MODE="local"):
        assert shared_server_security_check(None) == []


@pytest.mark.parametrize(
    "host",
    ["localhost", "LOCALHOST", "127.0.0.2", "::1", "[::1]"],
)
def test_deploy_check_recognizes_all_loopback_database_hosts(host):
    with override_settings(
        DOCOPS_DEPLOYMENT_MODE="server",
        DATABASES={
            "default": {
                "USER": "docops_app",
                "HOST": host,
                "OPTIONS": {},
            }
        },
    ):
        errors = shared_server_security_check(None)

    assert "docops.E010" not in {error.id for error in errors}



def test_runtime_database_role_audit_reports_restricted_permissions(monkeypatch, capsys):
    from documents.management.commands import check_runtime_db_role

    cursor = MagicMock()
    cursor.fetchone.return_value = (False,) * 13
    context = pytest.importorskip("unittest.mock").MagicMock()
    context.__enter__.return_value = cursor
    monkeypatch.setattr(check_runtime_db_role.connection, "cursor", lambda: context)

    with override_settings(DOCOPS_DEPLOYMENT_MODE="server"):
        call_command("check_runtime_db_role", skip_checks=True)

    sql = cursor.execute.call_args.args[0]
    assert "pg_roles" in sql
    assert "current_user" in sql
    assert "pg_read_all_data" in sql
    assert "MAINTAIN" in sql
    assert "server_version_num" in sql


def test_runtime_database_role_audit_fails_closed_for_superuser(monkeypatch):
    from documents.management.commands import check_runtime_db_role

    cursor = pytest.importorskip("unittest.mock").MagicMock()
    cursor.fetchone.return_value = (True,) + (False,) * 12
    context = pytest.importorskip("unittest.mock").MagicMock()
    context.__enter__.return_value = cursor
    monkeypatch.setattr(check_runtime_db_role.connection, "cursor", lambda: context)

    with override_settings(DOCOPS_DEPLOYMENT_MODE="server"):
        with pytest.raises(CommandError, match="SUPERUSER"):
            call_command("check_runtime_db_role")


def test_runtime_database_role_audit_fails_closed_for_table_maintain_privilege(monkeypatch):
    from documents.management.commands import check_runtime_db_role

    cursor = MagicMock()
    cursor.fetchone.return_value = (False,) * 12 + (True,)
    context = MagicMock()
    context.__enter__.return_value = cursor
    monkeypatch.setattr(check_runtime_db_role.connection, "cursor", lambda: context)

    with override_settings(DOCOPS_DEPLOYMENT_MODE="server"):
        with pytest.raises(CommandError, match="MAINTAIN table privileges"):
            call_command("check_runtime_db_role", skip_checks=True)
