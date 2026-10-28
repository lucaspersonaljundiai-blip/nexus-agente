"""Read-only, fail-closed AST tripwire for composing NEXUS Meta WSGI trees.

This proves presence/order of selected source anchors, NOT runtime reachability,
signature validity, sender authorization, provider delivery or E2E acceptance.
No imports of NEXUS modules and no network, database, or outbound requests.
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}"
    return ""


def _active_nodes(root: ast.AST) -> list[ast.AST]:
    """Exclude literal dead branches and nested, uninvoked definitions."""
    def visit(node: ast.AST):
        yield node
        if node is not root and isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            return
        if isinstance(node, ast.If) and isinstance(node.test, ast.Constant) \
                and type(node.test.value) is bool:
            # A literal True/False chooses exactly one branch, including else.
            for child in node.body if node.test.value else node.orelse:
                yield from visit(child)
            return
        for child in ast.iter_child_nodes(node):
            yield from visit(child)

    return list(visit(root))


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in _active_nodes(node)
            if isinstance(n, ast.Call) and _name(n.func) == name]


def _imports_sender(tree: ast.Module) -> bool:
    return any(
        isinstance(n, ast.ImportFrom) and n.level == 1 and n.module is None
        and any(a.name == "operator_whatsapp_send" and
                a.asname == "_operator_whatsapp" for a in n.names)
        for n in tree.body
    )


def _route_in_if(node: ast.If) -> bool:
    return any(
        isinstance(n, ast.Compare) and any(isinstance(op, ast.In) for op in n.ops)
        and any(_name(c) == "_operator_whatsapp.ROUTES" for c in n.comparators)
        and any(isinstance(c, ast.Constant) and c.value == "PATH_INFO"
                for c in ast.walk(n.left))
        for n in ast.walk(node.test)
    )


def inspect_sources(entry: str, handler: str, sender: str) -> dict[str, bool]:
    """Check compositional anchors, including safe fail on invalid Python syntax."""
    try:
        entry_ast = ast.parse(entry)
        handler_ast = ast.parse(handler)
        sender_ast = ast.parse(sender)
    except (SyntaxError, ValueError):
        return {k: False for k in (
            "sender_contract", "sender_import", "startup_migration",
            "operator_dispatch", "signed_receipt_order")}

    modules = (entry_ast, handler_ast)
    # Only module-level WSGI callables count; a nested dead-code decoy cannot
    # provide the callable imported by Gunicorn.
    # Python modules have separate global namespaces. A sender imported in
    # WSGI is NOT available by that name in a separately imported handler.
    functions = [(m, n) for m in modules for n in m.body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name == "application"]
    sender_defs = {n.name for n in sender_ast.body
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    sender_routes = any(
        isinstance(n, (ast.Assign, ast.AnnAssign))
        and any(isinstance(t, ast.Name) and t.id == "ROUTES"
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))
        for n in sender_ast.body)
    sender_contract = sender_routes and {
        "migrate_if_enabled", "record_verified_statuses", "application"
    }.issubset(sender_defs)

    # Require a direct startup expression, rather than a call concealed under
    # a dead conditional or an uninvoked nested scope.
    startup_calls = [stmt.value for stmt in entry_ast.body
                     if isinstance(stmt, ast.Expr)
                     and isinstance(stmt.value, ast.Call)]
    migration = _imports_sender(entry_ast) and any(
        _name(n.func) == "_operator_whatsapp.migrate_if_enabled"
        for n in startup_calls)

    dispatch = any(
        _imports_sender(module) and isinstance(node, ast.If)
        and _route_in_if(node)
        and _calls(ast.Module(body=node.body, type_ignores=[]),
                   "_operator_whatsapp.application")
        for module, fun in functions for node in _active_nodes(fun)
    )

    signed_receipt = any(
        _imports_sender(module) and any(
            verified.lineno < receipt.lineno
            for verified in _calls(fun, "inspect_signed_webhook")
            for receipt in _calls(fun, "_operator_whatsapp.record_verified_statuses"))
        for module, fun in functions
    )
    return {
        "sender_contract": sender_contract,
        "sender_import": _imports_sender(entry_ast) and all(
            _imports_sender(module) for module, fun in functions
            if _calls(fun, "_operator_whatsapp.application")
            or _calls(fun, "_operator_whatsapp.record_verified_statuses")),
        "startup_migration": migration,
        "operator_dispatch": dispatch,
        "signed_receipt_order": signed_receipt,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path,
                        help="a local, unmodified checkout to inspect offline")
    args = parser.parse_args(argv)
    folder = args.source_root / "nexus_integrado" / "nexus_adaptacao"
    try:
        entry = (folder / "meta_webhook_wsgi.py").read_text(encoding="utf-8")
        maybe_handler = folder / "meta_webhook_application.py"
        handler = maybe_handler.read_text(encoding="utf-8") if maybe_handler.is_file() else ""
        sender = (folder / "operator_whatsapp_send.py").read_text(encoding="utf-8")
        checks = inspect_sources(entry, handler, sender)
    except (OSError, UnicodeError) as exc:
        print(json.dumps({"passed": False, "error": type(exc).__name__}, sort_keys=True))
        return 2
    passed = all(checks.values())
    print(json.dumps({"passed": passed, "checks": checks}, sort_keys=True))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
