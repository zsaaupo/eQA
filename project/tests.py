"""API tests for project management and ZIP intake endpoints."""

import io
import tempfile
import uuid
import zipfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from django.utils import timezone
from datetime import timedelta

from .models import Project, ProjectIngestionJob, ProjectVersion
from .worker import claim_job, recover_stale_jobs
from .worker import verify_published_snapshot
from .worker_lock import WorkerAlreadyRunning, WorkerProcessLock
from .intake import _safe_member_name

User = get_user_model()


def make_zip(files=None):
    """Return a valid in-memory ZIP archive for upload tests."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in (files or {"src/main.py": "print('not executed')\n"}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


class ProjectAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.temp_storage = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            PROJECT_STORAGE_ROOT=Path(self.temp_storage.name),
            MAX_PROJECT_UPLOAD_SIZE=1024 * 1024,
            PROJECT_MIN_FREE_DISK_SPACE=0,
            INGESTION_AUTO_RECOVERY=False,
            REST_FRAMEWORK={"DEFAULT_THROTTLE_RATES": {"project_upload": "1000/hour", "project_job_control": "1000/hour"}},
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(self.temp_storage.cleanup)

        self.user = User.objects.create_user(username="owner", password="test-password")
        self.other_user = User.objects.create_user(username="other", password="test-password")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.project = Project.objects.create(owner=self.user, name="Sample project", description="Test project")

    def upload(self, project=None, name="sample.zip", content=None, version_label=""):
        project = project or self.project
        archive = SimpleUploadedFile(
            name,
            content if content is not None else make_zip(),
            content_type="application/zip",
        )
        return self.client.post(
            f"/project/api/projects/{project.uuid}/versions/upload/",
            {"archive": archive, "version_label": version_label},
            format="multipart",
        )

    def test_create_and_list_projects_are_scoped_to_authenticated_user(self):
        response = self.client.post(
            "/project/api/new/",
            {"name": "New project", "description": "API-created"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["name"], "New project")

        Project.objects.create(owner=self.other_user, name="Private project")
        listed = self.client.get("/project/api/new/")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.data["results"]), 2)
        self.assertNotIn("Private project", [row["name"] for row in listed.data["results"]])

    def test_project_detail_does_not_reveal_another_users_project(self):
        hidden = Project.objects.create(owner=self.other_user, name="Hidden")
        response = self.client.get(f"/project/api/projects/{hidden.uuid}/")
        self.assertEqual(response.status_code, 404)

    def test_delete_project_removes_versions_jobs_and_private_storage(self):
        from .services.ingestion_service import process_ingestion_job

        ready = self.upload().data["data"]
        self.assertTrue(process_ingestion_job(ready["job_id"]))
        pending = self.upload().data["data"]
        other_project = Project.objects.create(owner=self.user, name="Other project")
        other_upload = self.upload(project=other_project).data["data"]
        projects_root = Path(self.temp_storage.name) / "projects"
        project_root = projects_root / str(self.project.uuid)
        self.assertTrue((project_root / "versions" / ready["version_id"] / "snapshot").is_dir())

        url = f"/project/api/projects/{self.project.uuid}/"
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(url)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Project.objects.filter(uuid=self.project.uuid).exists())
        self.assertFalse(ProjectVersion.objects.filter(project=self.project).exists())
        self.assertFalse(ProjectIngestionJob.objects.filter(uuid__in=[ready["job_id"], pending["job_id"]]).exists())
        self.assertFalse(project_root.exists())
        self.assertTrue((projects_root / str(other_project.uuid)).is_dir())
        self.assertTrue(ProjectIngestionJob.objects.filter(uuid=other_upload["job_id"]).exists())
        self.assertEqual(self.client.delete(url).status_code, 404)

    def test_delete_project_requires_owner_session_and_csrf_token(self):
        url = f"/project/api/projects/{self.project.uuid}/"
        client = APIClient(enforce_csrf_checks=True)
        self.assertEqual(client.delete(url).status_code, 403)
        client.force_login(self.other_user)
        csrf_token = client.get("/account/api/csrf/").data["csrfToken"]
        self.assertEqual(client.delete(url, HTTP_X_CSRFTOKEN=csrf_token).status_code, 404)
        client.force_login(self.user)
        self.assertEqual(client.delete(url).status_code, 403)
        csrf_token = client.get("/account/api/csrf/").data["csrfToken"]
        self.assertEqual(client.delete(url, HTTP_X_CSRFTOKEN=csrf_token).status_code, 204)

    def test_delete_project_conflicts_while_ingestion_is_active(self):
        uploaded = self.upload().data["data"]
        job = claim_job(uuid.uuid4(), job_id=uploaded["job_id"])
        url = f"/project/api/projects/{self.project.uuid}/"
        for active_status in (ProjectIngestionJob.Status.RUNNING, ProjectIngestionJob.Status.FINALIZING):
            with self.subTest(status=active_status):
                ProjectIngestionJob.objects.filter(pk=job.pk).update(status=active_status)
                self.assertEqual(self.client.delete(url).status_code, 409)
                self.assertTrue(Project.objects.filter(uuid=self.project.uuid).exists())
                self.assertTrue((Path(self.temp_storage.name) / job.project_version.original_storage_key).is_file())

    def test_anonymous_user_cannot_list_projects(self):
        response = APIClient().get("/project/api/new/")
        # DRF returns 403 for unauthenticated requests with session auth when
        # the active authenticator does not provide a WWW-Authenticate header.
        self.assertEqual(response.status_code, 403)

    def test_valid_zip_upload_creates_version_job_and_private_original(self):
        payload = make_zip({"dir/hello.txt": "hello", "settings.py": "# source only"})
        response = self.upload(content=payload, version_label="baseline")
        self.assertEqual(response.status_code, 202, response.data)
        version = ProjectVersion.objects.get(uuid=response.data["data"]["version_id"])
        job = ProjectIngestionJob.objects.get(uuid=response.data["data"]["job_id"])
        self.assertEqual(version.project, self.project)
        self.assertEqual(version.version_number, 1)
        self.assertEqual(version.version_label, "baseline")
        self.assertEqual(version.original_size, len(payload))
        self.assertEqual(version.reserved_extracted_size, len("hello") + len("# source only"))
        self.assertEqual(version.extraction_status, ProjectVersion.Status.PENDING)
        self.assertEqual(job.status, ProjectIngestionJob.Status.PENDING)
        self.assertTrue((Path(self.temp_storage.name) / version.original_storage_key).is_file())
        self.assertEqual(
            (Path(self.temp_storage.name) / version.original_storage_key).read_bytes(), payload
        )

    def test_upload_schedules_only_after_commit(self):
        from unittest.mock import Mock, patch
        manager = Mock()
        manager.submit.return_value = True
        with patch("project.services.ingestion_recovery.trigger_startup_recovery"), \
             patch("project.services.thread_manager.get_ingestion_manager", return_value=manager):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.upload()
        self.assertEqual(response.status_code, 202)
        manager.submit.assert_called_once_with(response.data["data"]["job_id"])

    def test_single_job_service_processes_claimed_upload(self):
        from .services.ingestion_service import process_ingestion_job
        uploaded = self.upload(content=make_zip({"service.txt": "thread ready"}))
        self.assertTrue(process_ingestion_job(uploaded.data["data"]["job_id"]))
        version = ProjectVersion.objects.get(uuid=uploaded.data["data"]["version_id"])
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        self.assertEqual(version.extraction_status, ProjectVersion.Status.READY)
        self.assertEqual(job.status, ProjectIngestionJob.Status.SUCCEEDED)

    def test_due_pending_status_poll_can_schedule_job(self):
        from unittest.mock import Mock, patch
        uploaded = self.upload()
        job_id = uploaded.data["data"]["job_id"]
        manager = Mock()
        manager.submit.return_value = True
        with patch("project.services.ingestion_recovery.trigger_startup_recovery"), \
             patch("project.services.thread_manager.get_ingestion_manager", return_value=manager):
            with override_settings(INGESTION_AUTO_RECOVERY=True):
                response = self.client.get(f"/project/api/ingestion-jobs/{job_id}/")
        self.assertEqual(response.status_code, 200)
        manager.submit.assert_called_once_with(job_id)

    def test_each_upload_creates_a_distinct_version_and_preserves_previous_archive(self):
        first_data = make_zip({"one.txt": "first"})
        second_data = make_zip({"two.txt": "second"})
        first = self.upload(content=first_data)
        second = self.upload(content=second_data)
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 202)
        v1 = ProjectVersion.objects.get(uuid=first.data["data"]["version_id"])
        v2 = ProjectVersion.objects.get(uuid=second.data["data"]["version_id"])
        self.assertEqual((v1.version_number, v2.version_number), (1, 2))
        self.assertNotEqual(v1.original_storage_key, v2.original_storage_key)
        self.assertEqual((Path(self.temp_storage.name) / v1.original_storage_key).read_bytes(), first_data)

    def test_non_zip_extension_is_rejected(self):
        response = self.upload(name="source.tar", content=b"not a zip")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.project.versions.exists())

    def test_invalid_zip_signature_is_rejected(self):
        response = self.upload(content=b"not a zip archive")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.project.versions.exists())

    def test_corrupt_zip_is_rejected(self):
        damaged = make_zip()
        response = self.upload(content=damaged[:-8])
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.project.versions.exists())

    def test_upload_limit_is_enforced(self):
        response = self.upload(content=b"x" * (1024 * 1024 + 1))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.project.versions.exists())

    def test_upload_reserves_declared_extraction_bytes_against_user_quota(self):
        payload = make_zip({"large.txt": "1234567890"})
        with override_settings(PROJECT_MAX_STORAGE_PER_USER=len(payload) + 9):
            response = self.upload(content=payload)
        self.assertEqual(response.status_code, 413)
        self.assertFalse(self.project.versions.exists())

    def test_versions_and_job_status_are_owner_scoped(self):
        uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 202)
        version_id = uploaded.data["data"]["version_id"]
        job_id = uploaded.data["data"]["job_id"]
        versions = self.client.get(f"/project/api/projects/{self.project.uuid}/versions/")
        self.assertEqual(versions.status_code, 200)
        self.assertEqual(len(versions.data["results"]), 1)
        self.assertEqual(
            self.client.get(f"/project/api/projects/{self.project.uuid}/versions/{version_id}/").status_code,
            200,
        )
        self.assertEqual(self.client.get(f"/project/api/ingestion-jobs/{job_id}/").status_code, 200)

        other_client = APIClient()
        other_client.force_authenticate(self.other_user)
        self.assertEqual(other_client.get(f"/project/api/ingestion-jobs/{job_id}/").status_code, 404)
        self.assertEqual(
            other_client.get(f"/project/api/projects/{self.project.uuid}/versions/").status_code,
            404,
        )

    def test_manual_process_endpoint_only_queues_owned_pending_jobs(self):
        uploaded = self.upload()
        job_id = uploaded.data["data"]["job_id"]
        process_url = f"/project/api/ingestion-jobs/{job_id}/process/"
        response = self.client.post(process_url, format="json")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(ProjectIngestionJob.objects.get(uuid=job_id).status, ProjectIngestionJob.Status.PENDING)
        other = APIClient()
        other.force_authenticate(self.other_user)
        self.assertEqual(other.post(process_url, format="json").status_code, 404)

    def test_retry_only_accepts_failed_or_rejected_versions(self):
        uploaded = self.upload()
        version_id = uploaded.data["data"]["version_id"]
        response = self.client.post(
            f"/project/api/projects/{self.project.uuid}/versions/{version_id}/retry/",
            format="json",
        )
        self.assertEqual(response.status_code, 409)

        version = ProjectVersion.objects.get(uuid=version_id)
        version.extraction_status = ProjectVersion.Status.FAILED
        version.save(update_fields=("extraction_status",))
        retried = self.client.post(
            f"/project/api/projects/{self.project.uuid}/versions/{version_id}/retry/",
            format="json",
        )
        self.assertEqual(retried.status_code, 202)
        self.assertEqual(retried.data["status"], ProjectIngestionJob.Status.PENDING)

    def test_worker_extracts_files_and_writes_manifest(self):
        contents = {"src/main.py": "print('not executed')\n", "README": "sample"}
        uploaded = self.upload(content=make_zip(contents))
        self.assertEqual(uploaded.status_code, 202)
        call_command("process_project_jobs", once=True)

        version = ProjectVersion.objects.get(uuid=uploaded.data["data"]["version_id"])
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        root = Path(self.temp_storage.name)
        self.assertEqual(version.extraction_status, ProjectVersion.Status.READY)
        self.assertEqual(job.status, ProjectIngestionJob.Status.SUCCEEDED)
        workspace = root / version.workspace_storage_key
        self.assertEqual((workspace / "src" / "main.py").read_text(encoding="utf-8"), contents["src/main.py"])
        self.assertEqual((workspace / "README").read_text(encoding="utf-8"), contents["README"])
        self.assertEqual(version.extracted_file_count, 2)
        self.assertEqual(version.reserved_extracted_size, 0)
        manifest = (root / version.manifest_storage_key).read_text(encoding="utf-8")
        self.assertIn('"schema_version": "1.1"', manifest)
        self.assertIn('"path": "src/main.py"', manifest)
        self.assertNotIn(str(root), manifest)

    def test_worker_rejects_zip_slip_without_writing_outside_workspace(self):
        unsafe = make_zip({"../outside.txt": "should not be written"})
        uploaded = self.upload(content=unsafe)
        self.assertEqual(uploaded.status_code, 202)
        call_command("process_project_jobs", once=True)

        version = ProjectVersion.objects.get(uuid=uploaded.data["data"]["version_id"])
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        self.assertEqual(version.extraction_status, ProjectVersion.Status.REJECTED)
        self.assertEqual(job.status, ProjectIngestionJob.Status.REJECTED)
        self.assertEqual(job.last_error_code, "UNSAFE_ARCHIVE_PATH")
        self.assertFalse((Path(self.temp_storage.name).parent / "outside.txt").exists())

    def test_worker_claim_sets_lease_and_prevents_duplicate_claim(self):
        uploaded = self.upload()
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        worker_one = __import__("uuid").uuid4()
        worker_two = __import__("uuid").uuid4()
        claimed = claim_job(worker_one)
        self.assertEqual(claimed.pk, job.pk)
        self.assertEqual(claimed.worker_id, worker_one)
        self.assertIsNotNone(claimed.heartbeat_at)
        self.assertGreater(claimed.lease_expires_at, timezone.now())
        self.assertIsNone(claim_job(worker_two))

    def test_expired_lease_is_recovered_and_fenced_generation_increments(self):
        uploaded = self.upload()
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        first_worker = __import__("uuid").uuid4()
        claimed = claim_job(first_worker)
        old_generation = claimed.lease_generation
        ProjectIngestionJob.objects.filter(pk=claimed.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(recover_stale_jobs(), 1)
        ProjectIngestionJob.objects.filter(pk=claimed.pk).update(next_retry_at=timezone.now() - timedelta(seconds=1))
        second_worker = __import__("uuid").uuid4()
        recovered = claim_job(second_worker)
        self.assertEqual(recovered.worker_id, second_worker)
        self.assertGreater(recovered.lease_generation, old_generation)

    def test_worker_process_lock_rejects_a_second_owner(self):
        lock_path = Path(self.temp_storage.name) / ".worker.lock"
        with WorkerProcessLock(lock_path):
            with self.assertRaises(WorkerAlreadyRunning):
                WorkerProcessLock(lock_path).acquire()

    def test_windows_unsafe_archive_names_are_rejected(self):
        for name in ("CON", "CON.txt", "NUL.log", "COM1.json", "folder/file:stream", "file.", "trailing ", "bad?.txt", "a/./b"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                _safe_member_name(zipfile.ZipInfo(name))

    def test_unicode_normalization_collision_and_file_directory_conflict_are_rejected(self):
        collision = io.BytesIO()
        with zipfile.ZipFile(collision, "w") as archive:
            archive.writestr("caf\u00e9.txt", "one")
            archive.writestr("cafe\u0301.txt", "two")
        uploaded = self.upload(content=collision.getvalue())
        call_command("process_project_jobs", once=True)
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        self.assertEqual(job.status, ProjectIngestionJob.Status.REJECTED)
        self.assertEqual(job.last_error_code, "DUPLICATE_ARCHIVE_PATH")

        conflict = self.upload(content=make_zip({"config": "file", "config/settings.py": "child"}))
        call_command("process_project_jobs", once=True)
        conflict_job = ProjectIngestionJob.objects.get(uuid=conflict.data["data"]["job_id"])
        self.assertEqual(conflict_job.status, ProjectIngestionJob.Status.REJECTED)
        self.assertEqual(conflict_job.last_error_code, "PATH_COLLISION")

    def test_publication_failure_does_not_mark_version_ready_and_keeps_source(self):
        from unittest.mock import patch
        uploaded = self.upload(content=make_zip({"a.txt": "safe"}))
        version = ProjectVersion.objects.get(uuid=uploaded.data["data"]["version_id"])
        archive_path = Path(self.temp_storage.name) / version.original_storage_key
        original_bytes = archive_path.read_bytes()
        with patch("project.intake.os.replace", side_effect=OSError("simulated rename failure")):
            call_command("process_project_jobs", once=True)
        version.refresh_from_db()
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        self.assertNotEqual(version.extraction_status, ProjectVersion.Status.READY)
        self.assertEqual(job.status, ProjectIngestionJob.Status.PENDING)
        self.assertEqual(archive_path.read_bytes(), original_bytes)
        self.assertFalse((Path(self.temp_storage.name) / "projects" / str(self.project.uuid) / "versions" / str(version.uuid) / "snapshot").exists())

    def test_stale_finalizing_job_reconciles_verified_published_snapshot(self):
        uploaded = self.upload(content=make_zip({"ready.txt": "verified"}))
        call_command("process_project_jobs", once=True)
        job = ProjectIngestionJob.objects.get(uuid=uploaded.data["data"]["job_id"])
        ProjectIngestionJob.objects.filter(pk=job.pk).update(
            status=ProjectIngestionJob.Status.FINALIZING,
            worker_id=__import__("uuid").uuid4(),
            lease_expires_at=timezone.now() - timedelta(seconds=1),
        )
        ProjectVersion.objects.filter(pk=job.project_version_id).update(extraction_status=ProjectVersion.Status.FINALIZING)
        self.assertEqual(recover_stale_jobs(), 1)
        job.refresh_from_db()
        self.assertEqual(job.status, ProjectIngestionJob.Status.SUCCEEDED)
        self.assertEqual(job.project_version.extraction_status, ProjectVersion.Status.READY)
        self.assertTrue(verify_published_snapshot(job.project_version))

    def test_persistent_worker_command_does_not_spawn_child_process_per_upload(self):
        from unittest.mock import patch
        with patch("subprocess.Popen") as popen:
            response = self.upload()
        self.assertEqual(response.status_code, 202)
        popen.assert_not_called()


class ProjectWorkspacePageTests(TestCase):
    def test_workspace_route_renders_project_and_upload_controls(self):
        response = self.client.get("/projects/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "projects.html")
        self.assertContains(response, 'id="create-project-form"')
        self.assertContains(response, 'id="project-list"')
        self.assertContains(response, 'id="project-detail"')
        self.assertContains(response, 'id="refresh-projects"')
        self.assertContains(response, "js/projects.js")

    def test_account_page_links_to_project_workspace(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/projects/"')
