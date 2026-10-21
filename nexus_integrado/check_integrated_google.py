"""Local Google read-only CLI using the recovered v0.9 OAuth implementation."""
import argparse
from check_google_readonly import parse_datetime
from nexus_adaptacao.integrated_google import read_with_historical_oauth
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_engine import ScheduleError


def main():
    parser=argparse.ArgumentParser(description='NEXUS integrado: leitura de agenda de testes')
    parser.add_argument('--state-dir',required=True)
    parser.add_argument('--calendar-id',required=True)
    parser.add_argument('--professional-id',required=True)
    parser.add_argument('--unit-id',required=True)
    parser.add_argument('--start',required=True,type=parse_datetime)
    parser.add_argument('--end',required=True,type=parse_datetime)
    args=parser.parse_args()
    try:
        snapshot=read_with_historical_oauth(state_dir=args.state_dir,
            calendar_id=args.calendar_id,professional_id=args.professional_id,
            unit_id=args.unit_id,period_start=args.start,period_end=args.end)
    except (ScheduleError,CalendarReadOnlyError):
        print('Leitura não concluída. Verifique autorização local, escopo e conexão. Nenhuma alteração realizada.')
        return 1
    print('Leitura concluída. Intervalos ocupados:',len(snapshot.blockers))
    print('Nenhuma mensagem enviada ou consulta alterada.')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
