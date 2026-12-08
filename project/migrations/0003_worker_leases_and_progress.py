import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("project", "0002_rename_project_pro_status_58a1cf_idx_project_pro_status_24e701_idx")]

    operations = [
        migrations.AddField(model_name="projectingestionjob", name="worker_id", field=models.UUIDField(blank=True, null=True)),
        migrations.AddField(model_name="projectingestionjob", name="heartbeat_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="projectingestionjob", name="lease_expires_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="projectingestionjob", name="lease_generation", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="projectingestionjob", name="next_retry_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="projectingestionjob", name="failure_category", field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name="projectingestionjob", name="files_processed", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="projectingestionjob", name="total_files", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="projectingestionjob", name="bytes_extracted", field=models.PositiveBigIntegerField(default=0)),
        migrations.AddField(model_name="projectingestionjob", name="expected_bytes", field=models.PositiveBigIntegerField(default=0)),
        migrations.AddIndex(model_name="projectingestionjob", index=models.Index(fields=["status", "lease_expires_at"], name="proj_job_status_lease_idx")),
    ]
