from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from .serializers import LoginSerializer, RegisterSerializer, UserSerializer


User = get_user_model()


def registration_payload(**overrides):
    payload = {
        "username": "new_member",
        "first_name": "Taylor",
        "last_name": "Morgan",
        "email": "taylor@example.com",
        "password": "Secure-QA-passphrase-729!",
        "password_confirm": "Secure-QA-passphrase-729!",
    }
    payload.update(overrides)
    return payload


class RegisterSerializerTests(TestCase):
    def test_creates_user_with_hashed_password(self):
        serializer = RegisterSerializer(data=registration_payload())

        self.assertTrue(serializer.is_valid(), serializer.errors)
        user = serializer.save()

        self.assertEqual(user.username, "new_member")
        self.assertEqual(user.first_name, "Taylor")
        self.assertEqual(user.last_name, "Morgan")
        self.assertEqual(user.email, "taylor@example.com")
        self.assertTrue(user.check_password("Secure-QA-passphrase-729!"))
        self.assertNotIn("password", serializer.data)
        self.assertNotIn("password_confirm", serializer.data)

    def test_rejects_missing_required_fields(self):
        serializer = RegisterSerializer(data={})

        self.assertFalse(serializer.is_valid())
        for field in (
            "username",
            "first_name",
            "last_name",
            "password",
            "password_confirm",
        ):
            self.assertIn(field, serializer.errors)

    def test_rejects_invalid_email(self):
        serializer = RegisterSerializer(
            data=registration_payload(email="not-an-email")
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("email", serializer.errors)

    def test_rejects_duplicate_username_case_insensitively(self):
        User.objects.create_user(username="New_Member", password="Existing-pass-123!")
        serializer = RegisterSerializer(data=registration_payload())

        self.assertFalse(serializer.is_valid())
        self.assertIn("username", serializer.errors)

    def test_rejects_password_mismatch(self):
        serializer = RegisterSerializer(
            data=registration_payload(password_confirm="Different-pass-123!")
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("password_confirm", serializer.errors)

    def test_rejects_password_that_fails_django_validators(self):
        serializer = RegisterSerializer(
            data=registration_payload(
                password="password",
                password_confirm="password",
            )
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("password", serializer.errors)


class LoginAndUserSerializerTests(TestCase):
    def test_login_serializer_requires_username_and_password(self):
        serializer = LoginSerializer(data={})

        self.assertFalse(serializer.is_valid())
        self.assertIn("username", serializer.errors)
        self.assertIn("password", serializer.errors)

    def test_login_serializer_does_not_include_password_in_output(self):
        serializer = LoginSerializer(
            data={"username": "someone", "password": "Secret-pass-123!"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("password", serializer.data)

    def test_user_serializer_exposes_profile_fields_but_not_password(self):
        user = User.objects.create_user(
            username="profile_user",
            password="Profile-pass-123!",
            first_name="Alex",
            last_name="Rivera",
            email="alex@example.com",
        )

        data = UserSerializer(user).data

        self.assertEqual(data["username"], "profile_user")
        self.assertEqual(data["first_name"], "Alex")
        self.assertEqual(data["last_name"], "Rivera")
        self.assertEqual(data["email"], "alex@example.com")
        self.assertNotIn("password", data)


class AccountApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="existing_user",
            password="Existing-pass-123!",
            first_name="Casey",
            last_name="Lee",
            email="casey@example.com",
        )

    def test_csrf_endpoint_returns_token(self):
        response = self.client.get(reverse("account:csrf"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["csrfToken"])

    def test_register_creates_user_logs_in_and_returns_profile(self):
        response = self.client.post(
            reverse("account:register"), registration_payload(), format="json"
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["user"]["username"], "new_member")
        self.assertEqual(response.data["user"]["first_name"], "Taylor")
        self.assertNotIn("password", response.data["user"])
        self.assertEqual(self.client.get(reverse("account:me")).status_code, 200)

    def test_register_returns_field_validation_errors(self):
        response = self.client.post(
            reverse("account:register"),
            registration_payload(password_confirm="does-not-match"),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("password_confirm", response.data)
        self.assertFalse(User.objects.filter(username="new_member").exists())

    def test_register_rejects_unsupported_content_type(self):
        response = self.client.post(
            reverse("account:register"),
            data="username=new_member",
            content_type="text/plain",
        )

        self.assertEqual(response.status_code, 415)

    def test_login_returns_user_and_creates_session(self):
        response = self.client.post(
            reverse("account:login"),
            {"username": "existing_user", "password": "Existing-pass-123!"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["user"]["id"], self.user.pk)
        self.assertEqual(response.data["user"]["first_name"], "Casey")
        self.assertEqual(self.client.get(reverse("account:me")).status_code, 200)

    def test_login_rejects_invalid_credentials(self):
        response = self.client.post(
            reverse("account:login"),
            {"username": "existing_user", "password": "wrong-password"},
            format="json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"], "Invalid username or password.")

    def test_login_rejects_missing_credentials(self):
        response = self.client.post(
            reverse("account:login"), {"username": "existing_user"}, format="json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.data)

    def test_me_requires_authentication(self):
        response = self.client.get(reverse("account:me"))

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"], "Authentication required.")

    def test_me_returns_authenticated_user_profile(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("account:me"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["user"],
            {
                "id": self.user.pk,
                "username": "existing_user",
                "first_name": "Casey",
                "last_name": "Lee",
                "email": "casey@example.com",
            },
        )

    def test_logout_clears_current_session(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("account:logout"), {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["message"], "Logged out.")
        self.assertEqual(self.client.get(reverse("account:me")).status_code, 401)

    def test_state_changing_endpoints_reject_wrong_http_method(self):
        self.assertEqual(self.client.get(reverse("account:register")).status_code, 405)
        self.assertEqual(self.client.get(reverse("account:login")).status_code, 405)
        self.assertEqual(self.client.get(reverse("account:logout")).status_code, 405)


class AccountCsrfTests(TestCase):
    def test_register_requires_csrf_token(self):
        client = APIClient(enforce_csrf_checks=True)

        response = client.post(
            reverse("account:register"), registration_payload(), format="json"
        )

        self.assertEqual(response.status_code, 403)

    def test_login_requires_csrf_token(self):
        client = APIClient(enforce_csrf_checks=True)

        response = client.post(
            reverse("account:login"),
            {"username": "anyone", "password": "password"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)

    def test_logout_requires_csrf_token(self):
        client = APIClient(enforce_csrf_checks=True)

        response = client.post(reverse("account:logout"), {}, format="json")

        self.assertEqual(response.status_code, 403)

    def test_csrf_token_allows_registration(self):
        client = APIClient(enforce_csrf_checks=True)
        csrf_response = client.get(reverse("account:csrf"))

        response = client.post(
            reverse("account:register"),
            registration_payload(),
            format="json",
            HTTP_X_CSRFTOKEN=csrf_response.data["csrfToken"],
        )

        self.assertEqual(response.status_code, 201)

    def test_csrf_token_allows_login_and_logout(self):
        client = APIClient(enforce_csrf_checks=True)
        User.objects.create_user(
            username="csrf_user",
            password="CSRF-safe-passphrase-728!",
        )
        csrf_response = client.get(reverse("account:csrf"))
        login_response = client.post(
            reverse("account:login"),
            {"username": "csrf_user", "password": "CSRF-safe-passphrase-728!"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf_response.data["csrfToken"],
        )
        self.assertEqual(login_response.status_code, 200)

        # Login rotates Django's CSRF token, so fetch the current token before logout.
        refreshed_csrf = client.get(reverse("account:csrf"))
        logout_response = client.post(
            reverse("account:logout"),
            {},
            format="json",
            HTTP_X_CSRFTOKEN=refreshed_csrf.data["csrfToken"],
        )

        self.assertEqual(logout_response.status_code, 200)


class AuthPageTests(TestCase):
    def test_home_renders_auth_template_shell(self):
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "auth.html")
        self.assertContains(response, 'id="login-form"')
        self.assertContains(response, 'id="register-form"')
        self.assertContains(response, "js/account.js")

    def test_page_does_not_render_account_profile_from_view_context(self):
        self.client.force_login(
            User.objects.create_user(username="page_user", password="Page-pass-123!")
        )

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "page_user")
