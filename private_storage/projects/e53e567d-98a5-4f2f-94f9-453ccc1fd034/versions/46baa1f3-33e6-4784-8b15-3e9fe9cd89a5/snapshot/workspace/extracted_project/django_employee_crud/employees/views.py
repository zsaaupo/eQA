from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from rest_framework import filters, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.authentication import SessionAuthentication

from .models import Employee
from .serializers import EmployeeSerializer


@login_required
def dashboard(request):
    return render(request, "employees/dashboard.html")


class EmployeeViewSet(viewsets.ModelViewSet):
    """Authenticated CRUD API for employee records."""
    serializer_class = EmployeeSerializer
    permission_classes = [IsAuthenticated]
    authentication_classes = [SessionAuthentication]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["first_name", "last_name", "email", "job_title", "department"]
    ordering_fields = ["first_name", "last_name", "department", "date_joined", "created_at"]
    ordering = ["last_name", "first_name"]
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    def get_queryset(self):
        queryset = Employee.objects.select_related("created_by", "updated_by").all()
        status = self.request.query_params.get("status")
        if status:
            valid_statuses = {value for value, _label in Employee.Status.choices}
            if status not in valid_statuses:
                raise ValidationError({"status": f"Choose one of: {', '.join(sorted(valid_statuses))}."})
            queryset = queryset.filter(status=status)
        department = self.request.query_params.get("department")
        if department:
            queryset = queryset.filter(department__iexact=department.strip())
        return queryset

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)
