"""Fail-closed, static QA for the NEXUS pilot's approved 300-second offer TTL.

This utility inspects pinned source bytes only. It never imports/executes the
application and never asserts delivery, PostgreSQL correctness, or E2E readiness.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path

APPROVED_TTL_SECONDS = 300


def git_blob_sha(data: bytes) -> str:
    payload = b"blob " + str(len(data)).encode("ascii") + b"\0" + data
    return hashlib.sha1(payload).hexdigest()


def _single_function(tree: ast.Module, name: str) -> ast.FunctionDef | None:
    found = [x for x in tree.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))
             and x.name == name]
    return found[0] if len(found) == 1 else None


def _kwonly_default(fn: ast.FunctionDef, name: str):
    for arg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults):
        if arg.arg == name:
            return default
    return None


def inspect_source(receiver: bytes, engine: bytes) -> dict:
    """Classify only explicit call-site wiring; do not mistake this for E2E proof."""
    try:
        inbound = ast.parse(receiver.decode("utf-8"))
        implementation = ast.parse(engine.decode("utf-8"))
    except (SyntaxError, UnicodeError) as exc:
        return {"status": "BLOCKED", "reason": "unparseable_source", "detail": type(exc).__name__}

    fn = _single_function(implementation, "ingest_pilot_message")
    if fn is None:
        return {"status": "BLOCKED", "reason": "missing_or_ambiguous_engine_entry"}
    if _kwonly_default(fn, "offer_ttl_seconds") is None:
        return {"status": "BLOCKED", "reason": "engine_ttl_contract_not_found"}

    calls = [x for x in ast.walk(inbound) if isinstance(x, ast.Call)
             and isinstance(x.func, ast.Name) and x.func.id == "ingest_pilot_message"]
    if not calls:
        return {"status": "BLOCKED", "reason": "receiver_call_not_found"}

    missing = []
    wrong = []
    dynamic = []
    for call in calls:
        named = [k for k in call.keywords if k.arg == "offer_ttl_seconds"]
        splat = any(k.arg is None for k in call.keywords)
        line = call.lineno
        if not named:
            (dynamic if splat else missing).append(line)
        elif len(named) != 1 or not isinstance(named[0].value, ast.Constant):
            dynamic.append(line)
        elif type(named[0].value.value) is not int or named[0].value.value != APPROVED_TTL_SECONDS:
            wrong.append(line)

    default = _kwonly_default(fn, "offer_ttl_seconds")
    default_is_none = isinstance(default, ast.Constant) and default.value is None
    summary = {"approved_ttl_seconds": APPROVED_TTL_SECONDS,
               "receiver_calls": len(calls), "missing_ttl_lines": missing,
               "wrong_literal_lines": wrong, "dynamic_lines": dynamic,
               "engine_default_is_none": default_is_none,
               "operational_e2e_proven": False}
    if wrong:
        return {**summary, "status": "BLOCKED", "reason": "wrong_explicit_ttl"}
    if missing and default_is_none:
        return {**summary, "status": "BLOCKED", "reason": "receiver_omits_ttl_engine_defaults_none"}
    if missing or dynamic or not default_is_none:
        return {**summary, "status": "NEEDS_RUNTIME_PROOF", "reason": "dynamic_or_defaulted_ttl"}
    return {**summary, "status": "SOURCE_300_WIRED", "reason": "all_calls_pass_literal_300"}


def audit(receiver: bytes, engine: bytes, receiver_blob: str, engine_blob: str) -> dict:
    actual_receiver = git_blob_sha(receiver)
    actual_engine = git_blob_sha(engine)
    if actual_receiver != receiver_blob or actual_engine != engine_blob:
        return {"status": "BLOCKED", "reason": "source_blob_mismatch",
                "receiver_sha_matches": actual_receiver == receiver_blob,
                "engine_sha_matches": actual_engine == engine_blob,
                "operational_e2e_proven": False}
    return {**inspect_source(receiver, engine),
            "receiver_blob": actual_receiver, "engine_blob": actual_engine}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receiver", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--receiver-blob", required=True)
    parser.add_argument("--engine-blob", required=True)
    args = parser.parse_args()
    result = audit(args.receiver.read_bytes(), args.engine.read_bytes(),
                   args.receiver_blob, args.engine_blob)
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    # 0 means static wiring present, NEVER deployment/E2E acceptance.
    return {"SOURCE_300_WIRED": 0, "NEEDS_RUNTIME_PROOF": 1}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
