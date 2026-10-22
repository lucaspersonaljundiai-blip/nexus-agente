"""CLI operador: núcleo NEXUS Administrativo sem credenciais ou ações externas pagas.

Uso: python -m nexus_adaptacao.admin_agent_cli --health
     python -m nexus_adaptacao.admin_agent_cli --clinic nexus-lab --issue whatsapp_no_reply
O acesso a uma interface pública requer autenticação antes de ser implementado.
"""
from __future__ import annotations

import argparse
import json
from .admin_agent import health_snapshot, triage, operator_report, customer_reply_draft


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NEXUS Administrativo (laboratorio)")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--health", action="store_true", help="ler somente o /healthz")
    choice.add_argument("--issue", choices=[
        "whatsapp_no_receive", "whatsapp_no_reply",
        "calendar_not_updating", "booking_mismatch", "login_issue",
        "app_slow", "billing_question", "client_complaint",
        "privacy_concern", "other",
    ], help="classificar problema sem dados pessoais")
    parser.add_argument("--clinic", default="nexus-lab")
    parser.add_argument("--source", choices=("operator", "customer", "monitor"),
                        default="operator")
    args = parser.parse_args(argv)
    if args.health:
        result = health_snapshot()
        print(json.dumps(result, sort_keys=True, ensure_ascii=False))
        return 0 if result["liveness"] == "responding" else 2
    ticket = triage(clinic_id=args.clinic, issue_code=args.issue,
                    source=args.source)
    output = operator_report(ticket)
    output["client_draft"] = customer_reply_draft(ticket)
    print(json.dumps(output, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
