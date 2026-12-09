from django.db import models


class AnalysisJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Analyzing source"
        COMPLETE = "complete", "Complete"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    version = models.ForeignKey("project.ProjectVersion", on_delete=models.CASCADE, related_name="analysis_jobs")
    snapshot_sha256 = models.CharField(max_length=64)
    analyzer_version = models.CharField(max_length=24)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    failure_reason = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("version", "snapshot_sha256", "analyzer_version"),
                name="unique_understanding_analysis",
            ),
        ]


class InventoryRevision(models.Model):
    """A published analysis artifact. Readers pin its exact manifest and digest."""

    job = models.OneToOneField(AnalysisJob, on_delete=models.CASCADE, related_name="inventory")
    manifest_sha256 = models.CharField(max_length=64)
    sha256 = models.CharField(max_length=64)
    document = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
