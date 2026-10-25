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


# Bounded syntactic alternatives only: no eval, variable values, or runtime branches.
# Every branch is considered, so a hidden DDL alternative cannot be ignored.
def static_sql_variants(node, consts, loops, depth=0):
    if depth > 12:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return (node.value,)
    if isinstance(node, ast.Name):
        value = consts.get(node.id, loops.get(node.id))
        if isinstance(value, str):
            return (value,)
        if isinstance(value, (tuple, list)) and 0 < len(value) <= 16 and all(
                isinstance(v, str) for v in value):
            return tuple(value)
        return None
    if isinstance(node, ast.IfExp):
        body = static_sql_variants(node.body, consts, loops, depth + 1)
        other = static_sql_variants(node.orelse, consts, loops, depth + 1)
        if body is None or other is None or len(body) + len(other) > 16:
            return None
        return body + other
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = static_sql_variants(node.left, consts, loops, depth + 1)
        right = static_sql_variants(node.right, consts, loops, depth + 1)
        if left is None or right is None or len(left) * len(right) > 16:
            return None
        combined = tuple(a + b for a in left for b in right)
        return combined if all(len(v) <= 16384 for v in combined) else None
    return None


def sql(fn, consts):
    loops = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.For) and isinstance(n.target, ast.Name) and isinstance(n.iter, ast.Name):
            loops[n.target.id] = consts.get(n.iter.id)
    ddl, unknown = 0, 0
    for n in ast.walk(fn):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
            continue
        # These sinks can execute SQL but need a different semantic analysis.
        # Never certify a clean request by silently skipping them.
        if n.func.attr in ("executemany", "executescript"):
            unknown += 1
            continue
        if n.func.attr != "execute":
            continue
        if not n.args:
            unknown += 1
            continue
        arg = n.args[0]
        values = static_sql_variants(arg, consts, loops)
        if values is None:
            unknown += 1
            continue
        # A semicolon, SQL comment or NUL may conceal later statements. This
        # limited witness must not classify such text as a clean request.
        if any(any(mark in v for mark in (";", "--", "/*", "*/", "\x00"))
               for v in values):
            unknown += 1
        # A loop over a literal schema tuple executes multiple statements;
        # conditional alternatives are possible SQL texts at one call site.
        if isinstance(arg, ast.Name) and isinstance(loops.get(arg.id), (tuple, list)):
            ddl += sum(bool(DDL.match(v)) for v in values)
        else:
            ddl += int(any(DDL.match(v) for v in values))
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
    def calls(fn):
        return {n.func.id for n in ast.walk(fn)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}

    def binds(fn):
        return {(n.module, a.name, a.asname or a.name)
                for n in ast.walk(fn) if isinstance(n, ast.ImportFrom)
                for a in n.names}

    called, imported = calls(ingest), binds(ingest)

    def reaches(bound, called_names, module, name):
        return any(m == module and f == name and alias in called_names
                   for m, f, alias in bound)

    unknown = u1 + u2 + u3
    for fn, mod in (("bootstrap", "family_pilot_window"),
                    ("install_schema", "family_pilot_receipts")):
        if fn in called and not reaches(imported, called, mod, fn):
            unknown += 1
    bootstrap_reached = reaches(imported, called, "family_pilot_window", "bootstrap")
    install_reached = reaches(imported, called, "family_pilot_receipts", "install_schema")
    breakdown = {
        "direct": direct,
        "window_bootstrap": wcount if bootstrap_reached else 0,
        "receipts_install": rcount if install_reached else 0,
    }
    phase = function(win, "phase")
    # The old scanner followed phase->bootstrap, but skipped SQL in phase itself.
    # Report direct and transitively reached DDL separately, without double-counting.
    phase_direct, phase_unknown = sql(phase, constants(win))
    phase_bootstraps = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                           and n.func.id == "bootstrap" for n in ast.walk(phase))
    phase_reached = reaches(imported, called, "family_pilot_window", "phase")
    if "_patient_turn" in called:
        patient = function(eng, "_patient_turn")
        patient_called, patient_imports = calls(patient), binds(patient)
        phase_reached |= reaches(patient_imports, patient_called, "family_pilot_window", "phase")
        if "phase" in patient_called and not reaches(patient_imports, patient_called,
                                                      "family_pilot_window", "phase"):
            unknown += 1
    if "phase" in called and not reaches(imported, called, "family_pilot_window", "phase"):
        unknown += 1
    if phase_reached:
        unknown += phase_unknown
    downstream = (phase_direct + (wcount if phase_bootstraps else 0)) if phase_reached else 0
    total = sum(breakdown.values())
    state = "DDL_IN_REQUEST" if total or downstream else ("INDETERMINATE" if unknown else "CHECKED_PATHS_CLEAN")
    return {"state": state, "direct_request_ddl_sites": total,
            "breakdown": breakdown, "downstream_phase_ddl_sites": downstream,
            "phase_direct_ddl_sites": phase_direct if phase_reached else 0,
            "unresolved": unknown, "blobs": {k: shas[k] for k in FILES},
            "runtime_or_e2e_proven": False,
            "scope": "limited AST paths: ingest, bootstrap, install_schema, ingest/patient_turn->phase; unsupported SQL sinks indeterminate"}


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
