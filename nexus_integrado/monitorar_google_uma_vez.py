"""NEXUS — UMA varredura leitura-somente, em calendário de TESTES Google.

Não configura OAuth nem executa em background. Exige token pré-autorizado.
Uso:
    export NEXUS_GOOGLE_CALENDAR_ID='id-da-agenda-de-teste'
    export NEXUS_GOOGLE_ACCESS_TOKEN='token-temporario-obtido-por-OAuth'
    python monitorar_google_uma_vez.py --inicio ... --fim ...

ATENÇÃO: somente eventos fictícios e agenda separada de testes.
"""
import argparse
import json
import os
import sys
from datetime import datetime

from nexus_agenda_google import GoogleCalendarSomenteLeitura
from nexus_monitor_agenda import MonitorAgenda
from nexus_engine import dt, ScheduleError


def main():
    parser=argparse.ArgumentParser(description='NEXUS: leitura Google Calendar e aviso de alterações — sem escrita')
    parser.add_argument('--inicio',required=True,help='Início fixo do monitoramento ISO 8601 com fuso')
    parser.add_argument('--fim',required=True,help='Fim fixo do monitoramento ISO 8601 com fuso')
    parser.add_argument('--banco',default='monitor_nexus_teste.sqlite3',help='Arquivo local de estado, SOMENTE fictício')
    args=parser.parse_args()
    cal=os.environ.get('NEXUS_GOOGLE_CALENDAR_ID','').strip()
    token=os.environ.get('NEXUS_GOOGLE_ACCESS_TOKEN','').strip()
    if not cal or not token:
        print('Bloqueado: falta autorizar agenda SEPARADA de teste com token OAuth readonly.',file=sys.stderr)
        return 2
    if args.banco == ':memory:':
        print('Banco em memória não permite detectar diferenças entre execuções.',file=sys.stderr)
        return 2
    try:
        dt(args.inicio)
        dt(args.fim)
        google=GoogleCalendarSomenteLeitura({'dentista_ficticio':cal},token=token)
        watcher=MonitorAgenda(google,args.banco)
        try:
            result=watcher.poll(datetime.now().astimezone().isoformat(),args.inicio,args.fim)
            # Nunca imprime calendarId (que pode revelar email) nem identificadores remotos.
            safe={'agendas_verificadas':result['agendas_verificadas'],
                  'linhas_de_base_criadas':result['novas_linhas_de_base'],
                  'avisos_para_revisar':result['alteracoes_detectadas'],
                  'tipos':[x['category'] for x in result['alertas']],
                  'mensagens_enviadas':0,'consultas_alteradas':0}
            print(json.dumps(safe,indent=2,ensure_ascii=False))
        finally:
            watcher.close()
        return 0
    except (ScheduleError,ValueError, OSError):
        print('Falha na consulta — nenhuma marcação foi alterada. Confira permissões e configuração.',file=sys.stderr)
        return 1

if __name__=='__main__':
    raise SystemExit(main())
