"""Demonstração de histórico NEXUS com dados inteiramente fictícios."""
import json
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from nexus_adaptacao.patient_history import PatientHistoryStore, HistoryPrincipal

TZ=ZoneInfo('America/Sao_Paulo')
def d(day,hour): return datetime(2026,10,day,hour,tzinfo=TZ)

def main():
    with tempfile.TemporaryDirectory() as tmp:
        store=PatientHistoryStore(Path(tmp)/'demo_history.sqlite')
        reception=HistoryPrincipal('clinica_demo','scheduler')
        doctor=HistoryPrincipal('clinica_demo','clinician')
        store.book(reception,event_ref='b1',appointment_ref='consulta1',patient_ref='paciente_demo',
            professional_ref='medico1',specialty='medicina',visit_kind='primeira_consulta',
            payment_mode='convenio',insurer='Convenio Ficticio',insurance_plan='Plano Plus',
            starts_at=d(5,10),ends_at=d(5,11),occurred_at=d(1,9))
        store.record_context(reception,entry_ref='r1',appointment_ref='consulta1',
            occurred_at=d(1,10),kind='motivo_informado',content='Desconforto no joelho, conforme informado pela paciente')
        store.change(reception,event_ref='c1',appointment_ref='consulta1',occurred_at=d(5,12),
            actor='clinica',action='realizacao')
        store.book(reception,event_ref='b2',appointment_ref='retorno1',patient_ref='paciente_demo',
            professional_ref='medico1',specialty='medicina',visit_kind='retorno',
            payment_mode='convenio',insurer='Convenio Ficticio',insurance_plan='Plano Plus',
            starts_at=d(14,15),ends_at=d(14,16),occurred_at=d(5,13),return_of_ref='consulta1')
        store.record_context(reception,entry_ref='r2',appointment_ref='retorno1',occurred_at=d(6,10),
            kind='motivo_informado',content='Retorno para analisar exames, conforme paciente')
        store.record_context(reception,entry_ref='r3',appointment_ref='retorno1',occurred_at=d(6,10),
            kind='exames_previstos',content='Paciente diz que levará ressonância')
        store.record_context(doctor,entry_ref='r4',appointment_ref='retorno1',occurred_at=d(14,15),
            kind='exames_trazidos',content='Profissional confirmou apresentação do exame',source='profissional')
        store.change(reception,event_ref='c2',appointment_ref='retorno1',occurred_at=d(14,16),
            actor='clinica',action='realizacao')
        store.book(reception,event_ref='b3',appointment_ref='retorno2',patient_ref='paciente_demo',
            professional_ref='medico1',specialty='medicina',visit_kind='retorno',
            payment_mode='particular',starts_at=d(19,14),ends_at=d(19,15),
            occurred_at=d(15,9),return_of_ref='retorno1')
        store.change(reception,event_ref='move1',appointment_ref='retorno2',occurred_at=d(16,11),
            actor='paciente',action='remarcacao',starts_at=d(22,14),ends_at=d(22,15))
        print('NEXUS — Histórico do paciente fictício')
        history=store.timeline(doctor,patient_ref='paciente_demo')
        print(json.dumps(history,indent=2,ensure_ascii=False))
        print('\nNEXUS — Resumo pré-atendimento (somente profissional):')
        print(json.dumps(store.briefing(doctor,appointment_ref='retorno2'),indent=2,ensure_ascii=False))
        assert store.timeline(reception,patient_ref='paciente_demo')['clinical_context']==[]

if __name__=='__main__': main()
