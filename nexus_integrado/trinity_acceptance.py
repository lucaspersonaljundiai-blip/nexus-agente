"""Trinity's offline evidence inventory for NEXUS pilot acceptance.

This module checks *metadata*, not truth, signatures, provider state, or clinical
readiness. In particular, a provider claim is NEVER automatically approved.
No network access, credentials, patient data, or production operations.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit


REPOSITORY = "lucaspersonaljundiai-blip/nexus-agente"
GATES = {
    1: "WhatsApp inbound recebido e correlacionado",
    2: "Intenção e briefing mínimo",
    3: "Disponibilidade da agenda de teste",
    4: "Oferta e escolha de horário",
    5: "Confirmação explícita e revalidação",
    6: "Evento único no calendário de teste",
    7: "Resumo ao profissional fictício",
    8: "Remarcação e cancelamento",
    9: "Recuperação segura de falhas",
    10: "Segurança e autorização do piloto",
}
ENVIRONMENTS = frozenset({"offline_mock", "provider_sandbox"})
RESULTS = frozenset({"passed", "failed", "not_run"})
SHA_RE = re.compile(r"[0-9a-fA-F]{40}\Z")
MAX_RECORDS = 100
MAX_DOCUMENT_BYTES = 1_000_000


class EvidenceContractError(ValueError):
    """Invalid metadata: never interpret an invalid file as approved evidence."""


def _is_sha(value: object) -> bool:
    return type(value) is str and bool(SHA_RE.fullmatch(value))


def _is_repo_url(value: object, commit: str | None = None) -> bool:
    if not isinstance(value, str) or not value or len(value) > 500:
        return False
    # urlsplit silently strips tabs/newlines and leading C0/space. Validate
    # original input before parsing so the cited link is never normalized
    # from ambiguous raw text (including backslashes and DEL).
    if any(char.isspace() or char == "\\" or ord(char) < 0x20 or ord(char) == 0x7f
           or unicodedata.category(char) in ("Cc", "Cf", "Cs") for char in value):
        return False
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.netloc != "github.com"
                or parsed.query or parsed.fragment or parsed.username
                or parsed.password or parsed.port is not None):
            return False
        # Reject malformed %-escapes instead of interpreting an ambiguous
        # path as a clean evidence link. Strict UTF-8 decoding also rejects
        # byte sequences that unquote would silently replace with U+FFFD.
        if re.search(r"%(?![0-9A-Fa-f]{2})", parsed.path):
            return False
        decoded = unquote(parsed.path, errors="strict")
        # Percent-encoded controls and backslashes must not bypass the
        # checks on the original URL text. Keep %20 legal in blob filenames.
        if any((char.isspace() and char != " ") or char == "\\"
               or ord(char) < 0x20 or ord(char) == 0x7f
               or unicodedata.category(char) in ("Cc", "Cf", "Cs") for char in decoded):
            return False
        prefix = f"/{REPOSITORY}/"
        if not decoded.startswith(prefix) or decoded == prefix:
            return False
        suffix = decoded[len(prefix):].split("/")
        # A commit permalink is /commit/<ref>; a blob link must identify an
        # actual file path under /blob/<ref>/. Do not misclassify incomplete or
        # overlong routes as structurally valid evidence links.
        if suffix[0] == "commit" and len(suffix) != 2:
            return False
        if suffix[0] == "blob" and len(suffix) < 3:
            return False
        # A Git ref cannot contain whitespace. Decode before checking, but
        # allow percent-encoded spaces in the *file path* of a blob URL.
        # Otherwise commit/%20 or blob/main%20bad/file is counted as evidence.
        if suffix[0] in ("commit", "blob"):
            ref = suffix[1]
            # A ref cannot contain revision operators, glob punctuation,
            # reflog notation, parent traversal or .lock components.
            # This is syntax hygiene only; existence is NOT verified.
            if (any(ch.isspace() or ch in "~^:?*[" for ch in ref)
                    or ".." in ref or "@{" in ref
                    or ref.startswith(".") or ref.endswith(".")
                    or ref.endswith(".lock")):
                return False
        if (suffix[0] in ("commit", "blob") and _is_sha(suffix[1])
                and suffix[1].lower() != (commit or "").lower()):
            return False
        return all(part not in ("", ".", "..") for part in decoded.split("/")[1:])
    except ValueError:
        return False



def _evidence_url_identity(validated_url: str) -> tuple[str, ...]:
    """Canonical path for duplicate detection, never evidence verification.

    The caller already checked that this is a clean HTTPS URL in our repo,
    without queries or fragments. Percent-encoded path spellings can denote
    the same evidence. Git commit hex in commit/blob refs is case-insensitive,
    while file paths remain case-sensitive.
    """
    path = unquote(urlsplit(validated_url).path, errors="strict")
    parts = path.split("/")
    if len(parts) > 4 and parts[3] in ("commit", "blob") and _is_sha(parts[4]):
        parts[4] = parts[4].lower()
    return tuple(parts)


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Fail closed on ambiguous JSON, including keys with Unicode escapes.

    Never include the offending key or value in errors: manifests may contain
    sensitive data despite the contract's restricted fields.
    """
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise EvidenceContractError("duplicate JSON object key")
        fields[key] = value
    return fields


def evaluate(manifest: object) -> dict:
    """Classify claims for human review. Does NOT verify or approve any gate.

    Expected input: {schema_version: 1, base_commit: sha40, records: [...]}.
    Each record has gate (1..10), environment (offline_mock or
    provider_sandbox), result (passed, failed, not_run), commit (sha40),
    and evidence_url (same-repo HTTPS GitHub link) except for not_run.
    Records cannot contain patient names, message text or credentials.
    """
    if type(manifest) is not dict or set(manifest) != {"schema_version", "base_commit", "records"}:
        raise EvidenceContractError("expected precisely schema_version, base_commit and records")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise EvidenceContractError("unsupported schema_version")
    if not _is_sha(manifest["base_commit"]):
        raise EvidenceContractError("base_commit must be a full Git SHA")
    records = manifest["records"]
    if type(records) is not list or len(records) > MAX_RECORDS:
        raise EvidenceContractError("records must be a bounded list")

    by_gate: dict[int, list[dict]] = {gate: [] for gate in GATES}
    seen = set()
    for record in records:
        if type(record) is not dict:
            raise EvidenceContractError("each record must be an object")
        is_not_run = record.get("result") == "not_run"
        expected = {"gate", "environment", "result", "commit"}
        if not is_not_run:
            expected.add("evidence_url")
        if set(record) != expected:
            raise EvidenceContractError("record fields do not match the evidence contract")
        gate = record["gate"]
        if type(gate) is not int or gate not in GATES:
            raise EvidenceContractError("gate must be a number from 1 to 10")
        if type(record["environment"]) is not str or record["environment"] not in ENVIRONMENTS:
            raise EvidenceContractError("unknown evidence environment")
        if type(record["result"]) is not str or record["result"] not in RESULTS:
            raise EvidenceContractError("unknown execution result")
        if not _is_sha(record["commit"]):
            raise EvidenceContractError("record commit must be a full Git SHA")
        if not is_not_run and not _is_repo_url(record["evidence_url"], record["commit"]):
            raise EvidenceContractError("evidence_url must be a clean, consistent link inside the NEXUS repository")
        # Full Git SHAs are hexadecimal and case-insensitive. Normalize only
        # the deduplication identity so spelling changes cannot add evidence.
        fingerprint = (gate, record["environment"], record["result"],
                       record["commit"].lower(),
                       None if is_not_run else _evidence_url_identity(record["evidence_url"]))
        if fingerprint in seen:
            raise EvidenceContractError("duplicate evidence record")
        seen.add(fingerprint)
        by_gate[gate].append(record)

    output = []
    for gate, title in GATES.items():
        claims = by_gate[gate]
        if any(c["result"] == "failed" for c in claims):
            status = "failure_reported"
        elif any(c["result"] == "passed" and c["environment"] == "provider_sandbox"
                 for c in claims):
            status = "provider_claim_needs_independent_review"
        elif any(c["result"] == "passed" for c in claims):
            status = "local_only"
        elif claims:
            status = "not_executed"
        else:
            status = "no_evidence"
        output.append({"gate": gate, "title": title, "documentary_status": status,
                       "evidence_records": len(claims)})

    counts = Counter(g["documentary_status"] for g in output)
    return {
        "schema_version": 1,
        "base_commit": manifest["base_commit"].lower(),
        "repository": REPOSITORY,
        "gates": output,
        "documentary_counts": dict(sorted(counts.items())),
        "automatic_approval_performed": False,
        "human_review_and_external_correlation_required": True,
        "notice": ("This inventory validates record shape only. URLs, commits, "
                   "provider identity and test outputs were not independently checked."),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inventário documental Trinity (não concede aceite E2E)")
    parser.add_argument("manifest", type=Path, help="JSON de evidências sintéticas/sanitizadas")
    args = parser.parse_args(argv)
    try:
        if args.manifest.stat().st_size > MAX_DOCUMENT_BYTES:
            raise EvidenceContractError("manifest exceeds size limit")
        data = json.loads(args.manifest.read_text(encoding="utf-8"),
                          object_pairs_hook=_reject_duplicate_json_keys)
        report = evaluate(data)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        # Never echo patient/source content or file paths from an invalid record.
        message = str(exc) if isinstance(exc, EvidenceContractError) else "unable to read valid JSON"
        print(f"INVALID EVIDENCE MANIFEST: {message}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
