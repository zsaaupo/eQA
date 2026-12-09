from collections import Counter

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import OperationalError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from project.models import ProjectVersion

from .jobs import MAX_ATTEMPTS, request_analysis, schedule, should_schedule, version_jobs
from .models import AnalysisJob, InventoryRevision


@login_required(login_url=reverse_lazy("home"))
@require_http_methods(["GET", "POST"])
@never_cache
def version_understanding(request, project_id, version_id):
    version = get_object_or_404(
        ProjectVersion.objects.select_related("project"),
        project__owner=request.user, project__uuid=project_id, uuid=version_id,
    )
    ready = version.extraction_status == ProjectVersion.Status.READY
    context = {"version": version, "ready": ready}

    if request.method == "POST":
        if not ready:
            return render(request, "understanding/version.html", context, status=409)
        try:
            request_analysis(version)
        except OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            context["request_error"] = "The snapshot is busy. Try starting analysis again."
            context["can_start"] = True
            return render(request, "understanding/version.html", context, status=503)
        return redirect("project-understanding", project_id=project_id, version_id=version_id)

    job = version_jobs(version).first()
    pending = bool(ready and job and job.status in (AnalysisJob.Status.QUEUED, AnalysisJob.Status.RUNNING))
    if pending and should_schedule(job):
        schedule(job.pk)
    if request.GET.get("status") == "1":
        return JsonResponse({"pending": pending, "label": job.get_status_display() if job else ""})

    context.update(
        job=job, pending=pending,
        can_start=ready and (
            job is None or (job.status == AnalysisJob.Status.FAILED and job.attempt_count < MAX_ATTEMPTS)
        ),
    )
    inventory = getattr(job, "inventory", None) if job and not pending else None
    if inventory is None and ready:
        inventory = InventoryRevision.objects.filter(
            job__version=version, job__snapshot_sha256=version.original_sha256,
        ).order_by("-pk").first()
    if inventory:
        document = inventory.document
        counts = Counter(file["status"] for file in document["files"])
        review_count = counts["invalid"] + counts["limited"]
        context.update(
            inventory=inventory,
            routes_available="routes" in document,
            detections_available="declarations" in document,
            files=Paginator(document["files"], 25).get_page(request.GET.get("files")),
            file_groups=(
                {"label": "Parsed", "tone": "parsed", "count": counts["parsed"]},
                {"label": "Needs review", "tone": "review", "count": review_count},
                {"label": "Outside scope", "tone": "excluded", "count": counts["excluded"]},
            ),
            review_count=review_count,
        )
    return render(request, "understanding/version.html", context)
