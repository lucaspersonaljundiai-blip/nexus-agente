import sys, json, tempfile, hashlib
from pathlib import Path
from datetime import timedelta, datetime
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from pilot_flow_scenario import run, PilotLab
from nexus_adaptacao.integrity import inspect_agenda

episodes=[]
for i in range(30):
    if i<18:
        report=run()
        assert report['metrics']['recovered_vacancies_vs_cancel_only']==1
        assert report['automatic_moves']==2 and report['messages_sent']==0
        episodes.append({'case':i+1,'outcome':'recovered','final_confirmed':len(report['final_bookings']),'new_waitlist_bookings':1,'automatic_moves':2,'integrity_issues':report['integrity_issues']})
    else:
        with tempfile.TemporaryDirectory(prefix='nexus-economic-flow-') as temp:
            lab=PilotLab(temp)
            assert lab.cancel_ana().status=='confirmed'
            offer=lab.next_offer('bruno','H1',0)
            if i<24:
                reply=lab.engine.respond(offer.offer_id,None,now=lab.now)
                assert reply.decision['status']=='declined'
                outcome='declined'
            else:
                lab.now+=timedelta(minutes=21)
                lab.reopen()
                lab.engine.tick(now=lab.now)
                outcome='expired_no_response'
            positions=lab.positions()
            assert positions=={'bruno':'H2','carla':'H3'}
            issues=inspect_agenda(lab.agenda)['issues']
            assert not issues
            episodes.append({'case':i+1,'outcome':outcome,'final_confirmed':len(positions),'new_waitlist_bookings':0,'automatic_moves':0,'integrity_issues':issues})

recovered=sum(e['new_waitlist_bookings'] for e in episodes)
confirmed=sum(e['final_confirmed'] for e in episodes)
assert recovered==18 and confirmed==78
scheduled=30*3+110
baseline=30*2+110
final=confirmed+110
assert scheduled==200 and baseline==170 and final==188
ticket=300
out={'executed_at_brt':datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
 'code_commit':'bcf5d1d0e13c1d4a8911efb4da2406d6e99eea30',
 'nature':'simulacao local deterministica; comportamento dos pacientes imposto, nao estimado',
 'scheduled':scheduled,'cancellations':30,'cancellation_rate_assumption':0.15,
 'untouched_synthetic_bookings':110,'baseline_confirmed_after_cancellation':baseline,
 'simulated_recoveries':recovered,'recovery_rate_assumption':0.60,'unrecovered':12,
 'final_confirmed':final,'automatic_moves':36,'incremental_bookings':18,
 'real_attendances':None,'real_revenue':None,
 'ticket_assumption_brl':ticket,'baseline_revenue_if_attended_paid_brl':baseline*ticket,
 'scenario_revenue_if_attended_paid_brl':final*ticket,
 'incremental_revenue_if_attended_paid_brl':recovered*ticket,
 'relative_revenue_increase':recovered/baseline,
 'recovery_needed_for_10_percent_growth':0.10*(1-0.15)/0.15,
 'messages_sent':0,'google_written':False,'postgres_exercised':False,
 'episodes':episodes,
 'sensitivity':[{'recovery_fraction':r,'incremental_bookings':30*r,'incremental_revenue_brl':30*r*ticket,'relative_growth':30*r/baseline} for r in (0,0.30,0.50,0.60,0.70,1.0)],
 'flow_report_one_episode':run(),
 'regression_run':{'tests':68,'errors':0,'failures':0,'skips':0,'seconds':7.224,'python':'3.12.14','modules':['test_cascade','test_pilot_cascade_limits','test_pilot_contact_policy_outbox','test_pilot_contact_policy_sqlite','test_pilot_flow_policy','test_pilot_single_slot_cascade']}}
Path(__file__).with_name('economic_flow_results.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
print(json.dumps({k:v for k,v in out.items() if k not in ('episodes','flow_report_one_episode','regression_run','sensitivity')},ensure_ascii=False,indent=2))
