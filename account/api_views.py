import json

from django.contrib.auth import authenticate, get_user_model, login as auth_login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views import View


User = get_user_model()


def _json_body(request):
    if request.content_type != "application/json":
        return None, JsonResponse(
            {"error": "Content-Type must be application/json."}, status=415
        )
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse({"error": "Request body must be a JSON object."}, status=400)
    return data, None


def _user_data(user):
    return {
        "id": user.pk,
        "username": user.get_username(),
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
    }


class CsrfTokenView(View):
    def get(self, request):
        return JsonResponse({"csrfToken": get_token(request)})


class RegisterView(View):
    def post(self, request):
        data, error = _json_body(request)
        if error:
            return error

        username = data.get("username")
        first_name = data.get("first_name")
        last_name = data.get("last_name")
        email = data.get("email", "")
        password = data.get("password")
        password_confirm = data.get("password_confirm")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (username, first_name, last_name, password, password_confirm)
        ):
            return JsonResponse(
                {
                    "error": (
                        "username, first_name, last_name, password, and "
                        "password_confirm are required."
                    )
                },
                status=400,
            )
        if password != password_confirm:
            return JsonResponse({"error": "Passwords do not match."}, status=400)
        if not isinstance(email, str):
            return JsonResponse({"error": "email must be a string."}, status=400)
        if User.objects.filter(username__iexact=username.strip()).exists():
            return JsonResponse({"error": "That username is already in use."}, status=400)

        user = User(
            username=username.strip(),
            first_name=first_name.strip(),
            last_name=last_name.strip(),
            email=email.strip(),
        )
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            return JsonResponse({"error": " ".join(exc.messages)}, status=400)

        user.set_password(password)
        user.save()
        auth_login(request, user)
        return JsonResponse({"user": _user_data(user)}, status=201)


class LoginView(View):
    def post(self, request):
        data, error = _json_body(request)
        if error:
            return error
        username = data.get("username")
        password = data.get("password")
        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or not username
            or not password
        ):
            return JsonResponse({"error": "username and password are required."}, status=400)

        user = authenticate(request, username=username, password=password)
        if user is None:
            return JsonResponse({"error": "Invalid username or password."}, status=401)
        auth_login(request, user)
        return JsonResponse({"user": _user_data(user)})


class LogoutView(View):
    def post(self, request):
        logout(request)
        return JsonResponse({"message": "Logged out."})


class MeView(View):
    def get(self, request):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required."}, status=401)
        return JsonResponse({"user": _user_data(request.user)})
