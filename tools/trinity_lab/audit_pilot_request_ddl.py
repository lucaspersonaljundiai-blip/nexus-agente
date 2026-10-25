"""Static, fail-closed witness of request-time DDL in the fictional pilot.

Never imports application code or queries a database; never proves E2E readiness.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re

FILES = {
    "engine": "nexus_integrado/nexus_adaptacao/family_pilot_pg.py",
    "window": "nexus_integrado/nexus_adaptacao/family_pilot_window.py",
    "receipts": "nexus_integrado/nexus_adaptacao/family_pilot_receipts.py",
}
DDL = re.compile(r"^\s*(CREATE|ALTER|DROP|TRUNCATE)\b", re.I)


def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def function(tree, name):
    found = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == name]
    if len(found) != 1:
        raise ValueError("Unresolved function: " + name)
    return found[0]


def constants(tree):
    result = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            try:
                result[n.targets[0].id] = ast.literal_eval(n.value)
            except (ValueError, TypeError, SyntaxError, RecursionError, MemoryError):
                pass
    return result


def sql(fn, consts):
    loops = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.For) and isinstance(n.target, ast.Name) and isinstance(n.iter, ast.Name):
            loops[n.target.id] = consts.get(n.iter.id)
    ddl, unknown = 0, 0
    for n in ast.walk(fn):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "execute" and n.args):
            continue
        arg = n.args[0]
        val = arg.value if isinstance(arg, ast.Constant) else (
            consts.get(arg.id, loops.get(arg.id)) if isinstance(arg, ast.Name) else None)
        values = [val] if isinstance(val, str) else val
        if not isinstance(values, (tuple, list)) or not all(isinstance(v, str) for v in values):
            unknown += 1
        else:
            ddl += sum(bool(DDL.match(v)) for v in values)
    return ddl, unknown


def audit(sources, shas):
    trees = {}
    for name in FILES:
        if not re.fullmatch(r"[0-9a-f]{40}", shas[name]) or blob(sources[name]) != shas[name]:
            raise ValueError("Git blob mismatch: " + name)
        trees[name] = ast.parse(sources[name].decode("utf-8"), filename=FILES[name])
    eng, win, rec = (trees[k] for k in ("engine", "window", "receipts"))
    ingest = function(eng, "ingest_pilot_message")
    bootstrap = function(win, "bootstrap")
    install = function(rec, "install_schema")
    direct, u1 = sql(ingest, constants(eng))
    wcount, u2 = sql(bootstrap, constants(win))
    rcount, u3 = sql(install, constants(rec))
    called = {n.func.id for n in ast.walk(ingest)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    imported = {(n.module, a.name) for n in ast.walk(ingest)
                if isinstance(n, ast.ImportFrom) for a in n.names}
    unknown = u1 + u2 + u3
    for fn, mod in (("bootstrap", "family_pilot_window"),
                    ("install_schema", "family_pilot_receipts")):
        if fn in called and (mod, fn) not in imported:
            unknown += 1
    breakdown = {
        "direct": direct,
        "window_bootstrap": wcount if ("family_pilot_window", "bootstrap") in imported and "bootstrap" in called else 0,
        "receipts_install": rcount if ("family_pilot_receipts", "install_schema") in imported and "install_schema" in called else 0,
    }
    phase = function(win, "phase")
    phase_bootstraps = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                           and n.func.id == "bootstrap" for n in ast.walk(phase))
    phase_reached = "phase" in called and ("family_pilot_window", "phase") in imported
    if "_patient_turn" in called:
        patient = function(eng, "_patient_turn")
        patient_called = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                             and n.func.id == "phase" for n in ast.walk(patient))
        patient_import = any(isinstance(n, ast.ImportFrom) and n.module == "family_pilot_window"
                             and any(a.name == "phase" for a in n.names) for n in ast.walk(patient))
        phase_reached |= patient_called and patient_import
        if patient_called and not patient_import:
            unknown += 1
    if "phase" in called and ("family_pilot_window", "phase") not in imported:
        unknown += 1
    downstream = wcount if phase_reached and phase_bootstraps else 0
    total = sum(breakdown.values())
    state = "DDL_IN_REQUEST" if total or downstream else ("INDETERMINATE" if unknown else "CHECKED_PATHS_CLEAN")
    return {"state": state, "direct_request_ddl_sites": total,
            "breakdown": breakdown, "downstream_phase_ddl_sites": downstream,
            "unresolved": unknown, "blobs": {k: shas[k] for k in FILES},
            "runtime_or_e2e_proven": False,
            "scope": "limited AST paths: ingest, bootstrap, install_schema, ingest/patient_turn->phase"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-root", required=True, type=Path)
    for name in FILES:
        p.add_argument("--sha-" + name, required=True)
    args = p.parse_args(argv)
    try:
        sources = {k: (args.source_root / v).read_bytes() for k, v in FILES.items()}
        report = audit(sources, {k: getattr(args, "sha_" + k) for k in FILES})
    except (OSError, ValueError, UnicodeError, SyntaxError, KeyError):
        report = {"state": "BLOCKED", "runtime_or_e2e_proven": False}
    print(json.dumps(report, sort_keys=True))
    return {"CHECKED_PATHS_CLEAN": 0, "DDL_IN_REQUEST": 2,
            "INDETERMINATE": 3, "BLOCKED": 3}[report["state"]]


if __name__ == "__main__":
    raise SystemExit(main())
