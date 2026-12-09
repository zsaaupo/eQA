"""Shared helpers for source-only AST detection."""

import ast
from collections import Counter


def source_ref(file, node):
    return {
        "path": file["path"],
        "line_start": node.lineno,
        "line_end": node.end_lineno or node.lineno,
        "file_sha256": file["sha256"],
    }


def qualified_name(node, aliases):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        root = aliases.get(node.id)
        if root:
            return ".".join([root, *reversed(parts)])
    return ""


def binding_counts(tree):
    """Treat competing bindings conservatively, even in nested code."""
    counts = Counter()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            counts.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] += 1
        elif isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            owner = node.value
            while isinstance(owner, (ast.Attribute, ast.Subscript)):
                owner = owner.value
            if isinstance(owner, ast.Name):
                counts[owner.id] += 1
        elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            if node.name:
                counts[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            counts[node.rest] += 1
    return counts


def symbol_bindings(tree, counts):
    if counts["*"]:
        return {}
    names = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                if counts[name] == 1:
                    names[name] = alias.name if alias.asname else name
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (f"{node.module}." if node.module else "")
            for alias in node.names:
                name = alias.asname or alias.name
                if counts[name] == 1:
                    names[name] = prefix + alias.name
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and counts[node.name] == 1:
            names[node.name] = node.name
    return names


def named_assignment(node):
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        name = node.targets[0]
    elif isinstance(node, ast.AnnAssign):
        name = node.target
    else:
        return "", None
    return (name.id, node.value) if isinstance(name, ast.Name) else ("", None)


def literal_integer(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        if isinstance(node.operand, ast.Constant) and type(node.operand.value) is int:
            return -node.operand.value if isinstance(node.op, ast.USub) else node.operand.value
    return None


def keyword(call, name):
    matches = [argument.value for argument in call.keywords if argument.arg == name]
    return matches[0] if len(matches) == 1 else None


def literal_strings(node):
    if isinstance(node, (ast.List, ast.Tuple)) and all(
        isinstance(item, ast.Constant) and isinstance(item.value, str) for item in node.elts
    ):
        return [item.value for item in node.elts]
    return None
