import uuid

from django.conf import settings
from django.db import models


class Project(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="projects")
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)

    def __str__(self):
        return self.name


class ProjectVersion(models.Model):
    class SourceType(models.TextChoices):
        ZIP = "ZIP", "ZIP archive"
        FOLDER = "FOLDER", "Folder"
        GITHUB = "GITHUB", "GitHub"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        FINALIZING = "FINALIZING", "Finalizing"
        READY = "READY", "Ready"
        REJECTED = "REJECTED", "Rejected"
        FAILED = "FAILED", "Failed"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    version_label = models.CharField(max_length=100, blank=True)
    source_type = models.CharField(max_length=12, choices=SourceType.choices, default=SourceType.ZIP)
    original_filename = models.CharField(max_length=255)
    original_size = models.PositiveBigIntegerField()
    original_sha256 = models.CharField(max_length=64)
    original_storage_key = models.CharField(max_length=500)
    workspace_storage_key = models.CharField(max_length=500, blank=True)
    manifest_storage_key = models.CharField(max_length=500, blank=True)
    extraction_status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    extracted_file_count = models.PositiveIntegerField(default=0)
    extracted_directory_count = models.PositiveIntegerField(default=0)
    extracted_size = models.PositiveBigIntegerField(default=0)
    reserved_extracted_size = models.PositiveBigIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="project_versions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-version_number",)
        constraints = [models.UniqueConstraint(fields=("project", "version_number"), name="uniq_project_version_number")]


class ProjectIngestionJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        RUNNING = "RUNNING", "Running"
        FINALIZING = "FINALIZING", "Finalizing"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        REJECTED = "REJECTED", "Rejected"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    project_version = models.ForeignKey(ProjectVersion, on_delete=models.CASCADE, related_name="jobs")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    current_stage = models.CharField(max_length=40, default="RECEIVING")
    progress_percentage = models.PositiveSmallIntegerField(default=0)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)
    worker_id = models.UUIDField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    lease_generation = models.PositiveIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    failure_category = models.CharField(max_length=32, blank=True)
    files_processed = models.PositiveIntegerField(default=0)
    total_files = models.PositiveIntegerField(default=0)
    bytes_extracted = models.PositiveBigIntegerField(default=0)
    expected_bytes = models.PositiveBigIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    last_error_code = models.CharField(max_length=64, blank=True)
    last_error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=("status", "created_at")),
            models.Index(fields=("status", "lease_expires_at")),
        ]
