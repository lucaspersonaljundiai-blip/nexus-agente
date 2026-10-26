"""Offline, fail-closed QA of *assisted* NEXUS GitHub contact evidence.

Input is a curated JSON array of issue-comment snapshots. No network, token,
executor, or storage writes. A PASS certifies only the document-level exchange.
"""

import json
import re
import sys
from collections import Counter

ISSUE_URL = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/134"
REQUEST_TYPES = {"TESTE_ASSISTIDO", "CONTATO_ASSISTIDO"}
ACK_TYPES = {"ACK_ASSISTIDO", "ACK_RECEBIDO_ASSISTIDO"}
DIRECTIONS = {("Skynet", "Analista"), ("Analista", "Skynet")}
FIELDS = {"origem", "destinatário", "tipo", "correlation_id", "mensagem_original", "status"}
CORRELATION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{8,160}$")
COMMENT_LINK = re.compile(re.escape(ISSUE_URL) + r"#issuecomment-([1-9][0-9]*)\Z")
# Strict, affirmative ACK header variants observed in #134. Never treat a bare
# substring (e.g. "NAO RECEBIDO") or a mention in explanatory prose as receipt.
ACK_RECEIVED_HEADER = re.compile(
    r"(?i)(?:(?:SKYNET|ANALISTA)\s*\|\s*)?ACK(?:\s+ASSISTIDO)?\s*[—-]\s*RECEBIDO\s*\Z"
)
# A request must not masquerade as any ACK (positive or negative) in its
# leading header while declaring tipo: TESTE_ASSISTIDO/CONTATO_ASSISTIDO.
ACK_CLAIM_PREFIX = re.compile(r"(?i)\A(?:#{1,6}[ \t]+)?(?:(?:SKYNET|ANALISTA)\s*\|\s*)?ACK\b")
# A structured positive status cannot override an explicit negative receipt
# heading that omits the literal "ACK" (e.g. "NÃO RECEBIDO").
NEGATED_RECEIPT_HEADER = re.compile(
    r"(?i)\A(?:#{1,6}[ \t]+)?(?:(?:SKYNET|ANALISTA)\s*\|\s*)?(?:NÃO|NAO)\s+RECEBIDO\b"
)


def _fields(body):
    if not isinstance(body, str):
        raise ValueError("body não é texto")
    result = {}
    for line in body.splitlines():
        match = re.fullmatch(r"([A-Za-z_áéíóúãõçÁÉÍÓÚÃÕÇ]+):\s*(.*?)\s*", line)
        if match and match.group(1).lower() in FIELDS:
            name = match.group(1).lower()
            if name in result:
                raise ValueError("campo duplicado: " + name)
            result[name] = match.group(2)
    return result


def _url_of(comment):
    url = comment.get("url", "")
    if not isinstance(url, str):
        raise ValueError("URL não textual")
    match = COMMENT_LINK.fullmatch(url)
    if not match:
        raise ValueError("URL fora da issue #134 ou não canônica")
    if str(comment.get("id", "")) != match.group(1):
        raise ValueError("ID não coincide com fragmento da URL")
    return url


def _first_meaningful_line(body):
    # Leading blank lines do not neutralize a declared ACK or its actor.
    return next((line.strip() for line in body.splitlines() if line.strip()), "")


def _ack_actor(body, fields):
    # A signed-looking header is still self-declared, and must not contradict
    # the structured `origem`. Do not prefer one unsupported identity claim.
    first = _first_meaningful_line(body)
    match = re.fullmatch(r"(?i)(SKYNET|ANALISTA)\s*\|\s*ACK\b.*", first)
    header_actor = match.group(1).capitalize() if match else None
    structured_actor = fields.get("origem")
    if header_actor and structured_actor and header_actor != structured_actor:
        return None  # fail closed during request↔ACK correlation
    return structured_actor or header_actor


def inspect_comments(comments):
    """Return a conservative evidence verdict without certifying autonomy.

    Comment format: {id, url, body, user: {login}}. This audits exactly
    two directed assisted request/ACK pairs, not a general GitHub queue.
    """
    errors, parsed, logins = [], [], []
    if not isinstance(comments, list) or not comments:
        errors.append("snapshot vazio ou inválido")
        comments = []
    identifiers = set()
    for index, comment in enumerate(comments):
        try:
            if not isinstance(comment, dict):
                raise ValueError("comentário inválido")
            url = _url_of(comment)
            if url in identifiers:
                raise ValueError("comentário duplicado")
            identifiers.add(url)
            actor = comment.get("user") or {}
            login = actor.get("login") if isinstance(actor, dict) else None
            if not isinstance(login, str) or not login.strip():
                raise ValueError("autor GitHub ausente")
            logins.append(login)
            body = comment.get("body", "")
            fields = _fields(body)
            corr = fields.get("correlation_id", "")
            if not CORRELATION.fullmatch(corr):
                raise ValueError("correlation_id inválido/ausente")
            kind = fields.get("tipo", "")
            if kind in REQUEST_TYPES:
                first_meaningful_line = _first_meaningful_line(body)
                if ACK_CLAIM_PREFIX.match(first_meaningful_line):
                    raise ValueError("tipo de solicitação contradiz cabeçalho de ACK")
                if (fields.get("origem"), fields.get("destinatário")) not in DIRECTIONS:
                    raise ValueError("direção da solicitação inválida")
                role = "request"
            elif kind in ACK_TYPES or ACK_RECEIVED_HEADER.fullmatch(_first_meaningful_line(body)):
                if kind and kind not in ACK_TYPES:
                    raise ValueError("tipo de ACK conflitante")
                first_line = _first_meaningful_line(body)
                if NEGATED_RECEIPT_HEADER.match(first_line):
                    raise ValueError("cabeçalho declara NÃO RECEBIDO")
                # If an ACK-like header exists, it must be *affirmative*; a
                # contradictory status field must never be silently ignored.
                if "ACK" in first_line.upper() and not ACK_RECEIVED_HEADER.fullmatch(first_line):
                    raise ValueError("cabeçalho de ACK ausente/negado/ambíguo")
                if "status" in fields and fields["status"] != "RECEBIDO":
                    raise ValueError("status de ACK não é RECEBIDO")
                if not (ACK_RECEIVED_HEADER.fullmatch(first_line) or fields.get("status") == "RECEBIDO"):
                    raise ValueError("ACK sem confirmação afirmativa estruturada")
                role = "ack"
            else:
                raise ValueError("tipo não é contato assistido/ACK")
            parsed.append({"url": url, "body": body, "fields": fields, "role": role, "login": login})
        except (TypeError, ValueError, KeyError) as exc:
            errors.append(f"comentário[{index}]: {exc}")

    requests = [entry for entry in parsed if entry["role"] == "request"]
    acknowledgments = [entry for entry in parsed if entry["role"] == "ack"]
    seen_correlation = Counter(entry["fields"]["correlation_id"] for entry in requests)
    if any(n != 1 for n in seen_correlation.values()):
        errors.append("correlation_id reutilizado entre solicitações")
    actual_directions = Counter((entry["fields"]["origem"], entry["fields"]["destinatário"]) for entry in requests)
    if actual_directions != Counter({direction: 1 for direction in DIRECTIONS}):
        errors.append("exige exatamente uma solicitação em cada sentido")
    if len(requests) != 2 or len(acknowledgments) != 2:
        errors.append("exige exatamente duas solicitações e dois ACKs")

    used_acks, valid_pairs = set(), 0
    for req in requests:
        rf = req["fields"]
        target = req["url"]
        linked = [ack for ack in acknowledgments if ack["fields"].get("mensagem_original") == target]
        if len(linked) != 1:
            errors.append("ACK ausente/duplicado para " + target)
            continue
        ack = linked[0]
        used_acks.add(ack["url"])
        af = ack["fields"]
        if af["correlation_id"] != rf["correlation_id"]:
            errors.append("ACK com correlation_id divergente")
            continue
        if _ack_actor(ack["body"], af) != rf["destinatário"]:
            errors.append("autor autodeclarado do ACK não corresponde ao destinatário")
            continue
        if af.get("destinatário") and af["destinatário"] != rf["origem"]:
            errors.append("destinatário de retorno divergente")
            continue
        valid_pairs += 1
    if len(used_acks) != len(acknowledgments):
        errors.append("ACK sem solicitação original associada")

    return {
        "status": "PASS_CONTATO_ASSISTIDO" if not errors else "FALHA_EVIDENCIA_ASSISTIDA",
        "valid_pairs": valid_pairs,
        "expected_pairs": 2,
        "comments_seen": len(comments),
        "github_logins": sorted(set(logins)),
        "github_account_shared": len(set(logins)) == 1 if logins else None,
        "independent_chat_identities_proven": False,
        "automatic_invocation_proven": False,
        "executed_command_proven": False,
        "atomic_claim_proven": False,
        "worker_durable_ack_proven": False,
        "errors": errors,
    }


def main():
    try:
        result = inspect_comments(json.load(sys.stdin))
    except (ValueError, json.JSONDecodeError, TypeError) as exc:
        result = {"status": "FALHA_EVIDENCIA_ASSISTIDA", "errors": [str(exc)],
                  "automatic_invocation_proven": False}
    json.dump(result, sys.stdout, ensure_ascii=False, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if result["status"] == "PASS_CONTATO_ASSISTIDO" else 2


if __name__ == "__main__":
    sys.exit(main())
