"""Link route declarations to source modules and bounded static mount paths."""

from collections import defaultdict, deque
from pathlib import PurePosixPath

MAX_MOUNTS_PER_URLCONF = 8
MAX_MOUNTED_PATTERN_LENGTH = 2048


def _module_index(files):
    modules = defaultdict(list)
    for path in files:
        parts = PurePosixPath(path).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[parts].append(path)
    return modules


def _find_target(route, files, modules):
    target = route["target"]
    relative_level = len(target) - len(target.lstrip("."))
    parts = tuple(target.lstrip(".").split("."))
    source_path = route["source"]["path"]
    is_view = route["target_kind"] == "view"
    module = parts[:-1] if is_view else parts
    if relative_level:
        package = PurePosixPath(source_path).parts[:-1]
        if relative_level > len(package):
            return None, "The relative target is outside the detected source package."
        candidates = modules.get(package[:len(package) - relative_level + 1] + module, ())
    elif is_view and not module:
        candidates = (source_path,)
    else:
        candidates = [
            path for parts, paths in modules.items() if parts[-len(module):] == module for path in paths
        ]

    kind = "view" if is_view else "included URLconf"
    if not candidates:
        return None, f"The {kind} module was not found in the analyzed source."
    if len(candidates) > 1:
        return None, f"Multiple source modules match the {kind}."
    evidence = files[candidates[0]]
    if is_view:
        definition = evidence["definitions"].get(parts[-1])
        return (definition, "") if definition else (None, "The view definition could not be found in its source module.")
    definition = evidence["urlconf"]
    return (definition, "") if definition else (None, "The included module has no detected urlpatterns declaration.")


def _break_include_cycles(edges):
    visiting, visited = set(), set()

    def visit(filename):
        visiting.add(filename)
        for route in edges.get(filename, ()):
            child = route["target_source"]["path"]
            if child in visiting:
                route.update(status="unresolved", reason="Cyclic URLconf include.")
            elif child not in visited:
                visit(child)
        visiting.remove(filename)
        visited.add(filename)

    for filename in sorted(edges):
        if filename not in visited:
            visit(filename)


def _add_mounted_patterns(routes):
    edges = defaultdict(list)
    included_files = set()
    for route in routes:
        if route["target_kind"] == "include" and route["target_source"]:
            included_files.add(route["target_source"]["path"])
            if route["status"] == "linked":
                edges[route["source"]["path"]].append(route)

    _break_include_cycles(edges)
    roots = sorted(edges.keys() - included_files)
    pending = deque((filename, "") for filename in roots)
    prefixes = defaultdict(set)
    truncated = False
    while pending:
        filename, prefix = pending.popleft()
        for route in edges.get(filename, ()):
            if route["status"] != "linked" or route["pattern_kind"] != "path":
                continue
            child = route["target_source"]["path"]
            mounted = prefix + route["pattern"]
            if mounted in prefixes[child]:
                continue
            if len(mounted) >= MAX_MOUNTED_PATTERN_LENGTH or len(prefixes[child]) >= MAX_MOUNTS_PER_URLCONF:
                truncated = True
                continue
            prefixes[child].add(mounted)
            pending.append((child, mounted))

    for route in routes:
        route["mounted_patterns"] = []
        if route["pattern_kind"] == "path" and route["pattern"] is not None:
            for prefix in sorted(prefixes.get(route["source"]["path"], ())):
                if len(prefix) + len(route["pattern"]) >= MAX_MOUNTED_PATTERN_LENGTH:
                    truncated = True
                else:
                    route["mounted_patterns"].append(f"/{prefix}{route['pattern']}")
    return truncated


def resolve_routes(routes, files):
    if not routes:
        return False
    modules = _module_index(files)
    for route in routes:
        route["target_source"] = None
        route["operations"] = []
        if route["target"]:
            target_source, reason = _find_target(route, files, modules)
            route["target_source"] = target_source
            if reason:
                route.update(status="unresolved", reason=f"{route['reason']} {reason}".strip())
            elif route["target_kind"] == "view":
                name = route["target"].rsplit(".", 1)[-1]
                api = files[target_source["path"]]["api_views"].get(name)
                if api:
                    actions = route["action_map"]
                    if actions and api["kind"] == "Viewset":
                        for method, handler in actions.items():
                            source = api["handlers"].get(handler)
                            if source:
                                route["operations"].append({
                                    "method": method, "handler": f"{name}.{handler}", "source": source,
                                })
                            else:
                                message = f"The declared {method} action has no local handler definition."
                                route.update(status="unresolved", reason=f"{route['reason']} {message}".strip())
                    elif api["kind"] != "Viewset":
                        route["operations"] = api["operations"]
    return _add_mounted_patterns(routes)
