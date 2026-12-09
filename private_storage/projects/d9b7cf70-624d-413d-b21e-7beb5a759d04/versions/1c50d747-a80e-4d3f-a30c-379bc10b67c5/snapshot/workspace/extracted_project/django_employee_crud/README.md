# Django Employee CRUD (DRF + Django Templates)

A clean, API-driven CRUD starter project. The frontend is rendered with Django Templates and styled with Tailwind CSS (CDN); all employee data operations are performed through Django REST Framework endpoints using browser `fetch()` calls.

## Stack

- Python 3.12+ recommended
- Django 6.1.4
- Django REST Framework 3.18.3
- SQLite for local development
- Django Templates + vanilla JavaScript
- Tailwind CSS CDN (convenient for local development; see production note below)

## Features

- Employee create, list, detail, update, and delete endpoints
- Login-protected dashboard and API
- Django session authentication with CSRF protection for unsafe API methods
- Server-side validation and normalized email storage
- Search across employee name, email, title, and department
- Status and department filters
- Allow-listed ordering and page-number pagination
- Audit metadata (`created_by`, `updated_by`, timestamps)
- Django admin integration
- Automated API tests
- Environment-based settings and production security toggles

## 1. Create and activate a virtual environment

Windows PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Windows Command Prompt:

```bat
py -3.13 -m venv .venv
.venv\Scripts\activate.bat
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Python 3.12 or newer is recommended for Django 6.1.

## 2. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 3. Configure environment variables

Copy `.env.example` to `.env` and set a unique secret key. The included values are for local development only.

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Windows Command Prompt:

```bat
copy .env.example .env
```

macOS / Linux:

```bash
cp .env.example .env
```

Generate a fresh development secret key with:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Paste it into `.env` as `SECRET_KEY=...`. For local development, `DEBUG=True` and `ALLOWED_HOSTS=127.0.0.1,localhost` are suitable. The settings fail fast when `SECRET_KEY` is missing while `DEBUG=False`. Never use `DEBUG=True` or a development secret key in production.

## 4. Apply migrations and create an admin user

```bash
python manage.py migrate
python manage.py createsuperuser
```

Use the credentials you create to sign in. The project intentionally does not expose public account registration.

## 5. Run the server

```bash
python manage.py runserver
```

Open:

- Dashboard: http://127.0.0.1:8000/
- Login: http://127.0.0.1:8000/accounts/login/
- Django admin: http://127.0.0.1:8000/admin/
- API root: http://127.0.0.1:8000/api/v1/

Sign in with the superuser or another staff account created by an administrator.

## API endpoints

All API endpoints require an authenticated session.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/employees/` | List employees |
| POST | `/api/v1/employees/` | Create an employee |
| GET | `/api/v1/employees/{id}/` | Retrieve one employee |
| PUT | `/api/v1/employees/{id}/` | Replace an employee |
| PATCH | `/api/v1/employees/{id}/` | Partially update an employee |
| DELETE | `/api/v1/employees/{id}/` | Delete an employee |

### Query parameters

- `search=amina` searches first name, last name, email, job title, and department.
- `status=active` or `status=inactive` filters by status.
- `department=Engineering` filters by department (case-insensitive exact match).
- `ordering=last_name` or `ordering=-created_at` sorts by an allowed field.
- `page=2` selects a page.
- `page_size=25` changes page size (maximum 100).

Example:

```http
GET /api/v1/employees/?search=amina&status=active&page=1&page_size=10
```

### Create payload

```json
{
  "first_name": "Amina",
  "last_name": "Rahman",
  "email": "amina@example.com",
  "phone": "+8801700000000",
  "job_title": "QA Engineer",
  "department": "Engineering",
  "status": "active",
  "date_joined": "2025-01-15"
}
```

The API responds with a standard DRF paginated response for list requests (`count`, `next`, `previous`, `results`). Create and update responses include the serialized employee record. A successful delete returns HTTP 204.

## Authentication and CSRF

The browser dashboard and API share the same Django session. `SessionAuthentication` is enabled; unsafe API methods (`POST`, `PUT`, `PATCH`, `DELETE`) must include the CSRF token in the `X-CSRFToken` header. The dashboard includes the token and the JavaScript client sends it automatically.

For external/mobile clients, do not disable CSRF or expose session cookies as a shortcut. Add an intentional API authentication scheme (for example, token or OAuth-based authentication) with a documented lifecycle and appropriate permissions.

## Run tests

```bash
python manage.py test
```

The API tests cover authentication, list, create, duplicate email validation, update, delete, and invalid status filters.

## Project structure

```text
django_employee_crud/
├── config/                 # settings, root URLs, ASGI and WSGI
├── employees/              # employee domain app and DRF API
│   ├── migrations/
│   ├── admin.py
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   ├── api_urls.py
│   ├── web_urls.py
│   └── tests.py
├── static/
│   ├── css/app.css
│   └── js/employees.js
├── templates/
│   ├── accounts/login.html
│   ├── employees/dashboard.html
│   └── base.html
├── .env.example
├── manage.py
└── requirements.txt
```

## Best-practice notes and production checklist

This is a starter application, not a complete production deployment. Before deploying:

1. Use a production database such as PostgreSQL and configure backups, connection pooling, and migrations.
2. Set a strong `SECRET_KEY`, `DEBUG=False`, exact `ALLOWED_HOSTS`, and `CSRF_TRUSTED_ORIGINS` values.
3. Serve the application only over HTTPS. Set `SECURE_SSL_REDIRECT=True` when HTTPS is correctly configured at the application/proxy layer.
4. Configure the reverse proxy, trusted proxy headers, secure cookie settings, logging, monitoring, and error reporting for your host.
5. Collect static assets (`python manage.py collectstatic`) and replace Tailwind CDN with a compiled, versioned CSS build. Tailwind's browser CDN is intended for development, not production.
6. Add role-based permissions and object/tenant scoping if multiple organizations or privilege levels will use the system. The sample currently allows every authenticated user to manage the same employee directory.
7. Add rate limiting, audit log retention, backup/restore procedures, and a data retention policy based on your operational requirements.
8. Review dependencies and apply security updates regularly.

The project uses session authentication because the Django-template frontend and API are same-origin. It deliberately does not enable permissive CORS or public API access.
