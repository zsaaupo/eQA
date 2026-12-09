import hashlib
import io
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from project.models import Project, ProjectVersion
from project.services.ingestion_service import process_ingestion_job

from .discovery import analyze
from .evidence import validate_source_evidence
from .jobs import process_analysis
from .models import AnalysisJob, InventoryRevision
from .views import version_understanding


SERIALIZER_SOURCE = (
    "from rest_framework import serializers as s\n"
    "raise RuntimeError('Static analysis must not execute this module')\n"
    "class Order(s.Serializer):\n"
    "    quantity = s.IntegerField(\n"
    "        min_value=0,\n"
    "    )\n"
)


def analyze_files(files):
    contents = {path: text.encode() for path, text in files.items()}
    return analyze(SimpleNamespace(
        files=[
            {"path": path, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in sorted(contents.items())
        ],
        read_source=lambda file: contents[file["path"]],
    ))


class UnderstandingDashboardTests(SimpleTestCase):
    def test_file_summary_counts_the_full_snapshot_across_pages(self):
        version = ProjectVersion(
            project=Project(name="Dashboard example"),
            extraction_status=ProjectVersion.Status.READY,
            version_number=1,
            original_filename="source.zip",
        )
        files = [
            {"path": f"app/file_{index}.py", "category": "source", "status": "parsed"}
            for index in range(25)
        ]
        files.extend([
            {"path": "app/broken.py", "category": "source", "status": "invalid"},
            {"path": "app/large.py", "category": "source", "status": "limited"},
            {"path": "requirements.txt", "category": "configuration", "status": "excluded"},
        ])
        job = AnalysisJob(version=version, status=AnalysisJob.Status.PARTIAL)
        job.inventory = InventoryRevision(
            job=job, document={"files": files, "components": [], "fields": [], "field_limit_reached": False},
        )
        request = RequestFactory().get("/understanding/", {"files": "2"})
        request.user = get_user_model()()
        with (
            patch("understanding.views.get_object_or_404", return_value=version),
            patch("understanding.views.version_jobs") as version_jobs,
        ):
            version_jobs.return_value.first.return_value = job
            response = version_understanding(request, version.project.uuid, version.uuid)

        self.assertContains(response, "<div><dt>Snapshot files</dt><dd>28</dd></div>", html=True)
        self.assertContains(response, "<div><dt>Files needing review</dt><dd>2</dd></div>", html=True)
        self.assertContains(
            response, '<span class="report-meter--parsed" style="--file-count: 25"></span>', html=True,
        )
        self.assertContains(
            response, '<span class="report-meter--excluded" style="--file-count: 1"></span>', html=True,
        )
        self.assertContains(response, "Page 2 of 2")
        self.assertContains(response, "app/broken.py")
        self.assertNotContains(response, "app/file_0.py")


class UnderstandingRoutesTests(SimpleTestCase):
    def test_report_shows_linked_and_unresolved_routes(self):
        source = (
            "from django.urls import include as mount, path as route, re_path\n"
            "from . import views\n"
            "from orders.views import OrderDetail\n\n"
            "urlpatterns = [\n"
            "    route('orders/<int:pk>/', OrderDetail.as_view()),\n"
            "    re_path(r'^legacy/$', views.legacy_order),\n"
            "    route('api/', mount('orders.api_urls')),\n"
            "    route('preview/', get_preview_view()),\n"
            "    route(prefix(), views.legacy_order),\n"
            "] + router.urls\n"
            "urlpatterns.append(route('', views.home))\n"
        )
        source_hash = hashlib.sha256(source.encode()).hexdigest()
        inventory = analyze_files({
            "orders/urls.py": source,
            "orders/views.py": (
                "class OrderDetail: pass\n"
                "def legacy_order(request): pass\n"
                "def home(request): pass\n"
            ),
            "orders/api_urls.py": "urlpatterns = []",
        })
        routes = inventory["routes"]
        self.assertEqual(
            [(route["pattern"], route["target"], route["status"]) for route in routes],
            [
                ("orders/<int:pk>/", "orders.views.OrderDetail", "linked"),
                ("^legacy/$", ".views.legacy_order", "linked"),
                ("api/", "orders.api_urls", "linked"),
                ("preview/", "", "unresolved"),
                (None, ".views.legacy_order", "unresolved"),
                (None, "", "unresolved"),
                ("", ".views.home", "linked"),
            ],
        )
        self.assertEqual(routes[2]["target_kind"], "include")
        self.assertEqual(routes[0]["source"], {
            "path": "orders/urls.py", "line_start": 6, "line_end": 6, "file_sha256": source_hash,
        })
        self.assertTrue(inventory["partial"])

        version = ProjectVersion(
            project=Project(name="Routes example"),
            extraction_status=ProjectVersion.Status.READY,
            version_number=1,
        )
        job = AnalysisJob(version=version, status=AnalysisJob.Status.PARTIAL)
        job.inventory = InventoryRevision(job=job, document=inventory)
        request = RequestFactory().get("/understanding/")
        request.user = get_user_model()()
        with (
            patch("understanding.views.get_object_or_404", return_value=version),
            patch("understanding.views.version_jobs") as version_jobs,
        ):
            version_jobs.return_value.first.return_value = job
            response = version_understanding(request, version.project.uuid, version.uuid)

        self.assertContains(response, "orders/&lt;int:pk&gt;/")
        self.assertContains(response, "orders.views.OrderDetail")
        self.assertContains(response, "<summary><code>orders/urls.py</code>, line 6</summary>", html=True)
        self.assertContains(response, "<dd>orders/views.py, line 1</dd>", html=True)
        self.assertContains(response, "Included URLconf")
        self.assertContains(response, "preview/")
        self.assertContains(response, "Unknown pattern", count=2)
        self.assertContains(response, "The linked view or included URLconf could not be identified.")
        self.assertContains(
            response, '<p class="report-badge report-badge--partial">Unresolved</p>', count=3, html=True,
        )

    def test_mounts_follow_source_urlconfs_and_preserve_multiple_prefixes(self):
        inventory = analyze_files({
            "checkout/config/urls.py": (
                "from django.urls import include, path\n"
                "urlpatterns = [path('api/', include('orders.urls')), path('alt/', include('orders.urls'))]\n"
            ),
            "checkout/orders/urls.py": (
                "from django.urls import include, path\n"
                "from . import detail_urls\n"
                "urlpatterns = [path('orders/', include((detail_urls, 'orders')))]\n"
            ),
            "checkout/orders/detail_urls.py": (
                "from django.urls import path, re_path\n"
                "from .views import detail as show\n"
                "urlpatterns = [path('<int:id>/', show), re_path(r'^search/$', show)]\n"
            ),
            "checkout/orders/views.py": "def detail(request, id): pass\n",
        })
        routes = {route["pattern"]: route for route in inventory["routes"]}
        detail = routes["<int:id>/"]
        self.assertEqual(routes["api/"]["target_source"]["path"], "checkout/orders/urls.py")
        self.assertEqual(routes["orders/"]["target_source"]["path"], "checkout/orders/detail_urls.py")
        self.assertEqual(detail["target_source"]["path"], "checkout/orders/views.py")
        self.assertEqual(detail["mounted_patterns"], ["/alt/orders/<int:id>/", "/api/orders/<int:id>/"])
        self.assertEqual(routes["^search/$"]["mounted_patterns"], [])
        self.assertFalse(inventory["partial"])

    def test_cycles_and_missing_or_ambiguous_targets_leave_other_routes_available(self):
        inventory = analyze_files({
            "config/urls.py": (
                "from django.urls import include, path\n"
                "from catalog.views import index\n"
                "from .views import removed\n"
                "urlpatterns = [path('api/', include('alpha.urls')), "
                "path('missing/', include('missing.urls')), path('catalog/', index), path('old/', removed)]\n"
            ),
            "config/views.py": "def home(request): pass\n",
            "alpha/urls.py": (
                "from django.urls import include, path\n"
                "urlpatterns = [path('beta/', include('beta.urls'))]\n"
            ),
            "beta/urls.py": (
                "from django.urls import include, path\n"
                "def notice(request): pass\n"
                "urlpatterns = [path('loop/', include('alpha.urls')), path('notice/', notice)]\n"
            ),
            "first/catalog/views.py": "def index(request): pass\n",
            "second/catalog/views.py": "def index(request): pass\n",
        })
        routes = {route["pattern"]: route for route in inventory["routes"]}
        self.assertEqual(routes["loop/"]["reason"], "Cyclic URLconf include.")
        self.assertEqual(routes["missing/"]["status"], "unresolved")
        self.assertIsNone(routes["missing/"]["target_source"])
        self.assertEqual(routes["catalog/"]["reason"], "Multiple source modules match the view.")
        self.assertEqual(routes["old/"]["reason"], "The view definition could not be found in its source module.")
        self.assertEqual(routes["notice/"]["status"], "linked")
        self.assertEqual(routes["notice/"]["mounted_patterns"], ["/api/beta/notice/"])
        self.assertTrue(inventory["partial"])

    def test_previous_route_report_stays_visible_and_offers_refresh(self):
        version = ProjectVersion(
            project=Project(name="Existing route report"),
            extraction_status=ProjectVersion.Status.READY,
            version_number=1,
        )
        previous = InventoryRevision(document={
            "files": [],
            "components": [],
            "fields": [],
            "routes": [{
                "pattern": "legacy/",
                "target": "orders.views.legacy",
                "target_kind": "view",
                "status": "linked",
                "source": {"path": "orders/urls.py", "line_start": 4, "line_end": 4, "file_sha256": "a" * 64},
            }],
        })
        request = RequestFactory().get("/understanding/")
        request.user = get_user_model()()
        with (
            patch("understanding.views.get_object_or_404", return_value=version),
            patch("understanding.views.version_jobs") as version_jobs,
            patch("understanding.views.InventoryRevision.objects.filter") as revisions,
        ):
            version_jobs.return_value.first.return_value = None
            revisions.return_value.order_by.return_value.first.return_value = previous
            response = version_understanding(request, version.project.uuid, version.uuid)

        self.assertContains(response, "legacy/")
        self.assertContains(response, "Refresh project detection")


DETECTION_SOURCE = {
    "config/settings.py": "INSTALLED_APPS = ['orders.apps.OrdersConfig', 'catalog']\nROOT_URLCONF = 'orders.urls'\n",
    "requirements.txt": "Django>=5.2,<6\ndjangorestframework==3.16.1\n",
    "pyproject.toml": '[project]\nname = "fulfillment"\nrequires-python = ">=3.12"\n',
    "catalog/__init__.py": "",
    "orders/apps.py": "from django.apps import AppConfig\nclass OrdersConfig(AppConfig):\n    name = 'orders'\n",
    "orders/models/stock.py": (
        "from django.db import models as db\n"
        "from django.core.validators import MinValueValidator as minimum\n"
        "from .base import SharedBase\n"
        "class Stock(db.Model):\n"
        "    quantity = db.IntegerField(null=False, validators=[minimum(0)])\n"
        "    product = db.ForeignKey('catalog.Product', on_delete=db.CASCADE)\n"
        "    class Meta:\n"
        "        constraints = [db.CheckConstraint(condition=db.Q(quantity__gte=0), name='qty_min')]\n"
        "class Legacy(SharedBase): pass\n"
    ),
    "orders/serializers.py": (
        "from rest_framework import serializers as s\n"
        "class StockInput(s.Serializer):\n"
        "    quantity = s.IntegerField(min_value=0)\n"
        "    note = s.CharField()\n"
    ),
    "orders/views.py": (
        "from rest_framework.decorators import api_view\n"
        "from rest_framework.viewsets import ViewSet\n"
        "@api_view(['GET'])\n"
        "def ping(request): pass\n"
        "class StockViewSet(ViewSet):\n"
        "    def create(self, request): pass\n"
    ),
    "orders/urls.py": (
        "from django.urls import path\n"
        "from rest_framework.routers import SimpleRouter\n"
        "from .views import ping, StockViewSet\n"
        "router = SimpleRouter()\n"
        "router.register('stock-generated', StockViewSet, basename='stock')\n"
        "urlpatterns = [path('ping/', ping), path('stock/', StockViewSet.as_view({'post': 'create'}))] + router.urls\n"
    ),
    "orders/broken.py": "def broken(:\n",
    "tools/app.py": "from flask import Flask\n",
}


class UnderstandingDetectionTests(SimpleTestCase):
    def test_identifies_components_models_operations_and_python_declarations(self):
        inventory = analyze_files(DETECTION_SOURCE)
        components = {component["root"]: component for component in inventory["components"]}
        self.assertEqual(components["orders"]["name"], "orders")
        self.assertEqual(components["orders"]["frameworks"], ["Django", "Django REST Framework"])
        self.assertEqual(components["orders"]["framework_version"], "Unknown")
        self.assertIn("catalog", components)
        self.assertNotIn("orders/models", components)
        self.assertEqual(components["tools"]["framework_scope"], "Framework identified only")
        self.assertIn(("Django", ">=5.2,<6"), {
            (version["framework"], version["declared"]) for version in inventory["declared_versions"]
        })
        self.assertIn(("Python", ">=3.12"), {
            (version["framework"], version["declared"]) for version in inventory["declared_versions"]
        })

        stock = inventory["models"][0]
        self.assertEqual((stock["name"], stock["component"]), ("Stock", "orders"))
        self.assertEqual(stock["fields"][1]["related_model"], "catalog.Product")
        self.assertIn(("Inclusive minimum", 0, "model_validation"), {
            (constraint["label"], constraint["value"], constraint["layer"])
            for constraint in stock["fields"][0]["constraints"]
        })
        self.assertEqual(stock["constraints"][0]["layer"], "database")
        self.assertEqual(stock["constraints"][0]["value"], {"field": "quantity", "minimum": 0, "inclusive": True})
        self.assertEqual(inventory["models"][1]["status"], "unresolved")
        fields = {field["name"]: field for field in inventory["fields"]}
        self.assertEqual(fields["StockInput.note"]["data_type"], "string")
        self.assertEqual(fields["StockInput.quantity"]["minimum"]["value"], 0)

        routes = {route["pattern"]: route for route in inventory["routes"]}
        self.assertEqual(routes["ping/"]["operations"][0]["method"], "GET")
        self.assertEqual(routes["stock/"]["operations"][0]["handler"], "StockViewSet.create")
        self.assertEqual(routes["stock/"]["operations"][0]["method"], "POST")
        self.assertEqual(routes["stock-generated"]["status"], "unresolved")
        self.assertIn(("StockViewSet.create", "method"), {
            (declaration["name"], declaration["kind"]) for declaration in inventory["declarations"]
        })
        self.assertTrue(inventory["partial"])

    def test_report_renders_the_new_detection_sections(self):
        document = analyze_files(DETECTION_SOURCE)
        version = ProjectVersion(project=Project(name="Detection example"), extraction_status=ProjectVersion.Status.READY)
        job = AnalysisJob(version=version, status=AnalysisJob.Status.PARTIAL)
        job.inventory = InventoryRevision(job=job, document=document)
        request = RequestFactory().get("/understanding/")
        request.user = get_user_model()()
        with (
            patch("understanding.views.get_object_or_404", return_value=version),
            patch("understanding.views.version_jobs") as version_jobs,
        ):
            version_jobs.return_value.first.return_value = job
            response = version_understanding(request, version.project.uuid, version.uuid)
        self.assertContains(response, "Declared versions")
        self.assertContains(response, "Django models")
        self.assertContains(response, "API views")
        self.assertContains(response, "Python declarations")
        self.assertContains(response, "catalog.Product")
        self.assertContains(response, "StockViewSet.create")
        self.assertContains(response, "Model validation")
        self.assertContains(response, "Database")

    def test_rejects_a_source_reference_with_the_wrong_digest(self):
        inventory = analyze_files(DETECTION_SOURCE)
        inventory["models"][0]["source"]["file_sha256"] = "a" * 64
        with self.assertRaisesMessage(ValueError, "Discovery evidence does not match"):
            validate_source_evidence(inventory)


@override_settings(
    INGESTION_AUTO_RECOVERY=False,
    PROJECT_MIN_FREE_DISK_SPACE=0,
    REST_FRAMEWORK={"DEFAULT_THROTTLE_RATES": {"project_upload": "1000/hour", "project_job_control": "1000/hour"}},
)
class UnderstandingTests(TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.enterContext(override_settings(PROJECT_STORAGE_ROOT=Path(storage.name)))
        self.owner = get_user_model().objects.create_user(username="understanding-owner")
        self.client.force_login(self.owner)
        self.project = Project.objects.create(owner=self.owner, name="Sample project")

    def upload(self, files, *, publish=True):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            for path, source in files.items():
                zipped.writestr(path, source)
        upload = self.client.post(
            reverse("project:version-upload", args=[self.project.uuid]),
            {"archive": SimpleUploadedFile("source.zip", archive.getvalue(), content_type="application/zip")},
        )
        self.assertEqual(upload.status_code, 202)
        data = upload.json()["data"]
        if publish:
            self.assertTrue(process_ingestion_job(data["job_id"]))
        version = ProjectVersion.objects.get(uuid=data["version_id"])
        page = reverse("project-understanding", args=[self.project.uuid, version.uuid])
        return version, page

    def request_job(self, page):
        with patch("understanding.jobs.schedule") as schedule:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(page)
        self.assertRedirects(response, page, fetch_redirect_response=False)
        job = AnalysisJob.objects.get()
        schedule.assert_called_once_with(job.pk)
        return job

    def test_published_zip_yields_partial_summary_with_source_provenance(self):
        version, page = self.upload({
            "orders/serializers.py": SERIALIZER_SOURCE,
            "orders/broken.py": "def broken(:\n",
            "orders/tests.py": "# excluded test source\n",
            "requirements.txt": "djangorestframework==3.16.1\n",
        })
        versions_url = reverse("project:version-list", args=[self.project.uuid])
        self.assertEqual(self.client.get(versions_url).json()["results"][0]["understanding_url"], page)
        self.assertContains(self.client.get(page), "Analyze snapshot")
        self.assertFalse(AnalysisJob.objects.exists())
        job = self.request_job(page)
        self.assertEqual(self.request_job(page).pk, job.pk)

        process_analysis(job.pk)
        process_analysis(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, AnalysisJob.Status.PARTIAL)
        self.assertEqual(job.attempt_count, 1)
        self.assertEqual(InventoryRevision.objects.count(), 1)
        inventory = job.inventory
        manifest = (settings.PROJECT_STORAGE_ROOT / version.manifest_storage_key).read_bytes()
        self.assertEqual(inventory.manifest_sha256, hashlib.sha256(manifest).hexdigest())
        self.assertEqual(inventory.document["snapshot_sha256"], version.original_sha256)
        self.assertEqual(inventory.document["components"][0]["root"], "orders")
        field = inventory.document["fields"][0]
        self.assertEqual(field["minimum"], {"value": 0, "inclusive": True, "authority": "declared_contract"})
        self.assertEqual(field["source"], {
            "path": "orders/serializers.py", "line_start": 4, "line_end": 6,
            "file_sha256": hashlib.sha256(SERIALIZER_SOURCE.encode()).hexdigest(),
        })
        self.assertEqual([row["status"] for row in inventory.document["files"]], [
            "invalid", "parsed", "excluded", "excluded",
        ])
        self.assertEqual(self.client.get(page + "?status=1").json(), {"pending": False, "label": "Partial"})
        report = self.client.get(page)
        self.assertContains(report, "Order.quantity")
        self.assertContains(report, "Python syntax error on line 1.")
        self.assertContains(report, field["source"]["file_sha256"])

    def test_owner_scope_and_pending_snapshot(self):
        _, page = self.upload({"app.py": SERIALIZER_SOURCE}, publish=False)
        self.assertEqual(self.client.post(page).status_code, 409)
        self.assertFalse(AnalysisJob.objects.exists())
        visitor = get_user_model().objects.create_user(username="understanding-visitor")
        self.client.force_login(visitor)
        self.assertEqual(self.client.get(page).status_code, 404)
        self.assertEqual(self.client.get(page + "?status=1").status_code, 404)
        self.assertEqual(self.client.post(page).status_code, 404)

    def test_modified_extracted_source_fails_integrity_check(self):
        version, page = self.upload({"app.py": SERIALIZER_SOURCE})
        source_path = settings.PROJECT_STORAGE_ROOT / version.workspace_storage_key / "app.py"
        source_path.write_bytes(SERIALIZER_SOURCE.replace("min_value=0", "min_value=1").encode())
        job = self.request_job(page)
        process_analysis(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, AnalysisJob.Status.FAILED)
        self.assertFalse(InventoryRevision.objects.exists())
        self.assertContains(self.client.get(page), "The published snapshot could not be verified.")

    def test_expired_worker_result_is_fenced_and_job_can_resume(self):
        _, page = self.upload({"app.py": SERIALIZER_SOURCE})
        job = self.request_job(page)

        def expire_lease(snapshot):
            AnalysisJob.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
            return analyze(snapshot)

        with patch("understanding.jobs.analyze", side_effect=expire_lease):
            process_analysis(job.pk)
        self.assertFalse(InventoryRevision.objects.exists())
        with patch("understanding.views.schedule") as schedule:
            self.assertEqual(self.client.get(page + "?status=1").json()["pending"], True)
        schedule.assert_called_once_with(job.pk)
        process_analysis(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, AnalysisJob.Status.COMPLETE)
        self.assertEqual(job.attempt_count, 2)
