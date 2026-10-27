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


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and _name(n.func) == name]


def _imports_sender(tree: ast.Module) -> bool:
    return any(
        isinstance(n, ast.ImportFrom) and n.level == 1 and n.module is None
        and any(a.name == "operator_whatsapp_send" and
                a.asname == "_operator_whatsapp" for a in n.names)
        for n in ast.walk(tree)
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
    functions = [n for m in modules for n in ast.walk(m)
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

    # The migration call belongs in the worker's startup module, not the
    # HTTP request handler, and must not be hidden inside a function body.
    startup_calls = [n for statement in entry_ast.body
                     if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef,
                                                   ast.ClassDef))
                     for n in ast.walk(statement) if isinstance(n, ast.Call)]
    migration = any(_name(n.func) == "_operator_whatsapp.migrate_if_enabled"
                    for n in startup_calls)

    dispatch = any(
        isinstance(node, ast.If) and _route_in_if(node)
        and any(_calls(statement, "_operator_whatsapp.application")
                for statement in node.body)
        for fun in functions for node in ast.walk(fun)
    )

    signed_receipt = any(
        any(verified.lineno < receipt.lineno
            for verified in _calls(fun, "inspect_signed_webhook")
            for receipt in _calls(fun, "_operator_whatsapp.record_verified_statuses"))
        for fun in functions
    )
    return {
        "sender_contract": sender_contract,
        "sender_import": any(_imports_sender(m) for m in modules),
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
