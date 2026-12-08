"""Execute one database-backed ingestion attempt in a Django-managed thread."""
import logging
import random
import time
import uuid

from django.conf import settings
from django.db import OperationalError, close_old_connections

from project.models import ProjectIngestionJob
from project.worker import claim_job, process_claimed_job

logger = logging.getLogger(__name__)


def _claim_with_sqlite_retries(job_id, worker_id):
    attempts = max(1, int(getattr(settings, "INGESTION_DB_LOCK_RETRIES", 5)))
    for attempt in range(attempts):
        try:
            return claim_job(worker_id, job_id=job_id)
        except OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt + 1 >= attempts:
                raise
            time.sleep(min(0.5, 0.025 * (2 ** attempt)) + random.uniform(0, 0.025))


def process_ingestion_job(job_id: str) -> bool:
    """Claim and process one eligible job; return whether a claim was made."""
    close_old_connections()
    worker_id = uuid.uuid4()
    try:
        job = _claim_with_sqlite_retries(job_id, worker_id)
        if job is None:
            logger.info("Ingestion task found no eligible claim job=%s", job_id)
            return False
        if job.status != ProjectIngestionJob.Status.RUNNING or job.worker_id != worker_id:
            logger.warning("Claim returned an unexpected job state job=%s", job_id)
            return False
        process_claimed_job(job, worker_id)
        return True
    finally:
        close_old_connections()
