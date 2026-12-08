from django.contrib import admin
from .models import Project, ProjectIngestionJob, ProjectVersion

admin.site.register(Project)
admin.site.register(ProjectVersion)
admin.site.register(ProjectIngestionJob)
