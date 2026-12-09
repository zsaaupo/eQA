import hashlib
import logging
import os
import shutil
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import OperationalError, transaction
from django.utils import timezone
from django.http import Http404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.throttling import UserRateThrottle

from .models import Project, ProjectVersion, ProjectIngestionJob
from .serializers import ProjectSerializer, ProjectVersionSerializer, IngestionJobSerializer, UploadSerializer

logger = logging.getLogger(__name__)


def _queue_ingestion_after_commit(job_id):
    """Queue the durable pending job after commit; leave it recoverable on failure."""
    def submit():
        try:
            from .services.thread_manager import get_ingestion_manager
            if not get_ingestion_manager().submit(str(job_id)):
                logger.error("Ingestion scheduling deferred; job remains pending job_uuid=%s", job_id)
        except Exception:
            logger.exception("Ingestion scheduling failed; job remains pending job_uuid=%s", job_id)
    transaction.on_commit(submit)


class ProjectUploadThrottle(UserRateThrottle):
    scope = "project_upload"


class ProjectJobControlThrottle(UserRateThrottle):
    scope = "project_job_control"


class ProjectStorageQuotaExceeded(Exception):
    pass


def owned_project(user, project_id, *, for_update=False):
    projects = Project.objects.select_for_update() if for_update else Project.objects
    try:
        return projects.get(owner=user, uuid=project_id)
    except Project.DoesNotExist as exc:
        raise Http404 from exc


def remove_project_storage(project_id):
    try:
        root = Path(settings.PROJECT_STORAGE_ROOT).resolve()
        directory = root / "projects" / str(project_id)
        if directory.resolve() != directory:
            raise OSError("Project storage path resolves outside its expected location.")
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass
    except OSError:
        logger.exception("Could not remove private storage for deleted project_uuid=%s", project_id)


class ProjectListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .services.ingestion_recovery import trigger_startup_recovery
        trigger_startup_recovery()
        projects = Project.objects.filter(owner=request.user).prefetch_related("versions")
        return Response({"results": ProjectSerializer(projects, many=True).data})

    def post(self, request):
        serializer = ProjectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        project = serializer.save(owner=request.user)
        logger.info("Project created project_uuid=%s", project.uuid)
        return Response(ProjectSerializer(project).data, status=status.HTTP_201_CREATED)


class ProjectDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, project_id):
        project = owned_project(request.user, project_id)
        return Response(ProjectSerializer(project).data)

    def delete(self, request, project_id):
        try:
            with transaction.atomic():
                project = owned_project(request.user, project_id, for_update=True)
                job_statuses = set(ProjectIngestionJob.objects.select_for_update(of=("self",)).filter(
                    project_version__project=project,
                ).values_list("status", flat=True))
                if job_statuses.intersection((
                    ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING,
                )):
                    return Response(
                        {"detail": "This project has an upload being processed. Try again when processing finishes."},
                        status=status.HTTP_409_CONFLICT,
                    )
                project.delete()
                transaction.on_commit(lambda: remove_project_storage(project_id))
        except OperationalError as exc:
            # SQLite can reject a read-to-write upgrade when ingestion writes concurrently.
            if "locked" not in str(exc).lower():
                raise
            return Response(
                {"detail": "The project could not be deleted right now. Try again shortly."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        logger.info("Project deleted project_uuid=%s", project_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(csrf_protect, name="dispatch")
class ProjectVersionUploadView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ProjectUploadThrottle]

    def post(self, request, project_id):
        from .services.ingestion_recovery import trigger_startup_recovery
        trigger_startup_recovery()
        project = owned_project(request.user, project_id)
        serializer = UploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded = serializer.validated_data["archive"]
        storage_root = getattr(settings, "PROJECT_STORAGE_ROOT", settings.BASE_DIR / "private_storage")
        if ProjectIngestionJob.objects.filter(project_version__project__owner=request.user, status=ProjectIngestionJob.Status.PENDING).count() >= getattr(settings, "PROJECT_MAX_PENDING_JOBS_PER_USER", 10):
            return Response({"archive": ["You have reached the pending ingestion job limit."]}, status=429)
        if ProjectIngestionJob.objects.filter(project_version__project__owner=request.user, status__in=(ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING)).count() >= getattr(settings, "PROJECT_MAX_ACTIVE_JOBS_PER_USER", 2):
            return Response({"archive": ["You have reached the active ingestion job limit."]}, status=429)
        try:
            Path(storage_root).mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                Path(storage_root).chmod(0o700)
        except OSError:
            logger.exception("Unable to check project storage capacity")
            return Response({"archive": ["Project storage is temporarily unavailable."]}, status=503)
        archive = uploaded.file
        digest = hashlib.sha256()
        for chunk in uploaded.chunks():
            digest.update(chunk)
        uploaded.seek(0)
        archive.seek(0)
        saved_key = None
        try:
            # Confirm the ZIP directory can be read here. Full member validation
            # and CRC checks happen in the background worker, not in the request.
            with zipfile.ZipFile(archive) as zf:
                infos = zf.infolist()
                declared_extracted_size = sum(info.file_size for info in infos if not info.is_dir())
        except (zipfile.BadZipFile, OSError):
            return Response({"archive": ["File is not a valid ZIP archive."]}, status=400)
        if len(infos) > getattr(settings, "MAX_PROJECT_FILE_COUNT", 10000):
            return Response({"archive": ["Archive contains too many entries."]}, status=400)
        if declared_extracted_size > getattr(settings, "MAX_PROJECT_EXTRACTED_SIZE", 500 * 1024 * 1024):
            return Response({"archive": ["Declared extracted size exceeds the configured limit."]}, status=400)
        try:
            if shutil.disk_usage(storage_root).free < uploaded.size + declared_extracted_size + getattr(settings, "PROJECT_MIN_FREE_DISK_SPACE", 1024 * 1024 * 1024):
                return Response({"archive": ["Server storage is temporarily low. Please try again later."]}, status=503)
        except OSError:
            logger.exception("Unable to check project storage capacity")
            return Response({"archive": ["Project storage is temporarily unavailable."]}, status=503)

        version_uuid = __import__("uuid").uuid4()
        relative_key = f"projects/{project.uuid}/versions/{version_uuid}/source/original.zip"
        storage = FileSystemStorage(location=storage_root)
        try:
            with transaction.atomic():
                project = owned_project(request.user, project_id, for_update=True)
                version_number = (project.versions.values_list("version_number", flat=True).first() or 0) + 1
                user_versions = ProjectVersion.objects.filter(project__owner=request.user)
                used_bytes = sum(user_versions.values_list("original_size", flat=True))
                used_bytes += sum(user_versions.values_list("extracted_size", flat=True))
                used_bytes += sum(user_versions.values_list("reserved_extracted_size", flat=True))
                if used_bytes + uploaded.size + declared_extracted_size > getattr(settings, "PROJECT_MAX_STORAGE_PER_USER", 2 * 1024 * 1024 * 1024):
                    raise ProjectStorageQuotaExceeded
                version = ProjectVersion.objects.create(
                    uuid=version_uuid, project=project, version_number=version_number,
                    version_label=serializer.validated_data.get("version_label", ""),
                    original_filename=os.path.basename(uploaded.name)[:255], original_size=uploaded.size,
                    original_sha256=digest.hexdigest(), original_storage_key=relative_key,
                    reserved_extracted_size=declared_extracted_size,
                    created_by=request.user,
                )
                saved_key = storage.save(relative_key, uploaded)
                if os.name != "nt":
                    (Path(storage_root) / saved_key).chmod(0o600)
                version.original_storage_key = saved_key
                version.save(update_fields=("original_storage_key",))
                job = ProjectIngestionJob.objects.create(
                    project_version=version,
                    max_attempts=getattr(settings, "PROJECT_MAX_INGESTION_ATTEMPTS", 3),
                )
                _queue_ingestion_after_commit(job.uuid)
        except OSError:
            if saved_key:
                storage.delete(saved_key)
            logger.exception("Project upload storage failed project_uuid=%s", project.uuid)
            return Response({"error": "Could not store the uploaded archive."}, status=503)
        except ProjectStorageQuotaExceeded:
            if saved_key:
                storage.delete(saved_key)
            return Response({"archive": ["Your project storage quota would be exceeded."]}, status=413)
        except Exception:
            if saved_key:
                storage.delete(saved_key)
            raise
        logger.info("Project upload queued project_uuid=%s version_uuid=%s job_uuid=%s", project.uuid, version.uuid, job.uuid)
        return Response({"success": True, "message": "Project uploaded successfully. Processing has been queued.", "data": {"project_id": str(project.uuid), "version_id": str(version.uuid), "job_id": str(job.uuid), "status": job.status}}, status=status.HTTP_202_ACCEPTED)


class ProjectVersionListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, project_id):
        project = owned_project(request.user, project_id)
        return Response({"results": ProjectVersionSerializer(project.versions.all(), many=True).data})


class ProjectVersionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, project_id, version_id):
        project = owned_project(request.user, project_id)
        try:
            version = project.versions.get(uuid=version_id)
        except ProjectVersion.DoesNotExist as exc:
            raise Http404 from exc
        return Response(ProjectVersionSerializer(version).data)


class IngestionJobDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        from .services.ingestion_recovery import trigger_startup_recovery
        trigger_startup_recovery()
        try:
            job = ProjectIngestionJob.objects.select_related("project_version__project").get(uuid=job_id, project_version__project__owner=request.user)
        except ProjectIngestionJob.DoesNotExist as exc:
            raise Http404 from exc
        if (getattr(settings, "INGESTION_AUTO_RECOVERY", True) and
                job.status == ProjectIngestionJob.Status.PENDING and job.attempt_count < job.max_attempts and
                (job.next_retry_at is None or job.next_retry_at <= timezone.now())):
            from .services.thread_manager import get_ingestion_manager
            if not get_ingestion_manager().submit(str(job.uuid)):
                logger.info("Status poll could not schedule pending job_uuid=%s", job.uuid)
        return Response(IngestionJobSerializer(job).data)


class IngestionJobProcessView(APIView):
    """Schedule an owned pending job for the in-process ingestion pool."""
    permission_classes = [IsAuthenticated]
    throttle_classes = [ProjectJobControlThrottle]

    def post(self, request, job_id):
        from .services.ingestion_recovery import trigger_startup_recovery
        trigger_startup_recovery()
        try:
            job = ProjectIngestionJob.objects.select_related("project_version__project").get(
                uuid=job_id, project_version__project__owner=request.user
            )
        except ProjectIngestionJob.DoesNotExist as exc:
            raise Http404 from exc
        if (job.status != ProjectIngestionJob.Status.PENDING or job.attempt_count >= job.max_attempts or
                (job.next_retry_at and job.next_retry_at > timezone.now())):
            return Response({"error": "This job is not currently eligible to be started."}, status=409)
        _queue_ingestion_after_commit(job.uuid)
        return Response({"success": True, "message": "Job was submitted to the background processor.", "data": IngestionJobSerializer(job).data}, status=202)


class ProjectVersionRetryView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ProjectJobControlThrottle]

    def post(self, request, project_id, version_id):
        from .services.ingestion_recovery import trigger_startup_recovery
        trigger_startup_recovery()
        with transaction.atomic():
            project = owned_project(request.user, project_id, for_update=True)
            try:
                version = project.versions.get(uuid=version_id)
            except ProjectVersion.DoesNotExist as exc:
                raise Http404 from exc
            if version.extraction_status != ProjectVersion.Status.FAILED:
                return Response({"error": "Only retryable failed versions can be retried. Rejected uploads are permanent failures."}, status=409)
            job = version.jobs.select_for_update().order_by("-created_at").first()
            if job is None or job.attempt_count >= job.max_attempts or job.status in (
                ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING,
            ):
                return Response({"error": "This version is not eligible for retry."}, status=409)
            job.status = ProjectIngestionJob.Status.PENDING
            job.current_stage = "RECEIVING"
            job.progress_percentage = 0
            job.next_retry_at = None
            job.last_error_code = job.last_error_message = ""
            job.save()
            version.extraction_status = ProjectVersion.Status.PENDING
            version.save(update_fields=("extraction_status",))
            _queue_ingestion_after_commit(job.uuid)
        return Response(IngestionJobSerializer(job).data, status=202)
