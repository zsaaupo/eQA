import logging
import signal
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from project.models import ProjectIngestionJob
from project.worker import claim_job, process_claimed_job, recover_stale_jobs
from project.worker_lock import WorkerAlreadyRunning, WorkerProcessLock

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the persistent single-worker project ingestion service."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process at most one eligible job and exit.")
        parser.add_argument("--job-id", help="Process one specific pending job.")
        parser.add_argument("--poll-interval", type=float, default=None, help="Seconds between queue polls.")

    def handle(self, *args, **options):
        poll = options["poll_interval"] or getattr(settings, "PROJECT_JOB_POLL_INTERVAL", 3)
        self.stopping = False
        old_handlers = {}

        def stop(signum, frame):
            self.stopping = True
            self.stdout.write("Shutdown requested; finishing the current job before stopping.")

        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, stop)

        lock_path = Path(settings.PROJECT_STORAGE_ROOT) / ".worker.lock"
        try:
            with WorkerProcessLock(lock_path):
                worker_id = uuid.uuid4()
                logger.info("Project worker started worker_id=%s", worker_id)
                last_full_reconcile = 0.0
                while not self.stopping:
                    close_old_connections()
                    full_reconcile = time.monotonic() - last_full_reconcile >= 300
                    recover_stale_jobs(reconcile_ready=full_reconcile)
                    if full_reconcile:
                        last_full_reconcile = time.monotonic()
                    job = claim_job(worker_id, options.get("job_id"))
                    if job:
                        process_claimed_job(job, worker_id)
                        if options["once"] or options.get("job_id"):
                            break
                    elif options["once"] or options.get("job_id"):
                        break
                    else:
                        time.sleep(max(0.25, poll))
                logger.info("Project worker stopped worker_id=%s", worker_id)
        except WorkerAlreadyRunning as exc:
            raise CommandError(str(exc)) from exc
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
