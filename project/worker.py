"""Reusable database-backed ingestion worker services."""
import json
import logging
import shutil
import time
import uuid
import zipfile
import random
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .intake import LeaseLost, extract_project_version
from .models import ProjectIngestionJob, ProjectVersion

logger = logging.getLogger(__name__)

SECURITY_ERRORS = {
    "UNSAFE_ARCHIVE_PATH", "DUPLICATE_ARCHIVE_PATH", "UNSUPPORTED_FILE_TYPE",
    "ENCRYPTED_ARCHIVE_UNSUPPORTED", "UNSUPPORTED_COMPRESSION",
    "COMPRESSION_RATIO_EXCEEDED", "EXTRACTED_SIZE_LIMIT_EXCEEDED",
    "INDIVIDUAL_FILE_LIMIT_EXCEEDED", "FILE_COUNT_LIMIT_EXCEEDED",
    "DIRECTORY_COUNT_LIMIT_EXCEEDED", "EMPTY_ARCHIVE", "WINDOWS_UNSAFE_NAME",
    "PATH_COLLISION", "CORRUPTED_ARCHIVE",
    "SNAPSHOT_CONFLICT",
    "STORAGE_QUOTA_EXCEEDED",
}


def quarantine_invalid_snapshot(version, job):
    root = Path(getattr(settings, "PROJECT_STORAGE_ROOT", settings.BASE_DIR / "private_storage")).resolve()
    source = root / "projects" / str(version.project.uuid) / "versions" / str(version.uuid) / "snapshot"
    if not source.exists():
        return True
    if verify_published_snapshot(version):
        return False
    quarantine_root = root / ".quarantine"
    quarantine_root.mkdir(parents=True, exist_ok=True)
    destination = quarantine_root / f"{version.uuid}_{job.uuid}_{job.lease_generation}"
    try:
        if destination.exists():
            return False
        source.replace(destination)
        logger.error("Quarantined invalid project snapshot version=%s job=%s", version.uuid, job.uuid)
        return True
    except OSError:
        logger.exception("Could not quarantine invalid project snapshot version=%s job=%s", version.uuid, job.uuid)
        return False


def _lease_seconds():
    return getattr(settings, "PROJECT_JOB_LEASE_SECONDS", 120)


def claim_job(worker_id, job_id=None):
    now = timezone.now()
    eligible = ProjectIngestionJob.objects.filter(
        status=ProjectIngestionJob.Status.PENDING,
        attempt_count__lt=F("max_attempts"),
    ).filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now))
    if job_id:
        eligible = eligible.filter(uuid=job_id)
    candidate = eligible.order_by("created_at").values("id", "lease_generation").first()
    if not candidate:
        return None
    generation = candidate["lease_generation"] + 1
    with transaction.atomic():
        claimed = ProjectIngestionJob.objects.filter(
            pk=candidate["id"], status=ProjectIngestionJob.Status.PENDING,
            attempt_count__lt=F("max_attempts"),
        ).filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)).update(
            status=ProjectIngestionJob.Status.RUNNING,
            current_stage="ARCHIVE_VALIDATION", worker_id=worker_id,
            heartbeat_at=now, lease_expires_at=now + timedelta(seconds=_lease_seconds()),
            lease_generation=F("lease_generation") + 1,
            attempt_count=F("attempt_count") + 1, started_at=now,
            completed_at=None, next_retry_at=None, failure_category="",
            last_error_code="", last_error_message="", progress_percentage=1,
            files_processed=0, total_files=0, bytes_extracted=0, expected_bytes=0,
        )
    return ProjectIngestionJob.objects.get(pk=candidate["id"]) if claimed else None


def _owns(job, worker_id, generation, states=None):
    states = states or (ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING)
    return ProjectIngestionJob.objects.filter(
        pk=job.pk, worker_id=worker_id, lease_generation=generation,
        status__in=states, lease_expires_at__gt=timezone.now(),
    ).exists()


def process_claimed_job(job, worker_id):
    generation = job.lease_generation
    version = job.project_version
    version.extraction_status = ProjectVersion.Status.PROCESSING
    version.save(update_fields=("extraction_status",))
    last_db_write = [0.0]

    def heartbeat(files=None, total=None, byte_count=None, expected=None, stage=None):
        now_mono = time.monotonic()
        interval = getattr(settings, "PROJECT_JOB_HEARTBEAT_INTERVAL", 15)
        if now_mono - last_db_write[0] < interval and stage is None:
            return
        now = timezone.now()
        updates = {"heartbeat_at": now, "lease_expires_at": now + timedelta(seconds=_lease_seconds()), "updated_at": now}
        if files is not None: updates["files_processed"] = files
        if total is not None: updates["total_files"] = total
        if byte_count is not None: updates["bytes_extracted"] = byte_count
        if expected is not None: updates["expected_bytes"] = expected
        if stage is not None: updates["current_stage"] = stage
        if total:
            updates["progress_percentage"] = min(90, max(5, int(files * 85 / total)))
        updated = ProjectIngestionJob.objects.filter(
            pk=job.pk, worker_id=worker_id, lease_generation=generation,
            status=ProjectIngestionJob.Status.RUNNING, lease_expires_at__gt=now,
        ).update(**updates)
        if not updated:
            raise LeaseLost("Worker lease expired or ownership changed.")
        last_db_write[0] = now_mono

    def begin_finalizing():
        now = timezone.now()
        with transaction.atomic():
            updated = ProjectIngestionJob.objects.filter(
                pk=job.pk, worker_id=worker_id, lease_generation=generation,
                status=ProjectIngestionJob.Status.RUNNING, lease_expires_at__gt=now,
            ).update(status=ProjectIngestionJob.Status.FINALIZING, current_stage="FINALIZATION", heartbeat_at=now,
                     lease_expires_at=now + timedelta(seconds=_lease_seconds()), updated_at=now)
            if not updated:
                raise LeaseLost("Worker lost ownership before snapshot publication.")
            ProjectVersion.objects.filter(pk=version.pk, extraction_status=ProjectVersion.Status.PROCESSING).update(extraction_status=ProjectVersion.Status.FINALIZING)

    logger.info("Ingestion started project=%s version=%s job=%s worker=%s attempt=%s generation=%s", version.project.uuid, version.uuid, job.uuid, worker_id, job.attempt_count, generation)
    try:
        result = extract_project_version(version, job, heartbeat=heartbeat, begin_finalizing=begin_finalizing,
                                         still_owner=lambda: _owns(job, worker_id, generation))
        now = timezone.now()
        updated = ProjectIngestionJob.objects.filter(
            pk=job.pk, worker_id=worker_id, lease_generation=generation,
            status=ProjectIngestionJob.Status.FINALIZING, lease_expires_at__gt=now,
        ).update(status=ProjectIngestionJob.Status.SUCCEEDED, current_stage="COMPLETED",
                 progress_percentage=100, completed_at=now, heartbeat_at=now,
                 lease_expires_at=None, worker_id=None, updated_at=now)
        if not updated:
            raise LeaseLost("Worker lost ownership after snapshot publication; recovery will reconcile it.")
        logger.info("Ingestion complete project=%s version=%s job=%s files=%s bytes=%s duration=%.2f", version.project.uuid, version.uuid, job.uuid, result["files"], result["size"], result["duration"])
    except LeaseLost:
        logger.warning("Worker lost lease job=%s generation=%s", job.uuid, generation)
    except Exception as exc:
        message = str(exc)
        code = message.split(":", 1)[0] if ":" in message else "WORKER_ERROR"
        safe_message = message.split(":", 1)[1].strip() if ":" in message else "Processing failed due to a temporary or internal error."
        permanent = code in SECURITY_ERRORS or isinstance(exc, zipfile.BadZipFile)
        if isinstance(exc, zipfile.BadZipFile):
            code = "CORRUPTED_ARCHIVE"
            safe_message = "The uploaded ZIP archive is corrupted or failed its integrity check."
        now = timezone.now()
        if verify_published_snapshot(version):
            # The rename succeeded but the database completion step was
            # interrupted. Expire our own lease so the reconciliation pass
            # repairs the database before another attempt can run.
            ProjectIngestionJob.objects.filter(pk=job.pk, worker_id=worker_id, lease_generation=generation,
                                               status=ProjectIngestionJob.Status.FINALIZING,
                                               lease_expires_at__gt=now).update(worker_id=None, lease_expires_at=now - timedelta(seconds=1), updated_at=now)
            logger.exception("Snapshot published; deferring database reconciliation job=%s", job.uuid)
            return
        current = ProjectIngestionJob.objects.filter(pk=job.pk, worker_id=worker_id, lease_generation=generation,
                                                     status__in=(ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING),
                                                     lease_expires_at__gt=now).values("attempt_count", "max_attempts").first()
        if not current:
            logger.warning("Skipping stale worker failure update job=%s generation=%s", job.uuid, generation)
            return
        can_retry = not permanent and current["attempt_count"] < current["max_attempts"]
        delay = min(getattr(settings, "PROJECT_RETRY_MAX_SECONDS", 300),
                    getattr(settings, "PROJECT_RETRY_BASE_SECONDS", 30) * (2 ** max(0, current["attempt_count"] - 1)))
        delay = max(1, int(delay * random.uniform(0.8, 1.2)))
        next_try = now + timedelta(seconds=delay) if can_retry else None
        job_status = ProjectIngestionJob.Status.REJECTED if permanent else (ProjectIngestionJob.Status.PENDING if can_retry else ProjectIngestionJob.Status.FAILED)
        version_status = ProjectVersion.Status.REJECTED if permanent else (ProjectVersion.Status.PENDING if can_retry else ProjectVersion.Status.FAILED)
        with transaction.atomic():
            updated = ProjectIngestionJob.objects.filter(pk=job.pk, worker_id=worker_id, lease_generation=generation,
                                                          status__in=(ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING),
                                                          lease_expires_at__gt=now).update(
                status=job_status, current_stage="RETRY_WAIT" if can_retry else "FAILED",
                last_error_code=code[:64], last_error_message=safe_message[:1000], failure_category="INPUT" if permanent else "INFRASTRUCTURE",
                completed_at=None if can_retry else now, next_retry_at=next_try, worker_id=None,
                heartbeat_at=now, lease_expires_at=None, updated_at=now)
            if updated:
                changes = {"extraction_status": version_status}
                if permanent:
                    changes["reserved_extracted_size"] = 0
                ProjectVersion.objects.filter(pk=version.pk).update(**changes)
            else:
                logger.warning("Worker lease changed during failure handling job=%s generation=%s", job.uuid, generation)
        logger.exception("Ingestion failed project=%s version=%s job=%s code=%s retry=%s", version.project.uuid, version.uuid, job.uuid, code, can_retry)


def verify_published_snapshot(version, full_integrity=True):
    root = Path(getattr(settings, "PROJECT_STORAGE_ROOT", settings.BASE_DIR / "private_storage"))
    snapshot = root / "projects" / str(version.project.uuid) / "versions" / str(version.uuid) / "snapshot"
    workspace = snapshot / "workspace" / "extracted_project"
    manifest_path = snapshot / "metadata" / "manifest.json"
    if not workspace.is_dir() or not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(manifest, dict) or not isinstance(manifest.get("workspace"), dict):
        return False
    if not (manifest.get("snapshot_id") == str(version.uuid) and manifest.get("project_id") == str(version.project.uuid) and manifest["workspace"].get("extraction_completed") is True):
        return False
    if not isinstance(manifest.get("files"), list):
        return False
    import hashlib
    try:
        if full_integrity:
            archive = (root / version.original_storage_key).resolve()
            if root.resolve() not in archive.parents or not archive.is_file() or archive.stat().st_size != version.original_size:
                return False
            archive_digest = hashlib.sha256()
            with archive.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    archive_digest.update(chunk)
            if archive_digest.hexdigest() != version.original_sha256:
                return False
        for item in manifest.get("files", []):
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                return False
            path = (workspace / Path(*item["path"].split("/"))).resolve()
            if workspace.resolve() not in path.parents or not path.is_file() or path.stat().st_size != item["size_bytes"]:
                return False
            if not full_integrity:
                continue
            digest = hashlib.sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != item["sha256"]:
                return False
    except (KeyError, OSError, TypeError):
        return False
    return True


def recover_stale_jobs(reconcile_ready=False):
    now = timezone.now()
    legacy_cutoff = now - timedelta(seconds=_lease_seconds())
    stale_q = Q(lease_expires_at__lt=now) | Q(lease_expires_at__isnull=True, started_at__lt=legacy_cutoff)
    stale = ProjectIngestionJob.objects.filter(status__in=(ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING)).filter(stale_q).select_related("project_version__project")
    recovered = 0
    for job in stale.iterator():
        version = job.project_version
        if verify_published_snapshot(version):
            root = f"projects/{version.project.uuid}/versions/{version.uuid}/snapshot"
            manifest_path = Path(settings.PROJECT_STORAGE_ROOT) / root / "metadata" / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            version.workspace_storage_key = f"{root}/workspace/extracted_project"
            version.manifest_storage_key = f"{root}/metadata/manifest.json"
            workspace_info = manifest.get("workspace", {})
            version.extracted_file_count = workspace_info.get("file_count", 0)
            version.extracted_directory_count = workspace_info.get("directory_count", 0)
            version.extracted_size = workspace_info.get("total_size_bytes", 0)
            version.reserved_extracted_size = 0
            version.extraction_status = ProjectVersion.Status.READY
            version.save(update_fields=("workspace_storage_key", "manifest_storage_key", "extracted_file_count", "extracted_directory_count", "extracted_size", "reserved_extracted_size", "extraction_status"))
            ProjectIngestionJob.objects.filter(pk=job.pk, lease_generation=job.lease_generation).filter(stale_q).update(status=ProjectIngestionJob.Status.SUCCEEDED, current_stage="COMPLETED", progress_percentage=100, worker_id=None, lease_expires_at=None, completed_at=now, updated_at=now)
        elif job.attempt_count < job.max_attempts and quarantine_invalid_snapshot(version, job):
            version.extraction_status = ProjectVersion.Status.PENDING
            version.reserved_extracted_size = max(version.reserved_extracted_size, version.extracted_size)
            version.save(update_fields=("extraction_status", "reserved_extracted_size"))
            ProjectIngestionJob.objects.filter(pk=job.pk, lease_generation=job.lease_generation).filter(stale_q).update(status=ProjectIngestionJob.Status.PENDING, current_stage="RECOVERED", worker_id=None, lease_expires_at=None, heartbeat_at=now, next_retry_at=now + timedelta(seconds=30), failure_category="INTERRUPTED", last_error_code="WORKER_INTERRUPTED", last_error_message="Worker stopped before completing this attempt.", updated_at=now)
        else:
            version.extraction_status = ProjectVersion.Status.FAILED
            version.reserved_extracted_size = 0
            version.save(update_fields=("extraction_status", "reserved_extracted_size"))
            ProjectIngestionJob.objects.filter(pk=job.pk, lease_generation=job.lease_generation).filter(stale_q).update(status=ProjectIngestionJob.Status.FAILED, current_stage="FAILED", worker_id=None, lease_expires_at=None, completed_at=now, failure_category="INTERRUPTED", last_error_code="WORKER_INTERRUPTED", last_error_message="Worker stopped and the retry limit was reached.", updated_at=now)
        recovered += 1
    # Mark ready records whose snapshot disappeared as inconsistent rather than
    # continuing to advertise them as available for analysis.
    ready_versions = ProjectVersion.objects.filter(extraction_status=ProjectVersion.Status.READY).select_related("project").iterator() if reconcile_ready else ()
    for version in ready_versions:
        if verify_published_snapshot(version, full_integrity=False):
            continue
        logger.error("Ready version has missing or invalid snapshot project=%s version=%s", version.project.uuid, version.uuid)
        job = version.jobs.order_by("-created_at").first()
        if job:
            can_retry = job.attempt_count < job.max_attempts and quarantine_invalid_snapshot(version, job)
            version.extraction_status = ProjectVersion.Status.PENDING if can_retry else ProjectVersion.Status.FAILED
            version.reserved_extracted_size = max(version.reserved_extracted_size, version.extracted_size) if can_retry else 0
            version.save(update_fields=("extraction_status", "reserved_extracted_size"))
            job.status = ProjectIngestionJob.Status.PENDING if can_retry else ProjectIngestionJob.Status.FAILED
            job.failure_category = "STORAGE"
            job.last_error_code = "SNAPSHOT_MISSING"
            job.last_error_message = "The finalized snapshot is missing or incomplete."
            job.next_retry_at = now + timedelta(seconds=30) if can_retry else None
            job.current_stage = "RECOVERED" if can_retry else "FAILED"
            job.save(update_fields=("status", "failure_category", "last_error_code", "last_error_message", "next_retry_at", "current_stage", "updated_at"))
            recovered += 1
    _cleanup_abandoned_staging(now)
    return recovered


def _cleanup_abandoned_staging(now):
    root = Path(getattr(settings, "PROJECT_STORAGE_ROOT", settings.BASE_DIR / "private_storage")).resolve()
    staging_root = root / ".staging"
    if not staging_root.is_dir():
        return
    retention = getattr(settings, "PROJECT_STAGING_RETENTION_HOURS", 24)
    cutoff = now.timestamp() - retention * 3600
    active_ids = set(ProjectIngestionJob.objects.filter(status__in=(ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING)).values_list("uuid", flat=True))
    for job_dir in staging_root.iterdir():
        try:
            job_uuid = uuid.UUID(job_dir.name)
        except ValueError:
            continue
        if job_uuid in active_ids or job_dir.resolve().parent != staging_root.resolve():
            continue
        try:
            if job_dir.stat().st_mtime < cutoff:
                shutil.rmtree(job_dir)
                logger.info("Removed abandoned ingestion staging directory job=%s", job_uuid)
        except OSError:
            logger.exception("Could not clean abandoned staging directory job=%s", job_uuid)
    quarantine = root / ".quarantine"
    if quarantine.is_dir():
        quarantine_cutoff = now.timestamp() - getattr(settings, "PROJECT_QUARANTINE_RETENTION_DAYS", 30) * 86400
        for artifact in quarantine.iterdir():
            try:
                if artifact.resolve().parent == quarantine.resolve() and artifact.stat().st_mtime < quarantine_cutoff:
                    shutil.rmtree(artifact) if artifact.is_dir() else artifact.unlink()
                    logger.info("Removed expired quarantine artifact name=%s", artifact.name)
            except OSError:
                logger.exception("Could not clean expired quarantine artifact name=%s", artifact.name)
