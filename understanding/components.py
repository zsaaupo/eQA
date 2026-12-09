"""Collect component and dependency evidence without running the submitted project."""

import ast
import re
import tomllib
from pathlib import PurePosixPath

from .source import literal_strings, named_assignment, qualified_name, source_ref

DJANGO = "Django"
DRF = "Django REST Framework"
_PACKAGES = {"django": DJANGO, "djangorestframework": DRF, "flask": "Flask", "fastapi": "FastAPI"}
_IMPORTS = {"django": DJANGO, "rest_framework": DRF, "flask": "Flask", "fastapi": "FastAPI"}
_REQUIREMENT = re.compile(r"^\s*(django|djangorestframework|flask|fastapi)(?:\s*([<>=!~]+[\w.*+!<>=~\s,-]+))?\s*$", re.I)
_PYTHON_RANGE = re.compile(r"^[0-9A-Za-z.*+!<>=~ ,_-]{1,100}$")


def directory(path):
    return path.rpartition("/")[0] or "."


def declaration_ref(file, first, last=None):
    return {
        "path": file["path"], "line_start": first, "line_end": first if last is None else last,
        "file_sha256": file["sha256"],
    }


def source_signals(tree, names, file):
    root = directory(file["path"])
    frameworks = set()
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.level == 0:
            imports = [statement.module or ""]
        elif isinstance(statement, ast.Import):
            imports = [alias.name for alias in statement.names]
        else:
            imports = []
        for name, framework in _IMPORTS.items():
            if not any(module == name or module.startswith(name + ".") for module in imports):
                continue
            if framework not in frameworks:
                yield {"root": root, "framework": framework, "kind": "Framework import", "source": source_ref(file, statement)}
                frameworks.add(framework)
        if isinstance(statement, ast.ClassDef) and any(
            qualified_name(base, names) in {"django.apps.AppConfig", "django.apps.config.AppConfig"}
            for base in statement.bases
        ):
            name = next((value for member in statement.body for key, value in [named_assignment(member)] if key == "name"), None)
            label = name.value if isinstance(name, ast.Constant) and isinstance(name.value, str) else ""
            yield {
                "root": root, "framework": DJANGO, "kind": "Django AppConfig",
                "name": label, "source": source_ref(file, statement),
            }
    if frameworks and PurePosixPath(file["path"]).name in {"manage.py", "wsgi.py", "asgi.py"}:
        expected = {"manage.py": "execute_from_command_line", "wsgi.py": "get_wsgi_application", "asgi.py": "get_asgi_application"}
        entry = expected[PurePosixPath(file["path"]).name]
        if any(name.startswith("django.core.") and name.endswith("." + entry) for name in names.values()):
            yield {
                "root": root, "framework": DJANGO, "kind": "Django entry point",
                "source": declaration_ref(file, 1, file["line_count"]),
            }


def _settings_signals(tree, file):
    for node in tree.body:
        name, value = named_assignment(node)
        if name == "INSTALLED_APPS":
            directives = {"installed_apps": literal_strings(value)}
        elif name == "ROOT_URLCONF" and isinstance(value, ast.Constant) and isinstance(value.value, str):
            directives = {"urlconf": value.value}
        else:
            continue
        yield {
            "root": directory(file["path"]), "framework": DJANGO, "kind": "Django settings",
            "source": source_ref(file, node), **directives,
        }


def _dependency(requirement, source):
    match = _REQUIREMENT.fullmatch(requirement.partition("#")[0].partition(";")[0])
    if match:
        return {"framework": _PACKAGES[match[1].lower()], "declared": (match[2] or "").strip(), "source": source}
    return None


def configuration_evidence(file, text):
    name = PurePosixPath(file["path"]).name.lower()
    signals, versions = [], []
    if name.startswith("requirements") and name.endswith((".txt", ".in")):
        for line_number, line in enumerate(text.splitlines(), 1):
            version = _dependency(line, declaration_ref(file, line_number))
            if version:
                versions.append(version)
    elif name == "pyproject.toml":
        config = tomllib.loads(text)
        project = config.get("project")
        if isinstance(project, dict):
            provenance = declaration_ref(file, 1, file["line_count"])
            if isinstance(project.get("name"), str) and project["name"]:
                signals.append({
                    "root": directory(file["path"]), "framework": "Unknown", "kind": "Python package manifest",
                    "name": project["name"], "source": provenance,
                })
            requirements = project.get("dependencies")
            if isinstance(requirements, list):
                for item in requirements:
                    version = _dependency(item, provenance) if isinstance(item, str) else None
                    if version:
                        versions.append(version)
            python = project.get("requires-python")
            if isinstance(python, str) and _PYTHON_RANGE.fullmatch(python):
                versions.append({"framework": "Python", "declared": python, "source": provenance})
    elif name.endswith(".py") and (name == "settings.py" or "settings" in PurePosixPath(file["path"]).parts[:-1]):
        signals.extend(_settings_signals(ast.parse(text), file))
    return signals, versions


def within(path, root):
    return root == "." or path == root or path.startswith(root + "/")


def components(signals, versions, files):
    known_directories = {directory(file["path"]) for file in files if file["status"] == "parsed"}
    app_roots = {signal["root"] for signal in signals if signal["kind"] == "Django AppConfig"}
    for signal in tuple(signals):
        for app in signal.get("installed_apps") or ():
            package = app.split(".apps.", 1)[0].replace(".", "/")
            matches = [path for path in known_directories if path == package or path.endswith("/" + package)]
            if len(matches) == 1:
                root = matches[0]
                app_roots.add(root)
                signals.append({
                    "root": root, "framework": DJANGO, "kind": "Installed app declaration",
                    "name": app.split(".apps.", 1)[0], "source": signal["source"],
                })
    records = {}
    for signal in signals:
        root = signal["root"]
        if signal["kind"] == "Framework import":
            root = max((app for app in app_roots if within(root, app)), key=len, default=root)
        records.setdefault(root, []).append(signal)

    result = []
    for root, evidence in sorted(records.items()):
        frameworks = sorted({item["framework"] for item in evidence} - {"Unknown"})
        applicable = [
            version for version in versions if within(root, directory(version["source"]["path"]))
            and (version["framework"] in frameworks or version["framework"] == "Python")
        ]
        framework = next((kind for kind in (DRF, DJANGO, *frameworks) if kind in frameworks), "Unknown")
        scope = "Python declaration inventory"
        if {DJANGO, DRF}.intersection(frameworks):
            scope = "Django and DRF static detection"
        elif frameworks:
            scope = "Framework identified only"
        result.append({
            "root": root,
            "name": next((item["name"] for item in evidence if item.get("name")), root),
            "language": "Python", "framework": framework, "frameworks": frameworks,
            "framework_scope": scope,
            "framework_version": "Unknown", "declared_versions": applicable,
            "evidence": evidence,
            "source": next((item["source"] for item in evidence if item["framework"] == framework), evidence[0]["source"]),
        })
    return result
