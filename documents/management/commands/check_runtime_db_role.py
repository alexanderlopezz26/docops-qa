from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Verify that the current shared-server PostgreSQL runtime role is not privileged."

    def handle(self, *args, **options):
        if getattr(settings, "DOCOPS_DEPLOYMENT_MODE", "local") != "server":
            raise CommandError("This check is intended for Shared-server mode.")

        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    role.rolsuper,
                    role.rolcreatedb,
                    role.rolcreaterole,
                    role.rolreplication,
                    role.rolbypassrls,
                    database.datdba = role.oid AS owns_database,
                    has_schema_privilege(current_user, current_schema(), 'CREATE') AS can_create_schema,
                    has_database_privilege(current_user, current_database(), 'CREATE') AS can_create_database,
                    pg_has_role(current_user, 'pg_read_all_data', 'MEMBER') AS can_read_all_data,
                    pg_has_role(current_user, 'pg_write_all_data', 'MEMBER') AS can_write_all_data,
                    pg_has_role(current_user, 'pg_execute_server_program', 'MEMBER') AS can_execute_server_program,
                    pg_has_role(current_user, 'pg_read_server_files', 'MEMBER') AS can_read_server_files,
                    pg_has_role(current_user, 'pg_write_server_files', 'MEMBER') AS can_write_server_files
                FROM pg_roles AS role
                JOIN pg_database AS database ON database.datname = current_database()
                WHERE role.rolname = current_user
                """
            )
            row = cursor.fetchone()

        if row is None:
            raise CommandError("Unable to inspect the current PostgreSQL role.")

        labels = (
            "SUPERUSER", "CREATEDB", "CREATEROLE", "REPLICATION", "BYPASSRLS",
            "database ownership", "schema CREATE", "database CREATE",
            "pg_read_all_data", "pg_write_all_data", "pg_execute_server_program",
            "pg_read_server_files", "pg_write_server_files",
        )
        elevated = [label for label, enabled in zip(labels, row, strict=True) if enabled]
        if elevated:
            raise CommandError(
                "The configured runtime role has privileges that are not allowed: "
                + ", ".join(elevated)
                + ". Use a separate migration role for schema changes."
            )

        self.stdout.write(self.style.SUCCESS(
            "Runtime PostgreSQL role passed least-privilege checks. "
            "Schema migrations must use the separate migration credential."
        ))
