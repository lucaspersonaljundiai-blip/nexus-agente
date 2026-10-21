"""Run a fictitious end-to-end demo, or its authenticated loopback API."""
import argparse
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.rules import ServiceProfile, Practitioner, Slot
from nexus_adaptacao.workflow import SimulatedAgenda, ClientPreference
from scheduling_server import serve


def seed(folder, now):
    slots=[]
    for day in (1,2,3):
        for hour in (9,10,11):
            start=(now+timedelta(days=day)).replace(hour=hour,minute=0,second=0,microsecond=0)
            slots.append(Slot(f'd{day}-h{hour}','consulta','prof-demo','unidade-demo',start,start+timedelta(hours=1)))
    initial=SimulatedAgenda([ServiceProfile('consulta','medicina',60)],
        [Practitioner('prof-demo',frozenset({'medicina'}))],slots,
        [ClientPreference('paciente-demo','consulta',True,waiting_for_new_appointment=True)])
    agenda=DurableAgenda.create(folder/'agenda.sqlite','clinica-demo',initial)
    access=AccessStore(folder/'access.sqlite')
    return agenda,access


def main():
    p=argparse.ArgumentParser(description='NEXUS: API de agendamento local com dados fictícios')
    p.add_argument('--directory',type=Path,required=True)
    p.add_argument('--serve',action='store_true')
    p.add_argument('--port',type=int,default=8767)
    args=p.parse_args()
    if not 1<=args.port<=65535:p.error('Porta inválida')
    now=datetime.now(ZoneInfo('America/Sao_Paulo'))
    agenda,access=seed(args.directory,now)
    issued=access.issue('clinica-demo',role='operator',now=now)
    identity=access.authenticate(issued.secret,now=now)
    # Explicit demo provider: no network and no Google claim.
    service=SchedulingService(agenda.lock.path,refresh=lambda agenda,stamp:None)
    if args.serve:
        print('API LOCAL FICTÍCIA — não conectada ao Google ou WhatsApp.',flush=True)
        print(f'http://127.0.0.1:{args.port}/healthz',flush=True)
        print('Credencial temporária, não compartilhar:',issued.secret,flush=True)
        serve(service,access,args.port)
        return
    begin=service.execute(identity,'begin',{'patient':'paciente-demo'},now=now)
    options=service.execute(identity,'options',{'patient':'paciente-demo','time':'10:00'},now=now)
    if not options['options']:
        print('Sem vagas: use uma pasta nova para repetir a demonstração.');return
    click={'patient':'paciente-demo','offer_id':options['offer_id'],'option_id':options['options'][0]['id']}
    restarted=SchedulingService(agenda.lock.path,refresh=lambda agenda,stamp:None)
    accepted=restarted.execute(identity,'click',click,now=now)
    repeated=restarted.execute(identity,'click',click,now=now)
    backup=agenda.backup(args.directory/('backup-'+now.strftime('%Y%m%d%H%M%S%f')+'.sqlite'))
    restored=DurableAgenda.open(backup,'clinica-demo')
    print(json.dumps({'interest':begin,'choices':options,'accept':accepted,
        'repeat_after_restart':repeated,'restored_active_bookings':restored.active_count()},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
