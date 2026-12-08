"""On-demand, single-flight reconciliation and scheduling after process startup."""
import logging
import threading

from django.conf import settings
from django.db import close_old_connections
from django.db.models import F, Q
from django.utils import timezone

from project.models import ProjectIngestionJob
from project.worker import recover_stale_jobs

logger = logging.getLogger(__name__)
_recovery_lock = threading.Lock()
_recovery_started = False


def schedule_pending_jobs(limit=None) -> int:
    """Submit due pending jobs until the manager reaches its bounded capacity."""
    if not getattr(settings, "INGESTION_AUTO_RECOVERY", True):
        return 0
    from .thread_manager import get_ingestion_manager

    manager = get_ingestion_manager()
    now = timezone.now()
    jobs = ProjectIngestionJob.objects.filter(
        status=ProjectIngestionJob.Status.PENDING,
        attempt_count__lt=F("max_attempts"),
    ).filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)).order_by("created_at")
    if limit is None:
        limit = max(1, int(getattr(settings, "INGESTION_MAX_PENDING_JOBS", 10)) +
                    int(getattr(settings, "INGESTION_MAX_ACTIVE_JOBS", 2)))
    submitted = 0
    for job_id in jobs.values_list("uuid", flat=True)[:limit]:
        if manager.submit(str(job_id)):
            submitted += 1
    return submitted


def run_recovery() -> bool:
    global _recovery_started
    close_old_connections()
    try:
        recover_stale_jobs(reconcile_ready=True)
        schedule_pending_jobs()
        return True
    except Exception:
        with _recovery_lock:
            _recovery_started = False
        logger.exception("Startup ingestion recovery failed; a later request can retry")
        return False
    finally:
        close_old_connections()


def trigger_startup_recovery() -> bool:
    """Kick off recovery once per process without delaying the request."""
    global _recovery_started
    if not getattr(settings, "INGESTION_AUTO_RECOVERY", True):
        return False
    with _recovery_lock:
        if _recovery_started:
            return False
        _recovery_started = True
    from .thread_manager import get_ingestion_manager
    if get_ingestion_manager().submit_task("__recovery__", run_recovery):
        return True
    # Keep recovery eligible for another request if submission could not start.
    with _recovery_lock:
        _recovery_started = False
    return False
