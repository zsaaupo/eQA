import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]

    operations = [
        migrations.CreateModel(
            name="Project",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)), ("name", models.CharField(max_length=150)), ("description", models.TextField(blank=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("owner", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="projects", to=settings.AUTH_USER_MODEL))],
            options={"ordering": ("-updated_at",)},
        ),
        migrations.CreateModel(
            name="ProjectVersion",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)), ("version_number", models.PositiveIntegerField()), ("version_label", models.CharField(blank=True, max_length=100)), ("source_type", models.CharField(choices=[("ZIP", "ZIP archive"), ("FOLDER", "Folder"), ("GITHUB", "GitHub")], default="ZIP", max_length=12)), ("original_filename", models.CharField(max_length=255)), ("original_size", models.PositiveBigIntegerField()), ("original_sha256", models.CharField(max_length=64)), ("original_storage_key", models.CharField(max_length=500)), ("workspace_storage_key", models.CharField(blank=True, max_length=500)), ("manifest_storage_key", models.CharField(blank=True, max_length=500)), ("extraction_status", models.CharField(choices=[("PENDING", "Pending"), ("PROCESSING", "Processing"), ("READY", "Ready"), ("REJECTED", "Rejected"), ("FAILED", "Failed")], default="PENDING", max_length=12)), ("extracted_file_count", models.PositiveIntegerField(default=0)), ("extracted_directory_count", models.PositiveIntegerField(default=0)), ("extracted_size", models.PositiveBigIntegerField(default=0)), ("created_at", models.DateTimeField(auto_now_add=True)), ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="project_versions", to=settings.AUTH_USER_MODEL)), ("project", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="versions", to="project.project"))],
            options={"ordering": ("-version_number",)},
        ),
        migrations.AddConstraint(model_name="projectversion", constraint=models.UniqueConstraint(fields=("project", "version_number"), name="uniq_project_version_number")),
        migrations.CreateModel(
            name="ProjectIngestionJob",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)), ("status", models.CharField(choices=[("PENDING", "Pending"), ("RUNNING", "Running"), ("SUCCEEDED", "Succeeded"), ("REJECTED", "Rejected"), ("FAILED", "Failed"), ("CANCELLED", "Cancelled")], default="PENDING", max_length=12)), ("current_stage", models.CharField(default="RECEIVING", max_length=40)), ("progress_percentage", models.PositiveSmallIntegerField(default=0)), ("attempt_count", models.PositiveSmallIntegerField(default=0)), ("max_attempts", models.PositiveSmallIntegerField(default=3)), ("started_at", models.DateTimeField(blank=True, null=True)), ("completed_at", models.DateTimeField(blank=True, null=True)), ("last_error_code", models.CharField(blank=True, max_length=64)), ("last_error_message", models.TextField(blank=True)), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("project_version", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="jobs", to="project.projectversion"))],
        ),
        migrations.AddIndex(model_name="projectingestionjob", index=models.Index(fields=["status", "created_at"], name="project_pro_status_58a1cf_idx")),
    ]
