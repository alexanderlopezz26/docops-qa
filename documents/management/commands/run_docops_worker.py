"""Persistent background worker command for draining DocOps processing jobs."""

import time

from django.core.management.base import BaseCommand

from documents.job_queue import drain_pending_jobs, recover_stale_jobs


class Command(BaseCommand):
    help = "Process queued DocOps document extraction jobs with crash recovery and fault isolation."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Drain currently queued jobs and exit.")
        parser.add_argument("--poll-seconds", type=float, default=2.0, help="Polling interval when running continuously.")
        parser.add_argument("--limit", type=int, default=50, help="Maximum jobs per poll cycle.")
        parser.add_argument("--stale-seconds", type=int, default=120, help="Recover RUNNING jobs older than this threshold.")

    def handle(self, *args, **options):
        recovered = recover_stale_jobs(stale_after_seconds=options["stale_seconds"])
        if recovered:
            self.stdout.write(f"Recovered {recovered} stale job(s).")

        while True:
            stats = drain_pending_jobs(limit=options["limit"], manage_connections=False)
            if stats["processed"]:
                self.stdout.write(
                    f"Processed {stats['processed']} job(s): "
                    f"completed={stats['completed']} retrying={stats['retrying']} failed={stats['failed']}"
                )
            if options["once"]:
                break
            time.sleep(max(0.2, options["poll_seconds"]))
