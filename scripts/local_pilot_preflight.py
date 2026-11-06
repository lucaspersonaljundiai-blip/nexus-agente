"""Offline checks for the existing NEXUS supervisor on Linux/WSL.

No provider, database or subprocess is contacted here. ``ok`` means only that
local configuration is compatible; it never proves grants, schemas, delivery or
operational readiness. Secret values are never included in a report or error.
"""
from __future__ import annotations

import base64
from collections.abc import Mapping
from contextlib import contextmanager
import importlib.metadata
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
from urllib.parse import parse_qsl, unquote, urlsplit

MAX_ENV_BYTES = 64 * 1024
CHECKOUT_ROOT = Path(__file__).resolve().parents[1]
PINNED_VERSIONS = {
    "gunicorn": "26.2.0", "psycopg": "3.3.6",
    "google-auth": "2.62.0", "google-auth-oauthlib": "1.5.0",
    "cryptography": "50.0.2",
}
RUNTIME_DSN = "NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN"
META_DSN = "NEXUS_META_POSTGRES_DSN"
FORBIDDEN_SETTINGS = frozenset((
    "NEXUS_GOOGLE_ENROLLMENT_ADMIN_DSN",
    "NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN",
))
FORBIDDEN_FLAGS = frozenset((
    "NEXUS_GOOGLE_ENROLLMENT_ENABLED", "NEXUS_SERVICE_CONFIG_APPROVAL_ENABLED",
    "NEXUS_FAMILY_CONSENT_ONLY_ENABLED", "NEXUS_META_STARTUP_ONE_SHOT",
    "NEXUS_META_REPLY_ONE_SHOT_ENABLED", "NEXUS_META_PRIVATE_TEST_RUN_ENABLED",
    "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL", "NEXUS_META_INVITE_TEMPLATE_PROBE",
    "NEXUS_FAMILY_SMOKE_ENABLED", "NEXUS_FAMILY_PG_SMOKE_ENABLED",
    "NEXUS_FAMILY_WINDOW_SMOKE_ENABLED", "NEXUS_FAMILY_SIGNED_PG_SMOKE_ENABLED",
    "NEXUS_MEDICAL_RECORD_SMOKE_ENABLED", "NEXUS_PUBLISHED_INTEGRATION_PG_SMOKE",
    "NEXUS_META_STARTUP_AUDIT", "NEXUS_META_DB_PREFLIGHT",
))
BOOLEAN_SETTINGS = FORBIDDEN_FLAGS | frozenset((
    "NEXUS_OPERATOR_SUPERVISOR_ENABLED", "NEXUS_GOOGLE_OAUTH_ENABLED",
    "NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED", "NEXUS_GOOGLE_READ_REFRESH_ENABLED",
    "NEXUS_OPERATOR_PILOT_REFRESH_ENABLED", "NEXUS_OPERATOR_PILOT_CANCEL_ENABLED",
    "NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED", "NEXUS_META_PROBE_ENABLED",
    "NEXUS_META_SANDBOX_ACK", "NEXUS_META_FAMILY_CONTACTS_ENABLED",
    "NEXUS_META_FAMILY_PILOT_ENABLED", "NEXUS_META_FAMILY_PILOT_SEND_ENABLED",
    "NEXUS_META_FAMILY_SEND_APPROVED", "NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED",
    "NEXUS_FAMILY_MULTI_ROLE_APPROVED", "NEXUS_OPERATOR_WHATSAPP_ENABLED",
))
GOOGLE_REQUIRED = (
    "NEXUS_GOOGLE_CLIENT_ID", "NEXUS_GOOGLE_CLIENT_SECRET",
    "NEXUS_GOOGLE_ORIGIN", "NEXUS_GOOGLE_BINDINGS_JSON",
    "NEXUS_GOOGLE_ENCRYPTION_KEY_B64", "NEXUS_GOOGLE_INDEX_KEY_B64", RUNTIME_DSN,
)
ENROLLMENT_FLAG = "NEXUS_GOOGLE_ENROLLMENT_ENABLED"
FIRST_ENROLLMENT_SETTINGS = frozenset(GOOGLE_REQUIRED) - {"NEXUS_GOOGLE_BINDINGS_JSON"} | {ENROLLMENT_FLAG}
WRITE_ENROLLMENTS = "NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON"
_WRITE_BINDING = ("operator_id", "clinic_id", "calendar_id", "google_account")
_WRITE_FIELDS = frozenset((*_WRITE_BINDING, "professional_id", "unit_id", "enrollment_reference"))
_WRITE_VALUE = re.compile(r"[!-~]{1,250}")
META_REQUIRED = (
    "NEXUS_META_VERIFY_TOKEN", "NEXUS_META_APP_SECRET",
    "NEXUS_META_TEST_CLINIC_ID", "NEXUS_META_CLINIC_PHONE_IDS_JSON",
    "NEXUS_META_TEST_PHONE_NUMBER_ID", "NEXUS_META_ALLOWED_TEST_SENDER",
    "NEXUS_META_EVENT_DIGEST_KEY", META_DSN,
)
_NAME = re.compile(r"NEXUS_[A-Z0-9_]{1,100}\Z")
_SERVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_TEST_PHONE = "1368227223044885"


class PrivateEnvironmentError(ValueError):
    """Safe error without file names, configuration values or chained errors."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate configuration field")
        result[key] = value
    return result


def _valid_environment(env):
    try:
        return (isinstance(env, Mapping) and len(env) <= 256 and
                all(type(key) is str and _NAME.fullmatch(key) and
                    type(value) is str and "\x00" not in value and
                    len(value.encode("utf-8")) <= MAX_ENV_BYTES
                    for key, value in env.items()))
    except Exception:
        return False


@contextmanager
def open_private_file(path, *, modes=(0o600,)):
    """Pin an owner-controlled regular file outside the checkout, without following links."""
    descriptors = []
    try:
        if not all(hasattr(os, key) for key in ("O_NOFOLLOW", "O_DIRECTORY", "getuid")):
            raise ValueError()
        target = Path(os.path.abspath(os.fspath(path)))
        if target == CHECKOUT_ROOT or CHECKOUT_ROOT in target.parents:
            raise ValueError()
        if not target.name:
            raise ValueError()
        directory = os.open(target.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(directory)
        for component in target.parts[1:-1]:
            directory = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=directory)
            descriptors.append(directory)
        descriptor = os.open(target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
        descriptors.append(descriptor)
        before = os.fstat(descriptor)
        if (not stat.S_ISREG(before.st_mode) or stat.S_IMODE(before.st_mode) not in modes or
                before.st_uid != os.getuid() or before.st_nlink != 1 or
                not 0 < before.st_size <= MAX_ENV_BYTES):
            raise ValueError()
        yield descriptor, before
    except Exception:
        raise PrivateEnvironmentError("Private configuration file rejected.") from None
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def load_private_environment(path):
    """Read a bounded, owner-only JSON file and reject concurrent modification."""
    try:
        with open_private_file(path) as (descriptor, before):
            raw = os.read(descriptor, MAX_ENV_BYTES + 1)
            after = os.fstat(descriptor)
            if (len(raw) != before.st_size or len(raw) > MAX_ENV_BYTES or
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                 before.st_ctime_ns, before.st_mode, before.st_uid, before.st_nlink) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                 after.st_ctime_ns, after.st_mode, after.st_uid, after.st_nlink)):
                raise ValueError()
        env = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if type(env) is not dict or not _valid_environment(env):
            raise ValueError()
        return dict(env)
    except Exception:
        raise PrivateEnvironmentError("Private configuration file rejected.") from None


def inspect_runtime():
    """Installed metadata and libpq syntax only; no connections or subprocesses."""
    packages = {}
    for package in PINNED_VERSIONS:
        try:
            packages[package] = importlib.metadata.version(package)
        except Exception:
            packages[package] = None
    libpq_version, require_auth_supported = 0, False
    try:
        from psycopg import pq
        libpq_version = pq.version()
        pq.Conninfo.parse(b"require_auth=scram-sha-256")
        require_auth_supported = True
    except Exception:
        pass
    return {"system": platform.system(), "python_version": tuple(sys.version_info[:3]),
            "packages": packages, "libpq_version": libpq_version,
            "require_auth_supported": require_auth_supported}


def _local_dsn(value):
    try:
        if (not value.startswith(("postgresql://", "postgres://")) or
                any(char.isspace() or ord(char) < 32 for char in value)):
            return False
        parsed = urlsplit(value)
        pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
        parameters = dict(pairs)
        allowed = {"sslmode", "sslrootcert", "sslcert", "sslkey", "connect_timeout",
                   "require_auth"}
        return (parsed.scheme in ("postgresql", "postgres") and
                parsed.hostname in ("127.0.0.1", "localhost", "::1") and
                unquote(parsed.username or "") == "nexus_pilot_runtime_v1" and
                bool(parsed.password) and bool(parsed.path[1:]) and
                "/" not in parsed.path[1:] and not parsed.fragment and
                (parsed.port is None or 1 <= parsed.port <= 65535) and
                len(pairs) == len(parameters) and set(parameters) <= allowed and
                parameters.get("sslmode") in ("require", "verify-ca", "verify-full") and
                parameters.get("require_auth") == "scram-sha-256")
    except Exception:
        return False


def _public_https_origin(value):
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.path or parsed.query or parsed.fragment or
                parsed.username is not None or parsed.password is not None or
                parsed.port not in (None, 443) or any(ord(char) <= 32 for char in value) or
                not host or host.endswith((".localhost", ".local")) or "." not in host):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        return all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part)
                   for part in host.split("."))
    except Exception:
        return False


def _bindings(value):
    try:
        rows = json.loads(value, object_pairs_hook=_unique_object)
        return (type(rows) is list and 1 <= len(rows) <= 100 and
                all(type(row) is list and len(row) == 4 and
                    all(type(part) is str and bool(part) for part in row) for row in rows) and
                len({tuple(row) for row in rows}) == len(rows))
    except Exception:
        return False


def _write_enrollments(value, read_bindings):
    """Check the local launcher's WRITE mappings without loading providers or custody."""
    try:
        rows = json.loads(value, object_pairs_hook=_unique_object)
        allowed = {tuple(row) for row in json.loads(read_bindings, object_pairs_hook=_unique_object)}
        if type(rows) is not list or not 1 <= len(rows) <= 100:
            return False
        mapped, references = set(), set()
        for row in rows:
            if (type(row) is not dict or row.keys() != _WRITE_FIELDS or
                    not all(type(v) is str and _WRITE_VALUE.fullmatch(v) for v in row.values())):
                return False
            binding = tuple(row[name] for name in _WRITE_BINDING)
            reference = row["enrollment_reference"]
            if binding not in allowed or binding in mapped or reference in references:
                return False
            mapped.add(binding)
            references.add(reference)
        return True
    except (TypeError, ValueError, RecursionError):
        return False


def _keys(env):
    try:
        keys = [base64.b64decode(env[name], validate=True) for name in
                ("NEXUS_GOOGLE_ENCRYPTION_KEY_B64", "NEXUS_GOOGLE_INDEX_KEY_B64")]
        return all(len(key) == 32 for key in keys) and keys[0] != keys[1]
    except Exception:
        return False


def check_environment(env, *, runtime=None, localhost_tls=False, first_enrollment=False, calendar_consent=False):
    """Return redacted checks; disabled supervisor is valid for healthz only."""
    valid = _valid_environment(env)
    env = dict(env) if valid else {}
    facts = inspect_runtime() if runtime is None else runtime
    checks = {"environment_format": bool(valid)}
    try:
        checks["linux_or_wsl"] = facts.get("system") == "Linux"
        version = facts.get("python_version", ())
        checks["python_version"] = (type(version) in (tuple, list) and
                                     tuple(version[:2]) >= (3, 11) and version[0] == 3)
        packages = facts.get("packages", {})
        for package, expected in PINNED_VERSIONS.items():
            checks["dependency_" + package.replace("-", "_")] = packages.get(package) == expected
        checks["libpq_scram"] = (type(facts.get("libpq_version")) is int and
                                 facts["libpq_version"] >= 160000 and
                                 facts.get("require_auth_supported") is True)
    except Exception:
        checks["runtime_inspection"] = False
    enabled = lambda name: env.get(name) == "1"
    present = lambda name: bool(env.get(name))
    disabled = (None, "", "0")
    checks["boolean_flags"] = all(env.get(name) in (*disabled, "1") for name in BOOLEAN_SETTINGS)
    forbidden = FORBIDDEN_FLAGS
    if first_enrollment:
        forbidden = FORBIDDEN_FLAGS - {ENROLLMENT_FLAG}
        checks["first_enrollment_isolated"] = (localhost_tls is True and enabled(ENROLLMENT_FLAG)
                                              and env.keys() <= FIRST_ENROLLMENT_SETTINGS)
    blocked_flags = sorted(name for name in forbidden if env.get(name) not in disabled)
    checks["startup_and_bootstrap_disabled"] = not blocked_flags
    checks["administrative_credentials_absent"] = not any(
        value and (key in FORBIDDEN_SETTINGS or "ADMIN" in key or "APPROVER" in key)
        for key, value in env.items())
    checks["known_database_settings_only"] = not any(
        value and "DSN" in key and key not in (RUNTIME_DSN, META_DSN)
        for key, value in env.items())
    for name, label in ((RUNTIME_DSN, "runtime_database_local_scram_tls"),
                        (META_DSN, "meta_database_local_scram_tls")):
        checks[label] = not present(name) or _local_dsn(env[name])
    checks["same_restricted_database"] = (not present(META_DSN) or
                                           env.get(META_DSN) == env.get(RUNTIME_DSN))
    supervisor = enabled("NEXUS_OPERATOR_SUPERVISOR_ENABLED")
    oauth = enabled("NEXUS_GOOGLE_OAUTH_ENABLED")
    write_enrollment = enabled("NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED")
    if calendar_consent:
        allowed = set(GOOGLE_REQUIRED) | {"NEXUS_GOOGLE_OAUTH_ENABLED", "NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED"}
        if write_enrollment:
            allowed.add(WRITE_ENROLLMENTS)
        checks["calendar_consent_isolated"] = (localhost_tls is True and not first_enrollment
                                               and oauth and env.keys() <= allowed)
        bindings = env.get("NEXUS_GOOGLE_BINDINGS_JSON")
        checks["single_calendar_consent_binding"] = _bindings(bindings) and len(json.loads(bindings)) == 1
    required = list(GOOGLE_REQUIRED) if supervisor or oauth or write_enrollment else []
    if first_enrollment:
        required.extend(FIRST_ENROLLMENT_SETTINGS)
    if localhost_tls:
        required.append("NEXUS_GOOGLE_ORIGIN")
    if supervisor or (write_enrollment and not calendar_consent):
        required.append("NEXUS_OPERATOR_SUPERVISOR_SERVICE_ID")
    if write_enrollment:
        required.append(WRITE_ENROLLMENTS)
        if not calendar_consent:
            checks["write_requires_supervisor_and_oauth"] = supervisor and oauth
        checks["write_enrollment_bindings"] = _write_enrollments(
            env.get(WRITE_ENROLLMENTS), env.get("NEXUS_GOOGLE_BINDINGS_JSON"))
    checks["supervisor_requires_oauth"] = not supervisor or oauth
    origin_check = (lambda value: value == "https://localhost") if localhost_tls else _public_https_origin
    for name, label, predicate in (
        ("NEXUS_GOOGLE_ORIGIN", "https_origin", origin_check),
        ("NEXUS_GOOGLE_BINDINGS_JSON", "google_bindings", _bindings),
        ("NEXUS_OPERATOR_SUPERVISOR_SERVICE_ID", "service_identifier", lambda v: bool(_SERVICE.fullmatch(v))),
    ):
        checks[label] = not present(name) or predicate(env[name])
    key_names = ("NEXUS_GOOGLE_ENCRYPTION_KEY_B64", "NEXUS_GOOGLE_INDEX_KEY_B64")
    checks["independent_encryption_keys"] = not any(map(present, key_names)) or _keys(env)
    try:
        capacity = env.get("NEXUS_OPERATOR_SUPERVISOR_CAPACITY", "32")
        checks["supervisor_capacity"] = capacity.isascii() and capacity.isdecimal() and 1 <= int(capacity) <= 1000
    except Exception:
        checks["supervisor_capacity"] = False
    read_refresh = enabled("NEXUS_GOOGLE_READ_REFRESH_ENABLED")
    pilot_refresh = enabled("NEXUS_OPERATOR_PILOT_REFRESH_ENABLED")
    changes = any(enabled(name) for name in
                  ("NEXUS_OPERATOR_PILOT_CANCEL_ENABLED", "NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED"))
    profile = env.get("NEXUS_OPERATOR_PILOT_PROFILE")
    checks["pilot_profile"] = profile in (None, "", "two-hour-v1")
    checks["refresh_profiles_exclusive"] = not (read_refresh and pilot_refresh)
    checks["changes_require_pilot_refresh"] = not changes or pilot_refresh
    checks["finite_refresh_profile"] = not pilot_refresh or profile == "two-hour-v1"
    if pilot_refresh:
        required.append("NEXUS_OPERATOR_PILOT_RUN_ID")
    if present("NEXUS_OPERATOR_PILOT_RUN_ID"):
        checks["run_identifier"] = bool(_SERVICE.fullmatch(env["NEXUS_OPERATOR_PILOT_RUN_ID"]))
    if pilot_refresh and present("NEXUS_GOOGLE_BINDINGS_JSON"):
        try:
            checks["single_refresh_binding"] = _bindings(env["NEXUS_GOOGLE_BINDINGS_JSON"]) and len(json.loads(env["NEXUS_GOOGLE_BINDINGS_JSON"])) == 1
        except Exception:
            checks["single_refresh_binding"] = False
    meta = any(enabled(name) for name in ("NEXUS_META_PROBE_ENABLED", "NEXUS_META_SANDBOX_ACK",
        "NEXUS_META_FAMILY_CONTACTS_ENABLED", "NEXUS_META_FAMILY_PILOT_ENABLED",
        "NEXUS_META_FAMILY_PILOT_SEND_ENABLED", "NEXUS_OPERATOR_WHATSAPP_ENABLED"))
    send = enabled("NEXUS_META_FAMILY_PILOT_SEND_ENABLED")
    if meta:
        required.extend(META_REQUIRED)
    if send:
        required.extend(("NEXUS_META_ACCESS_TOKEN", "NEXUS_META_GRAPH_VERSION", "NEXUS_FAMILY_SEND_ALLOWED_ROLE"))
    checks["meta_test_number"] = not present("NEXUS_META_TEST_PHONE_NUMBER_ID") or env["NEXUS_META_TEST_PHONE_NUMBER_ID"] == _TEST_PHONE
    checks["meta_pilot_sending_profile"] = not send or all(enabled(name) for name in (
        "NEXUS_META_PROBE_ENABLED", "NEXUS_META_SANDBOX_ACK", "NEXUS_META_FAMILY_CONTACTS_ENABLED",
        "NEXUS_META_FAMILY_PILOT_ENABLED", "NEXUS_META_FAMILY_SEND_APPROVED"))
    checks["legacy_recipient_role"] = not send or env.get("NEXUS_FAMILY_SEND_ALLOWED_ROLE") == "PAI"
    roles = env.get("NEXUS_FAMILY_SEND_ALLOWED_ROLES")
    approved = env.get("NEXUS_FAMILY_MULTI_ROLE_APPROVED")
    if roles is None and approved is None:
        checks["family_role_policy"] = True
    else:
        parts = roles.split(",") if type(roles) is str else []
        checks["family_role_policy"] = (approved == "1" and bool(parts) and
            len(parts) == len(set(parts)) and "PAI" in parts and
            set(parts) <= {"PAI", "ESPOSA", "MAE", "IRMA"})
    for name, label in (("NEXUS_META_VERIFY_TOKEN", "meta_verify_token"),
                        ("NEXUS_META_APP_SECRET", "meta_app_secret"),
                        ("NEXUS_META_EVENT_DIGEST_KEY", "meta_digest_key"),
                        ("NEXUS_META_ACCESS_TOKEN", "meta_access_token")):
        checks[label] = not present(name) or (len(env[name].encode("utf-8")) >= 32 and
                         (name != "NEXUS_META_ACCESS_TOKEN" or not any(c.isspace() for c in env[name])))
    if present("NEXUS_META_CLINIC_PHONE_IDS_JSON"):
        try:
            routes = json.loads(env["NEXUS_META_CLINIC_PHONE_IDS_JSON"], object_pairs_hook=_unique_object)
            checks["meta_clinic_route"] = routes == {env.get("NEXUS_META_TEST_CLINIC_ID"): _TEST_PHONE}
        except Exception:
            checks["meta_clinic_route"] = False
    for name, label, expression in (
        ("NEXUS_META_ALLOWED_TEST_SENDER", "meta_owner_format", r"[0-9]{5,20}"),
        ("NEXUS_META_GRAPH_VERSION", "meta_graph_version", r"v[0-9]{1,2}\.[0-9]{1,2}"),
    ):
        checks[label] = not present(name) or bool(re.fullmatch(expression, env[name]))
    missing = sorted({name for name in required if not present(name)})
    checks["required_settings"] = not missing
    return {"ok": all(value is True for value in checks.values()), "checks": checks,
            "missing_settings": missing, "blocked_flags": blocked_flags,
            "supervisor_enabled": supervisor, "oauth_enabled": oauth,
            "meta_enabled": meta, "operational_readiness_proven": False,
            "network_attempted": False, "database_attempted": False}
