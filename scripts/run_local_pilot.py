#!/usr/bin/env python3
"""Check or explicitly launch the protected local pilot on Linux/WSL.

The default is a local, read-only preflight. The private JSON file is never
executed, copied into the checkout or included in output. Launching the HTTP
host does not START the authenticated operator supervisor or grant authority.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys

from local_pilot_preflight import (
    PrivateEnvironmentError,
    check_environment,
    load_private_environment,
    open_private_file,
    MAX_ENV_BYTES,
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


def _descriptor_path(fd):
    return f"/proc/self/fd/{fd}"


def _tls_files(stack, config):
    from cryptography import x509

    directory = Path(config).parent
    cert, _ = stack.enter_context(open_private_file(directory / "localhost-cert.pem", modes=(0o600, 0o644)))
    key, _ = stack.enter_context(open_private_file(directory / "localhost-key.pem"))
    leaf = x509.load_pem_x509_certificate(os.pread(cert, MAX_ENV_BYTES, 0))
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    now = datetime.now(timezone.utc)
    if ("localhost" not in names.value.get_values_for_type(x509.DNSName) or
            not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc):
        raise ValueError("Invalid localhost certificate")
    # A password callback is invoked only for an encrypted PEM. Gunicorn must never prompt.
    def reject_encrypted_key():
        raise ValueError("Unencrypted TLS key required")

    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
        _descriptor_path(cert), _descriptor_path(key), password=reject_encrypted_key)
    return cert, key


def build_command(tls_fds=(), *, first_enrollment=False, calendar_consent=False) -> list[str]:
    """Fixed argv. In direct TLS mode, pass only the two pinned file descriptors."""
    args = list(_GUNICORN_ARGS)
    if first_enrollment or calendar_consent:
        if len(tls_fds) != 2 or first_enrollment and calendar_consent:
            raise ValueError("Separate local OAuth profile and direct TLS required")
        args[-1] = ("nexus_adaptacao.google_integration_runtime:local_first_enrollment()" if first_enrollment
                    else "nexus_adaptacao.local_calendar_consent:application_factory()")
    if tls_fds:
        index = args.index("--forwarded-allow-ips")
        args[index:index + 2] = [
            "--forwarded-allow-ips", "", "--forwarder-headers", "",
            "--certfile", _descriptor_path(tls_fds[0]), "--keyfile", _descriptor_path(tls_fds[1]),
        ]
    return [sys.executable, *args]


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
    parser.add_argument("--localhost-tls", action="store_true",
                        help="Serve HTTPS directly on loopback for the exact origin https://localhost.")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--first-enrollment", action="store_true",
                        help="Serve only supervised first-account enrollment over localhost TLS.")
    profiles.add_argument("--calendar-consent", action="store_true",
                          help="Serve operator login and calendar consent on the existing local HTTPS origin.")
    args = parser.parse_args(argv)
    if (args.first_enrollment or args.calendar_consent) and not args.localhost_tls:
        parser.error("Selected profile requires --localhost-tls")
    with ExitStack() as stack:
        return _execute(args, stack)


def _execute(args, stack):
    try:
        private = load_private_environment(args.config)
        result = check_environment(private, localhost_tls=args.localhost_tls,
                                   first_enrollment=args.first_enrollment, calendar_consent=args.calendar_consent)
        env = child_environment(private)
    except (PrivateEnvironmentError, OSError, ValueError):
        _emit({"ok": False, "error": "private_configuration_unavailable",
               "process_started": False})
        return 2
    except Exception:
        _emit({"ok": False, "error": "preflight_unavailable", "process_started": False})
        return 2

    tls_fds = ()
    if args.localhost_tls:
        try:
            tls_fds = _tls_files(stack, args.config)
        except Exception:
            _emit({"ok": False, "error": "localhost_tls_files_rejected", "process_started": False})
            return 2

    command = build_command(tls_fds, first_enrollment=args.first_enrollment, calendar_consent=args.calendar_consent)
    # The preflight contract returns only fixed check IDs and setting names.
    # Replace sys.executable with a generic label in the reviewable command:
    # the actual interpreter path may itself contain private information.
    _emit({"mode": "run" if args.run else "check", "preflight": result,
           "command": ["python", *command[1:]], "process_started": False,
           "supervisor_started": False})
    if result.get("ok") is not True:
        return 2
    if not args.run:
        return 0

    try:
        completed = subprocess.run(command, cwd=str(ROOT), env=env,
                                   close_fds=True, pass_fds=tls_fds, check=False)
    except KeyboardInterrupt:
        return 130
    except Exception:
        _emit({"ok": False, "error": "host_launch_failed"})
        return 3
    return completed.returncode if 0 <= completed.returncode <= 255 else 1


if __name__ == "__main__":
    raise SystemExit(main())
