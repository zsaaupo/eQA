from datetime import date
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework import status

from .models import Employee


class EmployeeAPITests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="tester", password="Strong-test-password-123")
        self.client.force_login(self.user)
        self.list_url = reverse("employee-list")
        self.employee = Employee.objects.create(
            first_name="Amina",
            last_name="Rahman",
            email="amina@example.com",
            phone="+8801700000000",
            job_title="QA Engineer",
            department="Engineering",
            date_joined=date(2024, 1, 15),
            created_by=self.user,
            updated_by=self.user,
        )

    def payload(self, **overrides):
        data = {
            "first_name": "Karim",
            "last_name": "Hasan",
            "email": "karim@example.com",
            "phone": "+8801800000000",
            "job_title": "Backend Developer",
            "department": "Engineering",
            "status": "active",
            "date_joined": "2025-05-01",
        }
        data.update(overrides)
        return data

    def test_list_requires_authentication(self):
        self.client.logout()
        response = self.client.get(self.list_url)
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_authenticated_user_can_list_employees(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["email"], "amina@example.com")

    def test_user_can_create_employee(self):
        response = self.client.post(self.list_url, self.payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created = Employee.objects.get(email="karim@example.com")
        self.assertEqual(created.created_by, self.user)

    def test_email_is_normalized_and_duplicate_rejected_case_insensitively(self):
        response = self.client.post(
            self.list_url,
            self.payload(email=" AMINA@EXAMPLE.COM "),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_user_can_update_employee(self):
        response = self.client.patch(
            reverse("employee-detail", args=[self.employee.pk]),
            {"job_title": "Senior QA Engineer"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.job_title, "Senior QA Engineer")
        self.assertEqual(self.employee.updated_by, self.user)

    def test_user_can_delete_employee(self):
        response = self.client.delete(reverse("employee-detail", args=[self.employee.pk]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Employee.objects.filter(pk=self.employee.pk).exists())

    def test_status_filter_rejects_invalid_value(self):
        response = self.client.get(self.list_url, {"status": "archived"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
