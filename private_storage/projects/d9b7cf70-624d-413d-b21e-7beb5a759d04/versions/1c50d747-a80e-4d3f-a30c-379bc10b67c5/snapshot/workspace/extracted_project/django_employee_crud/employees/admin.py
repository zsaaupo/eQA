from django.contrib import admin
from .models import Employee


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("id", "first_name", "last_name", "email", "department", "job_title", "status", "date_joined")
    list_filter = ("status", "department", "date_joined")
    search_fields = ("first_name", "last_name", "email", "department")
    ordering = ("last_name", "first_name")
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by")
