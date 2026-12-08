from django.urls import path

from .api_views import (
    IngestionJobDetailView,
    ProjectDetailView,
    ProjectListCreateView,
    IngestionJobProcessView,
    ProjectVersionDetailView,
    ProjectVersionListView,
    ProjectVersionRetryView,
    ProjectVersionUploadView,
)

app_name = "project"

urlpatterns = [
    path("new/", ProjectListCreateView.as_view(), name="project-list"),
    path("projects/<uuid:project_id>/", ProjectDetailView.as_view(), name="project-detail"),
    path("projects/<uuid:project_id>/versions/upload/", ProjectVersionUploadView.as_view(), name="version-upload"),
    path("projects/<uuid:project_id>/versions/", ProjectVersionListView.as_view(), name="version-list"),
    path("projects/<uuid:project_id>/versions/<uuid:version_id>/", ProjectVersionDetailView.as_view(), name="version-detail"),
    path("projects/<uuid:project_id>/versions/<uuid:version_id>/retry/", ProjectVersionRetryView.as_view(), name="version-retry"),
    path("ingestion-jobs/<uuid:job_id>/", IngestionJobDetailView.as_view(), name="ingestion-job-detail"),
    path("ingestion-jobs/<uuid:job_id>/process/", IngestionJobProcessView.as_view(), name="ingestion-job-process"),
]
