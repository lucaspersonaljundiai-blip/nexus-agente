"""Optional, read-only AST tripwire for the NEXUS supervised entrypoint.

It checks selected syntactic anchors, not runtime reachability, credentials,
API behavior, transport delivery or M0/E2E acceptance. Nothing is imported
from the application and no network/DB calls are made.
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path

KEYS = (
    'supervised_wsgi_export', 'worker_and_flag_gate', 'protected_builder',
    'explicit_operator_start', 'webhook_closed_until_start',
    'integrated_host_delegation',
)


def _attr(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f'{_attr(node.value)}.{node.attr}'
    return ''


def _class(tree: ast.Module, name: str) -> ast.ClassDef | None:
    return next((x for x in tree.body if isinstance(x, ast.ClassDef) and x.name == name), None)


def _method(owner: ast.ClassDef | None, name: str) -> ast.FunctionDef | None:
    return next((x for x in (owner.body if owner else [])
                 if isinstance(x, ast.FunctionDef) and x.name == name), None)


def _calls(root: ast.AST | None, name: str) -> list[ast.Call]:
    return [x for x in ast.walk(root) if isinstance(x, ast.Call)
            and _attr(x.func) == name] if root else []


def _literal(node: ast.AST | None, value: object) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is type(value) and node.value == value


def _statement(root: ast.AST | None, token: str) -> bool:
    return root is not None and token in ast.unparse(root)


def _reply_503(root: ast.AST | None) -> bool:
    return any(len(c.args) > 1 and _literal(c.args[1], '503 Service Unavailable')
               for c in _calls(root, '_reply'))


def audit_supervisor(entry: str, control: str, host: str) -> dict[str, bool]:
    """Fail closed on invalid syntax or missing documented structural anchors."""
    try:
        e, c, h = (ast.parse(item) for item in (entry, control, host))
    except (SyntaxError, ValueError, TypeError):
        return dict.fromkeys(KEYS, False)
    entry_class = _class(e, 'OperatorSupervisorApplication')
    control_class = _class(c, 'OperatorSupervisorControl')
    host_class = _class(h, 'SupervisedHost')
    entry_call = _method(entry_class, '__call__')
    compose = _method(entry_class, '_compose')
    control_call = _method(control_class, '__call__')
    control_start = _method(control_class, '_start')
    host_init = _method(host_class, '__init__')
    host_call = _method(host_class, '__call__')

    exported = any(isinstance(stmt, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'application' for t in stmt.targets)
        and isinstance(stmt.value, ast.Call)
        and _attr(stmt.value.func) == 'OperatorSupervisorApplication'
        for stmt in e.body)
    # Inspect only the relevant methods. A module-wide string match would let
    # unrelated functions and comments impersonate the guarded path.
    gated = (_statement(entry_call, 'self._worker is None')
             and _statement(entry_call, "env.get(ENABLE_SETTING) != '1'")
             and bool(_calls(entry_call, 'control'))
             and _reply_503(entry_call))
    builders = (_calls(compose, 'ScopedOperatorHostBuilder')
                and _calls(compose, 'OperatorSupervisorControl'))
    protected_builder = bool(builders) and any(
        any(k.arg == 'host_builder' and _attr(k.value) == 'host_builder' for k in call.keywords)
        and any(k.arg == 'enabled' and _literal(k.value, True) for k in call.keywords)
        for call in _calls(compose, 'OperatorSupervisorControl'))
    protected_builder = (protected_builder
        and bool(_calls(compose, 'control.initialize_worker'))
        and _statement(compose, 'return control'))

    explicit_start = (_statement(control_call, 'path in (START, STOP)')
        and bool(_calls(control_call, 'self._authenticate'))
        and bool(_calls(control_call, 'self._start'))
        and _statement(control_call, 'if path == START')
        and bool(_calls(control_start, 'self._builder'))
        and _statement(control_start, 'self._host = host'))
    closed = (control_call is not None
        and _statement(control_call, "path == '/webhooks/whatsapp'")
        and _statement(control_call, 'if host is not None')
        and bool(_calls(control_call, 'host'))
        and _reply_503(control_call))
    integrated = (bool(_calls(host_init, 'bind_integrated_pilot'))
        and any(any(k.arg == 'enabled' and _literal(k.value, True) for k in call.keywords)
                for call in _calls(host_init, 'bind_integrated_pilot'))
        and bool(_calls(host_call, 'self._app')))

    return dict(zip(KEYS, (exported and entry_call is not None, gated,
        protected_builder, explicit_start, closed, integrated)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_root', type=Path)
    args = parser.parse_args(argv)
    folder = args.source_root / 'nexus_integrado' / 'nexus_adaptacao'
    try:
        sources = [(folder / f).read_text(encoding='utf-8') for f in (
            'operator_supervisor_wsgi.py', 'operator_supervisor_control.py',
            'family_supervised_host.py')]
    except (OSError, UnicodeError) as exc:
        print(json.dumps({'passed': False, 'error': type(exc).__name__}, sort_keys=True))
        return 2
    checks = audit_supervisor(*sources)
    passed = all(checks.values())
    print(json.dumps({'passed': passed, 'checks': checks,
                      'scope': 'offline_optional_not_M0_gate'}, sort_keys=True))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
