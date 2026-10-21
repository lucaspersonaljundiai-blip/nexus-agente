"""Prepara um banco LOCAL de duas consultas fictícias, sem acesso a serviços externos.

python demo_briefing_integrado.py --db ./nexus_briefing_demo.sqlite --auth-db ./nexus_briefing_auth.sqlite
Depois: python briefing_demo_server.py --db ... --auth-db ...
"""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.patient_history import PatientHistoryStore, HistoryPrincipal

T = timezone(timedelta(hours=-3))

def d(day,hour,minute=0):
    return datetime(2026,10,day,hour,minute,tzinfo=T)


def seed(db_path, auth_db, *, issue_credential=True):
    store=PatientHistoryStore(db_path)
    staff=HistoryPrincipal('clinica_demo','scheduler')
    doc=HistoryPrincipal('clinica_demo','clinician')
    def book(**kw):
        store.book(staff, **kw)
    book(event_ref='mar_01',appointment_ref='maria_anterior',patient_ref='maria_demo',
         professional_ref='medico_demo',specialty='ortopedia',visit_kind='primeira_consulta',
         payment_mode='convenio',insurer='Convenio Exemplo',starts_at=d(5,10),ends_at=d(5,11),occurred_at=d(1,10))
    store.change(staff,event_ref='mar_02',appointment_ref='maria_anterior',occurred_at=d(5,11),actor='clinica',action='realizacao')
    store.record_context(doc,entry_ref='mar_03',appointment_ref='maria_anterior',
         occurred_at=d(5,11),kind='observacao_retorno',source='profissional',
         content='Na próxima consulta, perguntar sobre os exames previstos.')
    book(event_ref='mar_04',appointment_ref='maria_proxima',patient_ref='maria_demo',
         professional_ref='medico_demo',specialty='ortopedia',visit_kind='retorno',
         return_of_ref='maria_anterior', payment_mode='convenio',insurer='Convenio Exemplo',
         starts_at=d(22,14,30),ends_at=d(22,15),occurred_at=d(10,10))
    store.record_context(staff,entry_ref='mar_05',appointment_ref='maria_proxima',occurred_at=d(19,11),
         kind='motivo_informado',content='Acompanhamento de dor no joelho')
    store.record_context(staff,entry_ref='mar_06',appointment_ref='maria_proxima',occurred_at=d(19,11),
         kind='exames_previstos',content='Raio-X e ressonância do joelho')
    store.change(staff,event_ref='mar_07',appointment_ref='maria_proxima',occurred_at=d(20,8),
         actor='paciente',action='remarcacao',starts_at=d(23,14,30),ends_at=d(23,15))
    book(event_ref='joa_01',appointment_ref='joao_proxima',patient_ref='joao_demo',
         professional_ref='medico_demo',specialty='ortopedia',visit_kind='primeira_consulta',
         payment_mode='particular',starts_at=d(22,15,30),ends_at=d(22,16),occurred_at=d(20,9))
    store.record_context(staff,entry_ref='joa_02',appointment_ref='joao_proxima',occurred_at=d(20,9),
         kind='motivo_informado',content='Primeira avaliação de dor no ombro')
    store.record_context(staff,entry_ref='joa_03',appointment_ref='joao_proxima',occurred_at=d(20,9),
         kind='exames_previstos',content='Não')
    issued = AccessStore(auth_db).issue('clinica_demo',role='clinic_admin',ttl_minutes=480) if issue_credential else None
    return issued


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--db', default='nexus_briefing_demo.sqlite')
    parser.add_argument('--auth-db', default='nexus_briefing_auth.sqlite')
    a=parser.parse_args()
    if Path(a.db).exists() or Path(a.auth_db).exists():
        parser.error('Banco de demonstração já existe: use caminhos novos para evitar duplicações')
    token=seed(a.db,a.auth_db)
    print('Demonstração fictícia preparada. Nenhum paciente real foi usado.')
    print('Credencial TEMPORÁRIA para o painel local (não compartilhe):',token.secret)
    print('Inicie: python briefing_demo_server.py --db',a.db,'--auth-db',a.auth_db)

if __name__=='__main__':main()
