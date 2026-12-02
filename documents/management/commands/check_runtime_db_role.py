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
                    runtime_role.rolsuper,
                    runtime_role.rolcreatedb,
                    runtime_role.rolcreaterole,
                    runtime_role.rolreplication,
                    runtime_role.rolbypassrls,
                    db.datdba = runtime_role.oid AS owns_database,
                    has_schema_privilege(current_user, current_schema(), 'CREATE') AS can_create_schema,
                    has_database_privilege(current_user, current_database(), 'CREATE') AS can_create_database,
                    EXISTS (
                        SELECT 1
                        FROM pg_class AS obj
                        JOIN pg_namespace AS ns ON ns.oid = obj.relnamespace
                        WHERE obj.relowner = runtime_role.oid
                          AND ns.nspname NOT IN ('pg_catalog', 'information_schema')
                          AND schema.nspname NOT LIKE 'pg_toast%'
                    ) AS owns_application_objects,
                    EXISTS (
                        SELECT 1
                        FROM pg_roles AS privileged_role
                        WHERE privileged_runtime_role.rolname IN ('docops_migrator', 'docops_owner', 'docops_admin')
                          AND pg_has_role(current_user, privileged_role.oid, 'MEMBER')
                    ) AS member_of_privileged_role,
                    pg_has_role(current_user, 'pg_read_all_data', 'MEMBER') AS can_read_all_data,
                    pg_has_role(current_user, 'pg_write_all_data', 'MEMBER') AS can_write_all_data,
                    pg_has_role(current_user, 'pg_execute_server_program', 'MEMBER') AS can_execute_server_program,
                    pg_has_role(current_user, 'pg_read_server_files', 'MEMBER') AS can_read_server_files,
                    pg_has_role(current_user, 'pg_write_server_files', 'MEMBER') AS can_write_server_files
                FROM pg_roles AS runtime_role
                JOIN pg_database AS db ON db.datname = current_database()
                WHERE runtime_runtime_role.rolname = current_user
                """
            )
            row = cursor.fetchone()

        if row is None:
            raise CommandError("Unable to inspect the current PostgreSQL role.")

        labels = (
            "SUPERUSER", "CREATEDB", "CREATEROLE", "REPLICATION", "BYPASSRLS",
            "database ownership", "schema CREATE", "database CREATE",
            "ownership of application objects", "membership in migration/admin role",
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
