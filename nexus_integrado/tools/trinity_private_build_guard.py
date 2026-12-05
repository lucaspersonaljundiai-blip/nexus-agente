"""Offline, non-authorizing preflight for the private NEXUS test-service build.

Read a bounded JSON snapshot on stdin; never query Render, execute build
commands, or print command values (which might include one-time identifiers).
A matching snapshot is NOT permission to deploy or resume a paused pilot.
"""
from __future__ import annotations

import json
import re
import sys

_MAX_INPUT = 16384
_MAX_COMMAND = 8192
_FIELDS = frozenset({"expected_build_command", "effective_build_command",
                     "expected_auto_deploy", "effective_auto_deploy"})
_TEMPORARY_AUTH = re.compile(r"authorize_private_pilot_browser(?:\.py)?")
# Literal reviewed baseline for the one private test service. Any future build
# change must be re-reviewed; a matching dynamic shell command is not safe.
_APPROVED_BUILD_COMMAND = (
    "pip install -r nexus_integrado/requirements-hosted-demo.txt "
    "&& python scripts/activate_private_pilot_role.py"
)


class InvalidSnapshot(ValueError):
    """Invalid or ambiguous input; no source data should enter messages."""


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    parsed: dict[str, object] = {}
    for key, value in pairs:
        if key in parsed:
            raise InvalidSnapshot()
        parsed[key] = value
    return parsed


def evaluate(snapshot: object) -> dict[str, object]:
    if type(snapshot) is not dict or set(snapshot) != _FIELDS:
        raise InvalidSnapshot()
    expected = snapshot["expected_build_command"]
    effective = snapshot["effective_build_command"]
    if any(type(cmd) is not str or not cmd.strip() or len(cmd) > _MAX_COMMAND
           for cmd in (expected, effective)):
        raise InvalidSnapshot()
    if (snapshot["expected_auto_deploy"] != "off"
            or type(snapshot["expected_auto_deploy"]) is not str
            or type(snapshot["effective_auto_deploy"]) is not str
            or snapshot["effective_auto_deploy"] not in ("off", "on")):
        raise InvalidSnapshot()

    commands_match = expected == effective
    auto_deploy_off = snapshot["effective_auto_deploy"] == "off"
    # Reject literal shell-quoted/escaped spellings of the temporary helper too.
    # This is deliberately conservative, not a full shell interpreter.
    temporary_authorization = any(_TEMPORARY_AUTH.search(
        cmd.replace("'", "").replace('"', "").replace("\\", ""))
        for cmd in (expected, effective))
    approved_build_command = (expected == _APPROVED_BUILD_COMMAND
                              and effective == _APPROVED_BUILD_COMMAND)
    divergent = (not commands_match or not auto_deploy_off
                 or temporary_authorization or not approved_build_command)
    return {
        "schema_version": 1,
        "status": "configuration_drift" if divergent else "configuration_consistent",
        "commands_match_exactly": commands_match,
        "approved_private_build_command": approved_build_command,
        "effective_auto_deploy_off": auto_deploy_off,
        "temporary_browser_authorization_detected": temporary_authorization,
        "block_build_or_sync_recommended": divergent,
        "build_or_sync_authorized": False,
        "manual_review_and_separate_authorization_required": True,
        "notice": "Static comparison only; does not contact Render or authorize pilot resumption.",
    }


def main() -> int:
    try:
        raw = sys.stdin.read(_MAX_INPUT + 1)
        if len(raw.encode("utf-8")) > _MAX_INPUT:
            raise InvalidSnapshot()
        data = json.loads(raw, object_pairs_hook=_unique_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(InvalidSnapshot()))
        result = evaluate(data)
    except (InvalidSnapshot, UnicodeError, ValueError, RecursionError, TypeError):
        print('{"error":"invalid_snapshot","build_or_sync_authorized":false}')
        return 2
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 1 if result["block_build_or_sync_recommended"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
