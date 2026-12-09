"""Bounded source-only inventory of submitted Django and Python projects."""

import ast
from itertools import chain
from pathlib import PurePosixPath

from .components import components, configuration_evidence, directory, source_signals
from .django_detection import DEFINITIONS, api_views, declarations, models, viewset_actions
from .evidence import validate_source_evidence
from .route_resolution import resolve_routes
from .source import binding_counts, literal_integer, named_assignment, qualified_name, source_ref, symbol_bindings

ANALYZER_VERSION = "4"
MAX_SOURCE_BYTES = 256 * 1024
MAX_ANALYSIS_BYTES = 4 * 1024 * 1024
MAX_SOURCE_FILES = 160
MAX_FIELDS = 200
MAX_ROUTES = 200
MAX_DECLARATIONS = 300
MAX_MODELS = 100
MAX_API_VIEWS = 100
MAX_CONFIG_FILES = 24
MAX_CONFIG_BYTES = 1024 * 1024
MAX_VERSION_DECLARATIONS = 200

_DEPENDENCIES = {".venv", "venv", "vendor", "site-packages", "node_modules"}
_GENERATED = {"__pycache__", "build", "dist", "migrations"}
_CONFIGURATION = {"settings.py", "pyproject.toml", "setup.cfg", "pipfile", "pipfile.lock", "poetry.lock", "uv.lock"}
_SERIALIZER_BASES = {"rest_framework.serializers.Serializer", "rest_framework.serializers.ModelSerializer"}
_SERIALIZER_NAMESPACES = {"rest_framework.serializers", "rest_framework.fields", "rest_framework.relations"}
_SERIALIZER_FIELDS = {
    "IntegerField": "integer", "CharField": "string", "BooleanField": "boolean",
    "FloatField": "decimal", "DecimalField": "decimal", "EmailField": "string",
    "SlugField": "string", "URLField": "string", "UUIDField": "string",
    "DateField": "string", "DateTimeField": "string", "TimeField": "string",
    "DurationField": "string", "ListField": "array", "ListSerializer": "array",
    "DictField": "object", "JSONField": "unknown", "ChoiceField": "unknown",
    "MultipleChoiceField": "array", "FileField": "unknown", "ImageField": "unknown",
    "PrimaryKeyRelatedField": "unknown", "SlugRelatedField": "unknown",
}
_URL_CONSTRUCTORS = {"django.urls.path", "django.urls.re_path"}
_ROUTERS = {"rest_framework.routers.DefaultRouter", "rest_framework.routers.SimpleRouter"}


def classify(path):
    parts = PurePosixPath(path).parts
    parents = {part.lower() for part in parts[:-1]}
    name = parts[-1].lower()
    if ".git" in parents or ".idea" in parents:
        return "metadata", "Project tooling metadata."
    if parents & _DEPENDENCIES:
        return "dependency", "Dependency directory."
    if parents & _GENERATED or name.endswith((".pyc", ".pyo")):
        return "generated", "Generated or migration content."
    if parents & {"test", "tests"} or name == "tests.py" or name.startswith("test_") or name.endswith("_test.py"):
        return "test", "Test source is outside this discovery scope."
    if (
        name in _CONFIGURATION
        or "settings" in parents
        or name.startswith(".env")
        or (name.startswith("requirements") and name.endswith((".txt", ".in")))
    ):
        return "configuration", "Configuration retained as file metadata."
    if name.endswith(".py"):
        return "source", ""
    return "other", "Outside the supported Python source scope."


def serializer_fields(tree, aliases, file):
    for declaration in tree.body:
        if not isinstance(declaration, ast.ClassDef):
            continue
        if not any(qualified_name(base, aliases) in _SERIALIZER_BASES for base in declaration.bases):
            continue
        bindings = binding_counts(declaration)
        for statement in declaration.body:
            name, call = named_assignment(statement)
            if bindings[name] != 1 or not isinstance(call, ast.Call):
                continue
            symbol = qualified_name(call.func, aliases)
            namespace, _, kind = symbol.rpartition(".")
            supported = namespace in _SERIALIZER_NAMESPACES and kind in _SERIALIZER_FIELDS
            if not supported and not kind.endswith("Field"):
                continue
            minimum_args = [arg.value for arg in call.keywords if arg.arg == "min_value"]
            minimum = literal_integer(minimum_args[0]) if len(minimum_args) == 1 else None
            source = source_ref(file, statement)
            field = {
                "name": f"{declaration.name}.{name}",
                "kind": "input_field",
                "field_type": kind,
                "data_type": _SERIALIZER_FIELDS[kind] if supported else "unknown",
                "layer": "request_validation",
                "source": source,
                "minimum_status": "absent",
                "minimum": None,
            }
            if not supported:
                field["minimum_status"] = "unresolved"
                field["reason"] = "Custom or unsupported serializer field."
            elif kind != "IntegerField":
                field["minimum_status"] = "outside_profile"
            elif call.args or any(arg.arg is None for arg in call.keywords):
                field["minimum_status"] = "unresolved"
            elif minimum is not None and -(2**63) <= minimum < 2**63:
                field["minimum_status"] = "declared"
                field["minimum"] = {"value": minimum, "inclusive": True, "authority": "declared_contract"}
            elif minimum_args:
                field["minimum_status"] = "unresolved"
            yield field


def _urlpatterns_entries(tree):
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            targets, value = statement.targets, statement.value
        elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)):
            targets, value = [statement.target], statement.value
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            call = statement.value
            if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
                continue
            if call.func.value.id != "urlpatterns" or call.func.attr not in {"append", "extend"}:
                continue
            if len(call.args) != 1 or call.keywords or isinstance(call.args[0], ast.Starred):
                yield call, True
            elif call.func.attr == "append":
                yield call.args[0], False
            else:
                yield from _route_collection_entries(call.args[0])
            continue
        else:
            continue
        if value is None or not any(isinstance(target, ast.Name) and target.id == "urlpatterns" for target in targets):
            continue
        if isinstance(statement, ast.AugAssign) and not isinstance(statement.op, ast.Add):
            yield value, True
        else:
            yield from _route_collection_entries(value)


def _route_collection_entries(expression):
    remaining = [expression]
    while remaining:
        value = remaining.pop()
        if isinstance(value, (ast.List, ast.Tuple)):
            yield from ((entry, False) for entry in value.elts)
        elif isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
            remaining.extend((value.right, value.left))
        else:
            yield value, True


def _argument(call, position, name):
    if any(isinstance(arg, ast.Starred) for arg in call.args[:position + 1]):
        return None
    matches = [arg.value for arg in call.keywords if arg.arg == name]
    if len(call.args) > position:
        matches.append(call.args[position])
    return matches[0] if len(matches) == 1 else None


def _route_target(expression, names):
    if isinstance(expression, ast.Call):
        constructor = qualified_name(expression.func, names)
        if constructor == "django.urls.include":
            module = _argument(expression, 0, "arg")
            if isinstance(module, ast.Tuple) and len(module.elts) == 2:
                module = module.elts[0]
            if isinstance(module, ast.Constant) and isinstance(module.value, str):
                return module.value, "include"
            return qualified_name(module, names), "include"
        if isinstance(expression.func, ast.Attribute) and expression.func.attr == "as_view":
            return qualified_name(expression.func.value, names), "view"
    return qualified_name(expression, names), "view"


def _routing_source(tree, file, names, views):
    urlconf = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == "urlpatterns" for target in targets):
            urlconf = source_ref(file, node)
    return {
        "definitions": {
            node.name: source_ref(file, node)
            for node in tree.body if isinstance(node, DEFINITIONS) and names.get(node.name) == node.name
        },
        "api_views": {view["name"]: view for view in views},
        "urlconf": urlconf,
    }


def django_routes(tree, names, file):
    entries = iter(_urlpatterns_entries(tree))
    first = next(entries, None)
    if first is None:
        return
    for expression, collection in chain((first,), entries):
        pattern = None
        pattern_kind = ""
        target = ""
        target_kind = "view"
        actions = {}
        constructor = qualified_name(expression.func, names) if isinstance(expression, ast.Call) else ""
        if collection:
            reason = "The URL pattern collection is assembled dynamically."
        elif constructor in _URL_CONSTRUCTORS:
            pattern_kind = constructor.rsplit(".", 1)[-1]
            route = _argument(expression, 0, "route")
            if isinstance(route, ast.Constant) and isinstance(route.value, str):
                pattern = route.value
            view = _argument(expression, 1, "view")
            target, target_kind = _route_target(view, names)
            actions = viewset_actions(view)
            if pattern is None:
                reason = "The URL pattern is computed or missing."
            elif not target:
                reason = "The linked view or included URLconf could not be identified."
            else:
                reason = ""
        else:
            reason = "This route entry does not directly declare a Django path or re_path."
        yield {
            "pattern": pattern,
            "pattern_kind": pattern_kind,
            "target": target,
            "target_kind": target_kind,
            "action_map": actions,
            "status": "unresolved" if reason else "linked",
            "reason": reason,
            "source": source_ref(file, expression),
        }


def router_registrations(tree, names, bindings, file):
    routers = set()
    for node in tree.body:
        name, value = named_assignment(node)
        if bindings[name] == 1 and isinstance(value, ast.Call) and qualified_name(value.func, names) in _ROUTERS:
            routers.add(name)
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if (
            not isinstance(call.func, ast.Attribute) or call.func.attr != "register"
            or not isinstance(call.func.value, ast.Name) or call.func.value.id not in routers
        ):
            continue
        prefix = _argument(call, 0, "prefix")
        yield {
            "pattern": prefix.value if isinstance(prefix, ast.Constant) and isinstance(prefix.value, str) else None,
            "pattern_kind": "router_prefix", "target_kind": "view",
            "target": qualified_name(_argument(call, 1, "viewset"), names), "action_map": {},
            "status": "unresolved", "reason": "Router registration detected. Generated URL patterns are unresolved.",
            "source": source_ref(file, call),
        }


def _collect(rows, discovered, limit):
    for row in discovered:
        if len(rows) >= limit:
            return True
        rows.append(row)
    return False


def _configuration_candidate(path):
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]
    return (
        name in {"pyproject.toml", "settings.py"}
        or (name.startswith("requirements") and name.endswith((".txt", ".in")))
        or (name.endswith(".py") and "settings" in parts[:-1])
    )


def analyze(snapshot):
    files, fields, routes, model_rows, api_rows, symbols = [], [], [], [], [], []
    signals, versions = [], []
    limits = set()
    routing_sources = {}
    parsed_count = parsed_bytes = 0
    config_count = config_bytes = 0
    partial = False

    for file in snapshot.files:
        category, reason = classify(file["path"])
        assessment = {**file, "category": category, "status": "excluded", "reason": reason}
        files.append(assessment)
        size = file["size_bytes"]
        if category == "configuration" and _configuration_candidate(file["path"]):
            if size > MAX_SOURCE_BYTES or config_count >= MAX_CONFIG_FILES or config_bytes + size > MAX_CONFIG_BYTES:
                assessment.update(status="limited", reason="Configuration inspection limit reached.")
                partial = True
                continue
            config_count += 1
            config_bytes += size
            try:
                text = snapshot.read_source(file).decode("utf-8-sig")
                assessment["line_count"] = max(len(text.splitlines()), 1)
                config_signals, config_versions = configuration_evidence(assessment, text)
            except (ValueError, SyntaxError, RecursionError, OverflowError):
                assessment.update(status="invalid", reason="Configuration declarations could not be inspected.")
                partial = True
            else:
                assessment["reason"] = "Configuration inspected for component and version evidence."
                signals.extend(config_signals)
                if _collect(versions, config_versions, MAX_VERSION_DECLARATIONS):
                    limits.add("Version declarations")
            continue
        if category != "source":
            continue
        if size > MAX_SOURCE_BYTES or parsed_count >= MAX_SOURCE_FILES or parsed_bytes + size > MAX_ANALYSIS_BYTES:
            assessment.update(status="limited", reason="Python analysis limit reached for this file.")
            partial = True
            continue
        parsed_count += 1
        parsed_bytes += size
        try:
            source = snapshot.read_source(file).decode("utf-8-sig")
            tree = ast.parse(source, filename=file["path"])
        except UnicodeDecodeError:
            assessment.update(status="invalid", reason="Source could not be decoded as UTF-8.")
            partial = True
            continue
        except SyntaxError as exc:
            assessment.update(status="invalid", reason=f"Python syntax error on line {exc.lineno or 1}.")
            partial = True
            continue
        except (RecursionError, OverflowError, ValueError):
            assessment.update(status="limited", reason="Source exceeds the parser's supported limits.")
            partial = True
            continue
        assessment["status"] = "parsed"
        assessment["line_count"] = max(len(source.splitlines()), 1)
        bindings = binding_counts(tree)
        names = symbol_bindings(tree, bindings)
        signals.extend(source_signals(tree, names, assessment))
        views = list(api_views(tree, names, file))
        routing_sources[file["path"]] = _routing_source(tree, file, names, views)
        route_candidates = chain(django_routes(tree, names, file), router_registrations(tree, names, bindings, file))
        for label, rows, found, limit in (
            ("Routes", routes, route_candidates, MAX_ROUTES),
            ("Serializer fields", fields, serializer_fields(tree, names, file), MAX_FIELDS),
            ("Models", model_rows, models(tree, names, file), MAX_MODELS),
            ("API views", api_rows, views, MAX_API_VIEWS),
            ("Python declarations", symbols, declarations(tree, file), MAX_DECLARATIONS),
        ):
            if label not in limits and _collect(rows, found, limit):
                limits.add(label)

    mount_limit = resolve_routes(routes, routing_sources)
    component_rows = components(signals, versions, files)
    roots = {component["root"] for component in component_rows}
    for row in chain(routes, fields, model_rows, api_rows, symbols):
        path = row["source"]["path"]
        root = directory(path)
        while root not in roots and root != ".":
            root = directory(root)
        if root not in roots:
            root = directory(path)
            roots.add(root)
            component_rows.append({
                "root": root, "name": root, "language": "Python", "framework": "Unknown",
                "framework_scope": "Python declaration inventory",
                "frameworks": [], "framework_version": "Unknown", "declared_versions": [],
                "evidence": [], "source": row["source"],
            })
        row["component"] = root

    partial |= any(route["status"] == "unresolved" for route in routes)
    partial |= any(field["minimum_status"] == "unresolved" for field in fields)
    partial |= any(model["status"] == "unresolved" for model in model_rows)
    partial |= any(field["status"] == "unresolved" for model in model_rows for field in model["fields"])
    partial |= any(constraint["value"] is None for model in model_rows for constraint in model["constraints"])
    if any(model.get("limit_reached") for model in model_rows):
        limits.add("Model fields or constraints")
    inventory = {
        "components": component_rows,
        "declared_versions": versions,
        "fields": fields,
        "routes": routes,
        "models": model_rows,
        "api_views": api_rows,
        "declarations": symbols,
        "files": files,
        "detection_limits": sorted(limits),
        "field_limit_reached": "Serializer fields" in limits,
        "route_limit_reached": "Routes" in limits,
        "mount_limit_reached": mount_limit,
        "partial": partial or bool(limits) or mount_limit,
    }
    validate_source_evidence(inventory)
    return inventory
