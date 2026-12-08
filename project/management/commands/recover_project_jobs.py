"""Run ingestion recovery once for an administrator."""
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from project.services.ingestion_recovery import run_recovery


class Command(BaseCommand):
    help = "Reconcile interrupted ingestion jobs and schedule eligible pending jobs."

    def handle(self, *args, **options):
        close_old_connections()
        try:
            succeeded = run_recovery()
        finally:
            close_old_connections()
        if not succeeded:
            raise CommandError("Project ingestion recovery failed; see the application log.")
        self.stdout.write(self.style.SUCCESS("Project ingestion recovery completed."))
