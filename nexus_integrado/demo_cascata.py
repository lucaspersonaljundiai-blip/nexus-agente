"""NEXUS: cancel -> advance -> advance -> NEW booking. Fictional data only.

Run: python demo_cascata.py --directory ./dados_cascata_demo
Use a new directory for a fresh run; nothing is reset silently.
"""
import argparse
import json
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda


def seed(base, now):
    svc=ServiceProfile('consulta','medicina',60)
    doctor=Practitioner('prof-ficticio',frozenset({'medicina'}))
    slots=[]
    for i, offset in enumerate((1,7,14,21),1):
        start=(now+timedelta(days=offset)).replace(hour=10, minute=0, second=0, microsecond=0)
        slots.append(Slot('vaga-'+str(i),'consulta','prof-ficticio','unidade-ficticia',
                          start,start+timedelta(hours=1)))
    people=[ClientPreference(name,'consulta',True,waiting_for_new_appointment=(name=='D'))
            for name in ('A','B','C','D')]
    appointments=[Booking('reserva-'+name,name,'consulta','vaga-'+str(i))
                  for i,name in enumerate(('A','B','C'),1)]
    initial=SimulatedAgenda([svc],[doctor],slots,people,appointments)
    return DurableAgenda.create(base/'cascata.sqlite','clinica-ficticia',initial)


def run(base, now):
    base.mkdir(parents=True,exist_ok=True)
    engine=CascadeEngine(seed(base,now),refresh=lambda stamp:None)
    log=[]
    result=engine.cancel('reserva-A',now=now)
    log.append({'step':'cancelamento_expresso','booking':'reserva-A',
                'newly_prepared':[asdict(x) for x in result.newly_prepared]})
    for _ in range(12):
        if not result.newly_prepared:
            break
        offer=result.newly_prepared[0]
        # Click is simulated after the patient's hypothetical explicit acceptance.
        result=CascadeEngine(DurableAgenda.open(base/'cascata.sqlite','clinica-ficticia'),
                             refresh=lambda stamp:None).respond(
                                 offer.offer_id,offer.vacancy_slot_id,now=now)
        log.append({'step':'aceite_ficticio','patient_ref':offer.patient_token,
                    'selected_slot':offer.vacancy_slot_id,'decision':result.decision,
                    'newly_prepared':[asdict(x) for x in result.newly_prepared]})
    else:
        raise RuntimeError('Demonstration exceeded safe step count')
    state=DurableAgenda.open(base/'cascata.sqlite','clinica-ficticia')
    audit=[x.event for x in state.audit]
    summary={
        'status':'PILOTO_LOCAL_DEMONSTRACAO', 'google_written':False,
        'messages_sent':0, 'uses_real_patients':False,
        'cancelamentos':audit.count('cancelamento_confirmado'),
        'antecipacoes_confirmadas':audit.count('antecipacao_confirmada'),
        'encaixes_novos':audit.count('novo_agendamento_confirmado'),
        'agendamentos_ativos':state.active_count(),
        'novos_atendimentos_nao_incluem_antecipacoes':True,
        'log':log, 'queue':list(result.queue),
    }
    return summary


def main():
    parser=argparse.ArgumentParser(description='NEXUS cascata fictícia SQLite')
    parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=run(args.directory,datetime.now(ZoneInfo('America/Sao_Paulo')))
    rendered=json.dumps(result,ensure_ascii=False,indent=2)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered+'\n',encoding='utf-8')


if __name__=='__main__':main()
