"""Static Django persistence and HTTP declaration detection."""

import ast
from itertools import islice
from pathlib import PurePosixPath

from .source import binding_counts, keyword, literal_integer, literal_strings, named_assignment, qualified_name, source_ref

DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_MODEL_BASES = {"django.db.models.Model", "django.db.models.base.Model"}
_FIELD_NAMESPACES = {"django.db.models", "django.db.models.fields", "django.db.models.fields.related"}
_MAX_MODEL_ITEMS = 100
_MODEL_FIELDS = {
    "AutoField": "integer", "BigAutoField": "integer", "SmallAutoField": "integer",
    "IntegerField": "integer", "BigIntegerField": "integer", "SmallIntegerField": "integer",
    "PositiveIntegerField": "integer", "PositiveBigIntegerField": "integer", "PositiveSmallIntegerField": "integer",
    "CharField": "string", "TextField": "string", "SlugField": "string", "EmailField": "string",
    "URLField": "string", "GenericIPAddressField": "string", "UUIDField": "string",
    "BooleanField": "boolean", "DecimalField": "decimal", "FloatField": "decimal",
    "DateField": "string", "DateTimeField": "string", "TimeField": "string", "DurationField": "string",
    "BinaryField": "unknown", "JSONField": "unknown", "FileField": "string", "ImageField": "string",
    "ForeignKey": "unknown", "OneToOneField": "unknown", "ManyToManyField": "array",
}
_RELATION_FIELDS = {"ForeignKey", "OneToOneField", "ManyToManyField"}
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}
_DJANGO_VIEWS = {"django.views.View", "django.views.generic.View", "django.views.generic.base.View"}
_DRF_VIEWS = {"rest_framework.views.APIView", "rest_framework.generics.GenericAPIView"}
_VIEWSETS = {"ViewSet", "GenericViewSet", "ModelViewSet", "ReadOnlyModelViewSet", "ViewSetMixin"}


def declarations(tree, file):
    for node in tree.body:
        if not isinstance(node, DEFINITIONS):
            continue
        kind = "class" if isinstance(node, ast.ClassDef) else "function"
        yield {"name": node.name, "kind": kind, "source": source_ref(file, node)}
        if isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, FUNCTIONS):
                    yield {"name": f"{node.name}.{member.name}", "kind": "method", "source": source_ref(file, member)}


def _constraint(label, value, layer, file, node):
    return {"label": label, "value": value, "layer": layer, "source": source_ref(file, node)}


def _field_constraints(call, names, file):
    constraints = []
    for key, label, layer in (
        ("null", "Nullable", "database"),
        ("unique", "Unique", "database"),
        ("primary_key", "Primary key", "database"),
        ("blank", "Blank allowed", "model_validation"),
        ("max_length", "Maximum length", "model_validation"),
    ):
        value = keyword(call, key)
        if key == "max_length":
            length = literal_integer(value)
            if length is not None and 0 < length < 2**63:
                constraints.append(_constraint(label, length, layer, file, value))
        elif isinstance(value, ast.Constant) and type(value.value) is bool:
            constraints.append(_constraint(label, value.value, layer, file, value))
    validators = keyword(call, "validators")
    if isinstance(validators, (ast.List, ast.Tuple)):
        for validator in validators.elts:
            if not isinstance(validator, ast.Call):
                continue
            symbol = qualified_name(validator.func, names)
            if symbol not in {"django.core.validators.MinValueValidator", "django.core.validators.MaxValueValidator"}:
                continue
            value = literal_integer(validator.args[0] if validator.args else keyword(validator, "limit_value"))
            if value is not None and -(2**63) <= value < 2**63:
                label = "Inclusive minimum" if symbol.endswith(".MinValueValidator") else "Inclusive maximum"
                constraints.append(_constraint(label, value, "model_validation", file, validator))
    return constraints


def _model_constraints(node, names, file):
    for meta in node.body:
        if not isinstance(meta, ast.ClassDef) or meta.name != "Meta":
            continue
        for statement in meta.body:
            attribute, value = named_assignment(statement)
            if attribute != "constraints":
                continue
            if not isinstance(value, (ast.Tuple, ast.List)):
                if value is not None:
                    yield _constraint("Computed model constraints", None, "database", file, value)
                continue
            for call in value.elts:
                if not isinstance(call, ast.Call):
                    yield _constraint("Unresolved model constraint", None, "database", file, call)
                    continue
                symbol = qualified_name(call.func, names)
                if symbol == "django.db.models.UniqueConstraint":
                    fields = literal_strings(keyword(call, "fields"))
                    if not fields or len(call.args) or any(
                        kw.arg in (None, "condition", "opclasses", "nulls_distinct") for kw in call.keywords
                    ):
                        fields = None
                    yield _constraint("Unique fields", fields, "database", file, call)
                elif symbol == "django.db.models.CheckConstraint":
                    condition = keyword(call, "condition") or keyword(call, "check")
                    value = None
                    if (
                        isinstance(condition, ast.Call)
                        and qualified_name(condition.func, names) == "django.db.models.Q"
                        and not condition.args and len(condition.keywords) == 1
                    ):
                        lookup = condition.keywords[0]
                        bound = literal_integer(lookup.value)
                        if lookup.arg and lookup.arg.endswith("__gte") and bound is not None and -(2**63) <= bound < 2**63:
                            value = {"field": lookup.arg[:-5], "minimum": bound, "inclusive": True}
                    yield _constraint("Check constraint", value, "database", file, call)
                else:
                    yield _constraint("Unresolved model constraint", None, "database", file, call)


def models(tree, names, file):
    local_models = set()
    path = PurePosixPath(file["path"])
    model_module = path.name == "models.py" or "models" in path.parts[:-1]
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {qualified_name(base, names) for base in node.bases}
        if not bases.intersection(local_models | _MODEL_BASES):
            if model_module and node.bases and any(
                base != "object" and not base.startswith("django.db.models.") for base in bases
            ):
                yield {
                    "name": node.name, "fields": [], "constraints": [], "status": "unresolved",
                    "reason": "The model base could not be matched to a supported Django model.",
                    "source": source_ref(file, node),
                }
            continue
        if names.get(node.name) == node.name:
            local_models.add(node.name)
        counts = binding_counts(node)
        fields = []
        field_limit = False
        for statement in node.body:
            name, call = named_assignment(statement)
            if not isinstance(call, ast.Call) or counts[name] != 1:
                continue
            symbol = qualified_name(call.func, names)
            namespace, _, kind = symbol.rpartition(".")
            supported = namespace in _FIELD_NAMESPACES and kind in _MODEL_FIELDS
            if not supported and not kind.endswith("Field"):
                continue
            if len(fields) >= _MAX_MODEL_ITEMS:
                field_limit = True
                break
            relation = ""
            if kind in _RELATION_FIELDS:
                target = call.args[0] if call.args else keyword(call, "to")
                if isinstance(target, ast.Constant) and isinstance(target.value, str):
                    relation = target.value
                else:
                    relation = qualified_name(target, names)
            fields.append({
                "name": name, "field_type": kind, "data_type": _MODEL_FIELDS[kind] if supported else "unknown",
                "status": "declared" if supported else "unresolved",
                "related_model": relation, "constraints": _field_constraints(call, names, file) if supported else [],
                "source": source_ref(file, statement),
            })
        constraints = list(islice(_model_constraints(node, names, file), _MAX_MODEL_ITEMS + 1))
        yield {
            "name": node.name, "fields": fields, "constraints": constraints[:_MAX_MODEL_ITEMS],
            "limit_reached": field_limit or len(constraints) > _MAX_MODEL_ITEMS,
            "status": "declared", "reason": "", "source": source_ref(file, node),
        }


def _http_methods(node):
    values = literal_strings(node)
    if values is None or any(value.upper() not in _METHODS for value in values):
        return []
    return list(dict.fromkeys(value.upper() for value in values))


def _operation(method, handler, file, node):
    return {"method": method, "handler": handler, "source": source_ref(file, node)}


def viewset_actions(view):
    if not isinstance(view, ast.Call) or not isinstance(view.func, ast.Attribute) or view.func.attr != "as_view":
        return {}
    mapping = view.args[0] if view.args else keyword(view, "actions")
    if not isinstance(mapping, ast.Dict):
        return {}
    return {
        method.value.upper(): handler.value
        for method, handler in zip(mapping.keys, mapping.values)
        if isinstance(method, ast.Constant) and isinstance(method.value, str) and method.value.upper() in _METHODS
        and isinstance(handler, ast.Constant) and isinstance(handler.value, str) and handler.value.isidentifier()
    }


def api_views(tree, names, file):
    for node in tree.body:
        if isinstance(node, FUNCTIONS):
            for decorator in node.decorator_list:
                symbol = qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator, names)
                if symbol in {"rest_framework.decorators.api_view", "django.views.decorators.http.require_http_methods"}:
                    if not isinstance(decorator, ast.Call):
                        continue
                    methods = _http_methods(decorator.args[0] if decorator.args else keyword(decorator, "http_method_names"))
                    framework = "DRF" if symbol.startswith("rest_framework.") else "Django"
                else:
                    methods = {
                        "django.views.decorators.http.require_GET": ["GET"],
                        "django.views.decorators.http.require_POST": ["POST"],
                        "django.views.decorators.http.require_safe": ["GET", "HEAD"],
                    }.get(symbol)
                    if methods is None:
                        continue
                    framework = "Django"
                yield {
                    "name": node.name, "kind": "Function view", "framework": framework,
                    "operations": [_operation(method, node.name, file, node) for method in methods],
                    "source": source_ref(file, node),
                }
                break
        elif isinstance(node, ast.ClassDef):
            bases = {qualified_name(base, names) for base in node.bases}
            viewset = bool(bases.intersection(f"rest_framework.viewsets.{base}" for base in _VIEWSETS))
            drf_view = bases & _DRF_VIEWS or any(
                base.startswith("rest_framework.generics.") and base.endswith("APIView") for base in bases
            )
            if not (viewset or drf_view or bases & _DJANGO_VIEWS):
                continue
            operations = []
            handlers = {}
            for member in node.body:
                if not isinstance(member, FUNCTIONS):
                    continue
                handler = f"{node.name}.{member.name}"
                if not viewset and member.name.upper() in _METHODS:
                    operations.append(_operation(member.name.upper(), handler, file, member))
                if viewset:
                    handlers[member.name] = source_ref(file, member)
                    for decorator in member.decorator_list:
                        if isinstance(decorator, ast.Call) and qualified_name(decorator.func, names) == "rest_framework.decorators.action":
                            operations.extend(
                                _operation(method, handler, file, member)
                                for method in _http_methods(keyword(decorator, "methods"))
                            )
            yield {
                "name": node.name, "kind": "Viewset" if viewset else "Class view",
                "framework": "DRF" if viewset or drf_view else "Django",
                "operations": operations, "handlers": handlers, "source": source_ref(file, node),
            }
