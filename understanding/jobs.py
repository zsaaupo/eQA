"""Durable requests with one bounded local analysis worker."""

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import BoundedSemaphore

from django.db import close_old_connections, transaction
from django.db.models import F, Q
from django.utils import timezone

from project.models import ProjectVersion

from .discovery import ANALYZER_VERSION, analyze
from .models import AnalysisJob, InventoryRevision
from .snapshots import SnapshotIntegrityError, load_snapshot

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
LEASE_DURATION = timedelta(minutes=5)
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="project-understanding")
_slot = BoundedSemaphore()


def version_jobs(version):
    return AnalysisJob.objects.filter(
        version=version, snapshot_sha256=version.original_sha256, analyzer_version=ANALYZER_VERSION,
    )


def request_analysis(version):
    job, _ = version_jobs(version).get_or_create(
        version=version, snapshot_sha256=version.original_sha256, analyzer_version=ANALYZER_VERSION,
    )
    if job.status == AnalysisJob.Status.FAILED:
        if AnalysisJob.objects.filter(
            pk=job.pk, status=AnalysisJob.Status.FAILED, attempt_count__lt=MAX_ATTEMPTS,
        ).update(status=AnalysisJob.Status.QUEUED, failure_reason="", finished_at=None):
            transaction.on_commit(lambda: schedule(job.pk))
    elif should_schedule(job):
        transaction.on_commit(lambda: schedule(job.pk))


def should_schedule(job):
    return job.status == AnalysisJob.Status.QUEUED or (
        job.status == AnalysisJob.Status.RUNNING
        and job.lease_expires_at is not None
        and job.lease_expires_at <= timezone.now()
    )


def schedule(job_id):
    if not _slot.acquire(blocking=False):
        return
    try:
        _worker.submit(_run_in_thread, job_id)
    except RuntimeError:
        _slot.release()
        logger.exception("Could not submit understanding job %s", job_id)


def _run_in_thread(job_id):
    try:
        close_old_connections()
        while job_id is not None:
            process_analysis(job_id)
            job_id = _claimable_jobs(timezone.now()).order_by("pk").values_list("pk", flat=True).first()
    except Exception:
        logger.exception("Understanding worker stopped while handling job %s", job_id)
    finally:
        try:
            close_old_connections()
        finally:
            _slot.release()


def _claimable_jobs(now):
    return AnalysisJob.objects.filter(
        version__extraction_status=ProjectVersion.Status.READY,
        version__original_sha256=F("snapshot_sha256"), analyzer_version=ANALYZER_VERSION,
    ).filter(
        Q(status=AnalysisJob.Status.QUEUED)
        | Q(status=AnalysisJob.Status.RUNNING, lease_expires_at__lte=now),
    )


def process_analysis(job_id):
    now = timezone.now()
    claimable = _claimable_jobs(now).filter(pk=job_id)
    # Use this unique lease as a fencing token for the final write, even if a job is reclaimed
    # between the claim and the read of its input record.
    lease = now + LEASE_DURATION
    if not claimable.filter(attempt_count__lt=MAX_ATTEMPTS).update(
        status=AnalysisJob.Status.RUNNING,
        lease_expires_at=lease,
        attempt_count=F("attempt_count") + 1,
    ):
        claimable.filter(attempt_count__gte=MAX_ATTEMPTS).update(
            status=AnalysisJob.Status.FAILED, lease_expires_at=None, finished_at=now,
            failure_reason="Analysis was interrupted and reached its retry limit.",
        )
        return

    current = AnalysisJob.objects.filter(pk=job_id, status=AnalysisJob.Status.RUNNING, lease_expires_at=lease)
    job = current.select_related("version__project").first()
    if job is None:
        return
    try:
        snapshot = load_snapshot(job.version)
        result = analyze(snapshot)
        document = {
            "schema_version": "1",
            "analyzer_version": job.analyzer_version,
            "snapshot_id": str(job.version.uuid),
            "snapshot_sha256": job.snapshot_sha256,
            "manifest_sha256": snapshot.manifest_sha256,
            **result,
        }
        data = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (SnapshotIntegrityError, OSError):
        _fail(current, "The published snapshot could not be verified.")
        return
    except Exception:
        logger.exception("Static analysis failed for job %s", job_id)
        _fail(current, "Source analysis stopped before the inventory was published.")
        return

    status = AnalysisJob.Status.PARTIAL if result["partial"] else AnalysisJob.Status.COMPLETE
    now = timezone.now()
    with transaction.atomic():
        if current.filter(
            lease_expires_at__gt=now, version__extraction_status=ProjectVersion.Status.READY,
        ).update(status=status, lease_expires_at=None, finished_at=now):
            InventoryRevision.objects.create(
                job=job, manifest_sha256=snapshot.manifest_sha256,
                sha256=hashlib.sha256(data).hexdigest(), document=document,
            )


def _fail(current, reason):
    now = timezone.now()
    current.filter(lease_expires_at__gt=now).update(
        status=AnalysisJob.Status.FAILED, lease_expires_at=None, finished_at=now, failure_reason=reason,
    )
