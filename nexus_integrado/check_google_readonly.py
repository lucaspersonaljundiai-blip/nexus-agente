"""Diagnóstico mínimo com OAuth concedido EXTERNAMENTE (somente leitura).

Antes de executar: configurar NEXUS_GOOGLE_ACCESS_TOKEN em variável de ambiente.
Jamais enviar esse token pelo chat ou salvá-lo em arquivos/repositórios.
Este comando NÃO altera o Google Agenda e NÃO infere vagas livres.
"""
import argparse
import os
from datetime import datetime, timezone
from nexus_adaptacao.google_readonly import fetch_google_busy_snapshot, CalendarReadOnlyError


def parse_datetime(s: str) -> datetime:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise argparse.ArgumentTypeError("Informe horário com -03:00 ou Z")
    return dt


def main() -> int:
    p = argparse.ArgumentParser(description="Lê somente intervalos ocupados de UMA agenda NEXUS de teste")
    p.add_argument("--calendar-id", required=True)
    p.add_argument("--professional-id", required=True)
    p.add_argument("--unit-id", required=True)
    p.add_argument("--start", type=parse_datetime, required=True)
    p.add_argument("--end", type=parse_datetime, required=True)
    p.add_argument("--timezone", default="America/Sao_Paulo")
    args = p.parse_args()
    token = os.environ.get("NEXUS_GOOGLE_ACCESS_TOKEN", "")
    if not token:
        print("ERRO: variável NEXUS_GOOGLE_ACCESS_TOKEN ausente. Nenhuma leitura foi efetuada.")
        return 2
    try:
        snapshot = fetch_google_busy_snapshot(
            calendar_id=args.calendar_id, professional_id=args.professional_id,
            unit_id=args.unit_id, period_start=args.start, period_end=args.end,
            bearer_token=token, calendar_timezone=args.timezone,
        )
    except CalendarReadOnlyError as e:
        print("ERRO SEGURO:", str(e))
        return 1
    print("Leitura concluída (somente leitura).")
    print("Bloqueios ocupados:", len(snapshot.blockers))
    print("Fingerprint de intervalos:", snapshot.fingerprint[:16])
    print("Este resultado NÃO autoriza nem confirma agendamento.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
