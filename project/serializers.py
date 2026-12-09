from django.urls import reverse
from rest_framework import serializers

from .models import Project, ProjectVersion, ProjectIngestionJob


class ProjectSerializer(serializers.ModelSerializer):
    latest_version = serializers.SerializerMethodField()
    version_count = serializers.IntegerField(source="versions.count", read_only=True)

    class Meta:
        model = Project
        fields = ("id", "uuid", "name", "description", "created_at", "updated_at", "version_count", "latest_version")
        read_only_fields = ("id", "uuid", "created_at", "updated_at", "version_count", "latest_version")

    def get_latest_version(self, obj):
        version = obj.versions.filter(extraction_status=ProjectVersion.Status.READY).first()
        return version.version_number if version else None


class ProjectVersionSerializer(serializers.ModelSerializer):
    understanding_url = serializers.SerializerMethodField()

    class Meta:
        model = ProjectVersion
        fields = (
            "id", "uuid", "version_number", "version_label", "source_type", "original_filename",
            "original_size", "created_at", "extraction_status", "extracted_file_count",
            "extracted_directory_count", "extracted_size", "understanding_url",
        )
        read_only_fields = fields

    def get_understanding_url(self, version):
        if version.extraction_status == ProjectVersion.Status.READY:
            return reverse("project-understanding", args=(version.project.uuid, version.uuid))
        return None


class IngestionJobSerializer(serializers.ModelSerializer):
    version_id = serializers.UUIDField(source="project_version.uuid", read_only=True)

    class Meta:
        model = ProjectIngestionJob
        fields = ("uuid", "version_id", "status", "current_stage", "progress_percentage", "files_processed", "total_files", "bytes_extracted", "expected_bytes", "attempt_count", "heartbeat_at", "last_error_code", "last_error_message", "created_at", "started_at", "completed_at", "updated_at")
        read_only_fields = fields


class UploadSerializer(serializers.Serializer):
    archive = serializers.FileField()
    version_label = serializers.CharField(max_length=100, required=False, allow_blank=True)

    def validate_archive(self, archive):
        from django.conf import settings
        maximum = getattr(settings, "MAX_PROJECT_UPLOAD_SIZE", 100 * 1024 * 1024)
        if archive.size > maximum:
            raise serializers.ValidationError("Archive exceeds the configured upload limit.")
        if not archive.name.lower().endswith(".zip"):
            raise serializers.ValidationError("Only ZIP archives are accepted.")
        return archive
