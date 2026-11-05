#!/usr/bin/env python3
"""Check or explicitly launch the protected local pilot on Linux/WSL.

The default is a local, read-only preflight. The private JSON file is never
executed, copied into the checkout or included in output. Launching the HTTP
host does not START the authenticated operator supervisor or grant authority.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from local_pilot_preflight import (
    PrivateEnvironmentError,
    check_environment,
    load_private_environment,
)


ROOT = Path(__file__).resolve().parents[1]
_SYSTEM_ENV = frozenset(("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR"))
_GUNICORN_ARGS = (
    "-I", "-m", "gunicorn",
    "--config", "nexus_integrado/gunicorn_meta_lab_conf.py",
    "--chdir", "nexus_integrado",
    "--bind", "127.0.0.1:8765",
    "--workers", "1",
    "--threads", "2",
    "--worker-class", "gthread",
    "--forwarded-allow-ips", "127.0.0.1",
    "--no-control-socket",
    "--timeout", "30",
    "--log-level", "warning",
    "nexus_adaptacao.operator_supervisor_wsgi:application",
)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's normal error includes unexpected arguments (possibly a
        # private path or an accidentally supplied credential).
        self.exit(2, "invalid_arguments: use --help\n")


def build_command() -> list[str]:
    """Fixed argv: no user-provided executable, bind, module or gunicorn flag."""
    return [sys.executable, *_GUNICORN_ARGS]


def child_environment(private: dict[str, str], inherited=None) -> dict[str, str]:
    """Use only validated file values; ambient NEXUS and runtime overrides die."""
    if type(private) is not dict or any(
        type(key) is not str or not key.startswith("NEXUS_")
        or type(value) is not str or "\x00" in key or "\x00" in value
        or "ADMIN" in key or "APPROVER" in key
        for key, value in private.items()
    ):
        raise PrivateEnvironmentError("Private configuration unavailable")
    inherited = os.environ if inherited is None else inherited
    clean = {key: value for key, value in inherited.items()
             if key in _SYSTEM_ENV and type(value) is str and "\x00" not in value}
    clean.update(private)
    return clean


def _emit(payload):
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True), flush=True)


def main(argv=None) -> int:
    parser = _Parser(
        prog="run_local_pilot.py", allow_abbrev=False,
        description="Check the local pilot; use --run explicitly to launch its HTTP host.",
    )
    parser.add_argument("--config", required=True, metavar="PRIVATE_JSON",
                        help="Private owner-only JSON outside the checkout; never printed.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Only preflight (the default).")
    mode.add_argument("--run", action="store_true", help="Launch after successful preflight.")
    args = parser.parse_args(argv)

    try:
        private = load_private_environment(args.config)
        result = check_environment(private)
        env = child_environment(private)
    except (PrivateEnvironmentError, OSError, ValueError):
        _emit({"ok": False, "error": "private_configuration_unavailable",
               "process_started": False})
        return 2
    except Exception:
        _emit({"ok": False, "error": "preflight_unavailable", "process_started": False})
        return 2

    # The preflight contract returns only fixed check IDs and setting names.
    # Replace sys.executable with a generic label in the reviewable command:
    # the actual interpreter path may itself contain private information.
    _emit({"mode": "run" if args.run else "check", "preflight": result,
           "command": ["python", *_GUNICORN_ARGS], "process_started": False,
           "supervisor_started": False})
    if result.get("ok") is not True:
        return 2
    if not args.run:
        return 0

    try:
        completed = subprocess.run(build_command(), cwd=str(ROOT), env=env,
                                   close_fds=True, check=False)
    except KeyboardInterrupt:
        return 130
    except Exception:
        _emit({"ok": False, "error": "host_launch_failed"})
        return 3
    return completed.returncode if 0 <= completed.returncode <= 255 else 1


if __name__ == "__main__":
    raise SystemExit(main())
