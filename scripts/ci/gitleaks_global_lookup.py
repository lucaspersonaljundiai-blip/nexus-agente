"""Read-only global object comparison for remaining historical Gitleaks findings.

Run inside a complete Git clone with the private scanner JSON. No raw finding,
hash candidate, filename or fingerprint is emitted. Membership in a Git object
index is supporting evidence, never approval or an automatic suppression.
"""
import collections
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HEX = re.compile(rb"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])|(?<![0-9a-fA-F])[0-9a-fA-F]{40}(?![0-9a-fA-F])")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")


def source_candidate(item):
    commit, path, rule = (item.get(k) for k in ("Commit", "File", "RuleID"))
    first, last = item.get("StartLine"), item.get("EndLine")
    if (rule != "generic-api-key" or not isinstance(commit, str)
            or not COMMIT.fullmatch(commit) or not isinstance(path, str)
            or not path or path.startswith("/") or "\x00" in path
            or type(first) is not int or type(last) is not int
            or not 1 <= first <= last <= first + 100):
        return None, "other"
    if item.get("Fingerprint") != f"{commit}:{path}:{rule}:{first}":
        return None, "other"
    try:
        raw = subprocess.run(
            ["git", "cat-file", "blob", f"{commit}:{path}"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None, "unavailable"
    lines = raw.split(b"\n")
    if last > len(lines):
        return None, "unavailable"
    region = b"\n".join(lines[first - 1:last])
    candidates = set(HEX.findall(region))
    secret = item.get("Secret")
    if isinstance(secret, str):
        encoded = secret.encode("utf-8")
        if HEX.fullmatch(encoded) and encoded in candidates:
            return encoded.lower(), "scanner_secret"
        if secret and secret.upper() not in ("REDACTED", "[REDACTED]", "<REDACTED>") and set(secret) != {"*"}:
            # A non-hex scanner match is not a checksum just because a hash
            # happens to occur somewhere else on the same source line.
            return None, "other"
    if len(candidates) == 1:
        return next(iter(candidates)).lower(), "source_only"
    return None, "ambiguous" if candidates else "other"


def lookup(wanted):
    found = set()
    if not wanted:
        return found, 0, {}
    # Enumerate reachable objects once, then hash each distinct blob's raw
    # bytes at most once. No text decoding or newline conversion.
    with tempfile.TemporaryFile() as objects, tempfile.TemporaryFile() as typed, tempfile.TemporaryFile() as blobs:
        subprocess.run(
            ["git", "rev-list", "--objects", "--all", "--no-object-names"],
            stdout=objects, stderr=subprocess.DEVNULL, check=True,
        )
        objects.seek(0)
        subprocess.run(
            ["git", "cat-file", "--batch-check=%(objectname) %(objecttype)"],
            stdin=objects, stdout=typed, stderr=subprocess.DEVNULL, check=True,
        )
        typed.seek(0)
        total = 0
        other_git_objects = {}
        for line in typed:
            parts = line.split()
            if len(parts) != 2 or parts[1] not in (b"blob", b"commit", b"tree", b"tag"):
                raise ValueError("incomplete object index")
            oid, kind = parts
            if not re.fullmatch(rb"[0-9a-f]{40}", oid):
                raise ValueError("unexpected object id")
            if kind != b"blob" and oid in wanted:
                other_git_objects[oid] = kind.decode("ascii")
            if kind == b"blob":
                total += 1
                if oid in wanted:
                    found.add(oid)
                blobs.write(oid + b"\n")
        if total == 0:
            raise ValueError("empty blob index")
        if not any(len(x) == 64 for x in wanted):
            return found, total, other_git_objects
        blobs.seek(0)
        with subprocess.Popen(
            ["git", "cat-file", "--batch"],
            stdin=blobs, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as proc:
            stream = proc.stdout
            for _ in range(total):
                head = stream.readline().split()
                if len(head) != 3 or head[1] != b"blob":
                    raise ValueError("incomplete blob stream")
                remaining = int(head[2])
                if remaining < 0:
                    raise ValueError("invalid blob size")
                digest = hashlib.sha256()
                while remaining:
                    part = stream.read(min(remaining, 1024 * 1024))
                    if not part:
                        raise ValueError("short blob")
                    digest.update(part)
                    remaining -= len(part)
                if stream.read(1) != b"\n":
                    raise ValueError("invalid blob delimiter")
                value = digest.hexdigest().encode("ascii")
                if value in wanted:
                    found.add(value)
            if stream.read(1) or proc.wait() != 0:
                raise ValueError("unexpected blob stream")
    return found, total, other_git_objects


def main(path):
    records = json.loads(Path(path).read_bytes())
    if records is None:
        records = []
    if not isinstance(records, list) or any(not isinstance(x, dict) for x in records):
        raise ValueError("invalid report")
    groups = collections.defaultdict(list)
    for item in records:
        fp = item.get("Fingerprint")
        if not isinstance(fp, str) or not fp:
            raise ValueError("invalid fingerprint")
        groups[fp].append(source_candidate(item))
    wanted = {v for items in groups.values() for v, _ in items if v is not None}
    found, indexed, other_git_objects = lookup(wanted)
    formats = collections.Counter()
    evidence = collections.Counter()
    additional = collections.Counter()
    for items in groups.values():
        values = {v for v, _ in items if v is not None}
        if any(v is None for v, _ in items) or len({len(v) for v in values}) != 1:
            formats["other_or_ambiguous"] += 1
            evidence["unresolved"] += 1
            continue
        size = len(next(iter(values)))
        formats[str(size) + "_hex"] += 1
        if values <= found:
            evidence["global_match_exact" if all(k == "scanner_secret" for _, k in items)
                     else "global_match_source_candidate"] += 1
        else:
            evidence["unresolved"] += 1
            # Object identity is not evidence of how the identifier is used.
            # Report only fixed categories; never disclose object IDs or paths.
            missing = values - found
            if missing and missing <= other_git_objects.keys():
                kinds = {other_git_objects[v] for v in missing}
                additional["non_blob_git_" + (next(iter(kinds)) if len(kinds) == 1 else "mixed")] += 1
            else:
                additional["no_complete_git_object_match"] += 1
    print("GITLEAKS_GLOBAL_LOOKUP " + json.dumps({
        "historical_records": len(records), "distinct_fingerprints": len(groups),
        "reachable_blobs": indexed, "formats": dict(formats),
        "lookup_evidence_not_approval": dict(evidence),
        "unresolved_additional_object_evidence_not_approval": dict(additional),
    }, sort_keys=True))


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("expected report")
        main(sys.argv[1])
    except Exception:
        print("GITLEAKS_GLOBAL_LOOKUP_INCOMPLETE")
        sys.exit(2)
