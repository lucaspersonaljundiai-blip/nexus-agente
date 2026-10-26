"""Offline REST-shaped evidence gate for the ASSISTED #134 contact exchange.

Requires complete native GitHub issue-comment fields from a trusted, independent
fetch by comment ID. JSON files are not authenticated merely by looking native.
This never asserts an autonomous runner, delivery SLA or worker ACK.
"""

import json
import re
import sys
from datetime import datetime, timezone

from c1_assisted_evidence import ISSUE_URL, _fields, inspect_comments

API_PREFIX = "https://api.github.com/repos/lucaspersonaljundiai-blip/nexus-agente/issues/comments/"
UTC_INSTANT = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")


def _timestamp(value):
    if not isinstance(value, str) or not UTC_INSTANT.fullmatch(value):
        raise ValueError("TEMPO_NAO_MENSURAVEL: timestamp UTC REST ausente/formato inválido")
    try:
        instant = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as error:
        raise ValueError("TEMPO_NAO_MENSURAVEL: data UTC impossível") from error
    if instant.isoformat().replace("+00:00", "Z") != value:
        raise ValueError("TEMPO_NAO_MENSURAVEL: timestamp não canônico")
    return instant


def inspect_rest_comments(rest_comments):
    """Audit four REST-shaped comments without contacting the GitHub API.

    A PASS assumes the input was obtained independently from the native REST
    API. It never proves that a saved JSON file came from the API.
    """
    errors, prepared, by_url = [], [], {}
    if not isinstance(rest_comments, list) or len(rest_comments) != 4:
        errors.append("exige quatro objetos REST completos")
        rest_comments = rest_comments if isinstance(rest_comments, list) else []
    for position, record in enumerate(rest_comments):
        try:
            if not isinstance(record, dict):
                raise ValueError("objeto REST inválido")
            comment_id = record.get("id")
            if type(comment_id) is not int or comment_id <= 0:
                raise ValueError("id REST deve ser inteiro positivo")
            cid = str(comment_id)
            browser_url = f"{ISSUE_URL}#issuecomment-{cid}"
            if record.get("html_url") != browser_url:
                raise ValueError("html_url REST não coincide com id e issue #134")
            if record.get("url") != API_PREFIX + cid:
                raise ValueError("url de API REST fora do repositório/ID esperado")
            creation = _timestamp(record.get("created_at"))
            modification = _timestamp(record.get("updated_at"))
            if modification != creation:
                raise ValueError("EDITADO_REQUER_REVISAO: comentário alterado ou metadados inconsistentes")
            if browser_url in by_url:
                raise ValueError("comentário REST duplicado")
            by_url[browser_url] = (creation, record)
            prepared.append({"id": comment_id, "url": browser_url, "body": record.get("body"),
                             "user": record.get("user")})
        except (TypeError, ValueError) as exc:
            errors.append(f"rest[{position}]: {exc}")

    verdict = inspect_comments(prepared)
    if verdict["status"] != "PASS_CONTATO_ASSISTIDO":
        errors.append("validação documental assistida falhou: " + "; ".join(verdict["errors"]))
    intervals = []
    if not errors:
        for entry in prepared:
            fields = _fields(entry["body"])
            if fields.get("tipo") not in ("TESTE_ASSISTIDO", "CONTATO_ASSISTIDO"):
                continue
            linked = [e for e in prepared if _fields(e["body"]).get("mensagem_original") == entry["url"]]
            if len(linked) != 1:
                errors.append("correlação temporal não é unívoca")
                break
            ack = linked[0]
            request_time = by_url[entry["url"]][0]
            ack_time = by_url[ack["url"]][0]
            elapsed = int((ack_time - request_time).total_seconds())
            if elapsed < 0:
                errors.append("CRONOLOGIA_INVALIDA: ACK publicado antes da solicitação")
                break
            intervals.append({"correlation_id": fields["correlation_id"],
                              "request_comment_id": entry["id"],
                              "ack_comment_id": ack["id"],
                              "seconds_between_publications": elapsed})
    if len(intervals) != 2 and not errors:
        errors.append("intervalos incompletos")
    return {
        "status": "PASS_CONTATO_ASSISTIDO_COM_TEMPO_DOCUMENTAL" if not errors else "FALHA_EVIDENCIA_TEMPORAL",
        "errors": errors,
        "assisted_documentary_pairs": verdict["valid_pairs"],
        "rest_records_received": len(rest_comments),
        "publication_intervals": sorted(intervals, key=lambda item: item["request_comment_id"]) if not errors else [],
        "timestamp_scope": "REST-shaped input, publication chronology only; not delivery/read/SLA",
        "native_rest_fetch_performed_by_this_tool": False,
        "input_authenticity_proven_by_json": False,
        "independent_chat_identities_proven": False,
        "automatic_invocation_proven": False,
        "executed_command_proven": False,
        "atomic_claim_proven": False,
        "worker_durable_ack_proven": False,
    }


def main():
    try:
        report = inspect_rest_comments(json.load(sys.stdin))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        report = {"status": "FALHA_EVIDENCIA_TEMPORAL", "errors": [str(exc)],
                  "automatic_invocation_proven": False,
                  "native_rest_fetch_performed_by_this_tool": False}
    json.dump(report, sys.stdout, ensure_ascii=False, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if report["status"] == "PASS_CONTATO_ASSISTIDO_COM_TEMPO_DOCUMENTAL" else 2


if __name__ == "__main__":
    sys.exit(main())
