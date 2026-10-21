"""Semear e alimentar manualmente a base local do NEXUS com dados FICTÍCIOS.

python demo_persistence.py seed --db ./nexus_demo.sqlite
python demo_persistence.py append --db ./nexus_demo.sqlite
python local_server.py --db ./nexus_demo.sqlite --clinic horizonte
"""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from nexus_adaptacao.dashboard import OperationalEvent, SlotState
from nexus_adaptacao.persistence import NexusStore

TZ = ZoneInfo('America/Sao_Paulo')
CLINICS = ('horizonte','movimento')
AREAS = {'horizonte':('Medicina','Odontologia','Psicologia'),
         'movimento':('Fisioterapia','Nutrição','Estética')}
PRICES = {'Medicina':'280.00','Odontologia':'250.00','Psicologia':'200.00',
          'Fisioterapia':'150.00','Nutrição':'180.00','Estética':'220.00'}


def seed(db_path, *, reference=None):
    store = NexusStore(db_path)
    now = reference or datetime.now(TZ)
    total_events = 0
    for c in CLINICS:
        for a in AREAS[c]:
            event_batch = []
            for day in range(1,31):
                at=(now-timedelta(days=day)).replace(hour=10,minute=0,second=0,microsecond=0)
                pref=f'{c}/{a}/{at.date().isoformat()}'
                records = [
                    OperationalEvent(pref+'/offer',c,at,'offer_prepared',a),
                    OperationalEvent(pref+'/cancel',c,at,'cancel_confirmed',a),
                ]
                if day % 2 == 0:
                    records.append(OperationalEvent(pref+'/advance',c,at,'advance_confirmed',a,
                                                    booking_ref=pref+'/advance-booking'))
                if day % 3 != 0:
                    records.append(OperationalEvent(pref+'/new',c,at,'new_booking_confirmed',a,
                                                    booking_ref=pref+'/new-booking',
                                                    origin='cascata' if day % 4 == 0 else 'cancelamento',
                                                    value_brl=PRICES[a]))
                event_batch.extend(records)
            total_events += store.append_events(event_batch)
            slots=[]
            for day in range(1,9):
                for h in (9,10,11,14,15):
                    start=(now+timedelta(days=day)).replace(hour=h,minute=0,second=0,microsecond=0)
                    state=('livre' if (day+h)%4==0 else 'bloqueado' if (day+h)%7==0 else 'ocupado')
                    slots.append(SlotState(f'{c}/{a}/{day}/{h}',c,start,a,state))
            store.replace_snapshot(clinic_id=c,specialty=a,slots=slots,observed_at=now)
    return total_events


def append(db_path, *, reference=None):
    """Adiciona um agendamento fictício; não manipula a agenda real."""
    from uuid import uuid4
    store = NexusStore(db_path)
    now = reference or datetime.now(TZ)
    eid = f'demo/{uuid4().hex}'
    event=OperationalEvent(eid,'horizonte',now,'new_booking_confirmed','Medicina',
                           booking_ref=eid+'/booking',origin='cascata',value_brl='280.00')
    store.append_event(event)
    return eid


def main():
    parser=argparse.ArgumentParser(description='NEXUS — dados fictícios locais')
    parser.add_argument('action',choices=('seed','append','report'))
    parser.add_argument('--db',default='nexus_demo.sqlite')
    parser.add_argument('--clinic',default='horizonte',choices=CLINICS)
    args=parser.parse_args()
    if args.action=='seed':
        n=seed(args.db)
        print(f'{n} eventos fictícios gravados (reenvios idempotentes); nenhuma consulta real alterada.')
    elif args.action=='append':
        print(f'Evento fictício adicional criado: {append(args.db)}')
    else:
        r=NexusStore(args.db).report(clinic_id=args.clinic,end=datetime.now(TZ))
        print(f'{args.clinic}: {r["new_bookings"]} novos, {r["advances"]} antecipações, '
              f'R$ {r["potential_brl"]} potencial; snapshot_stale={r["snapshot_stale"]}')

if __name__=='__main__':
    main()
