"""Gera snapshot HTML OFFLINE usando a mesma fonte do briefing local fictício.

Notas inseridas no HTML exportado NÃO são persistidas no SQLite.
"""
from __future__ import annotations
import json
from pathlib import Path
import re
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

from demo_briefing_integrado import seed
from nexus_adaptacao.patient_history import PatientHistoryStore, HistoryPrincipal
from nexus_adaptacao.briefing_view import build_briefing_view

TZ=ZoneInfo('America/Sao_Paulo')
TEMPLATE=Path(__file__).resolve().parent / 'painel_offline_template.html'
OUT=Path(__file__).resolve().parent / 'NEXUS_Painel_Integrado_Offline.html'


def fmt(value):
    dt=datetime.fromisoformat(value).astimezone(TZ)
    return dt.strftime('%d/%m/%Y, às %Hh%M')


def serializar_consulta(brief: dict) -> dict:
    p=brief['painel']
    events=p['alteracoes']
    hist=p['resumo']['historico']
    def last(kind):
        found=[e for e in events if e['kind']==kind]
        if not found:return 'Nenhum registro'
        e=found[-1]
        text=fmt(e['occurred_at'])+' — '+e['actor']
        if kind=='remarcacao':text+=': '+fmt(e['details']['antes'])+' → '+fmt(e['details']['depois'])
        return text
    return {
        'name':brief['nome_exemplo'],
        'date':fmt(next(a['starts_at'] for a in p['consultas'] if a['appointment_ref']==brief['consulta'])),
        'mode':p['convenio']['modalidade'].capitalize(),
        'insurer':p['convenio']['operadora'] or 'Não se aplica',
        'reason':p['resumo']['motivo'],
        'return':p['resumo']['retorno'],
        'exams':p['resumo']['exames'],
        'counts':[hist['consultas_realizadas'],hist['consultas_canceladas'],
                  hist['consultas_reagendadas'],hist['faltas_registradas']],
        'lastCancel':last('cancelamento'),
        'lastReschedule':last('remarcacao'),
        'visits':[[fmt(a['starts_at']),a['visit_kind'].replace('_',' ').capitalize(),a['status'].capitalize()]
                  for a in p['consultas']],
        'changes':[[fmt(e['occurred_at']),e['kind'].capitalize()+' ('+e['actor']+')'] for e in events],
        'notes':[{'author':'Profissional (demo)','at':fmt(n['data']),'text':n['conteudo']} for n in p['observacoes']]
    }


def main():
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/'demo.sqlite';auth=Path(tmp)/'auth.sqlite'
        seed(db,auth,issue_credential=False)
        store=PatientHistoryStore(db)
        principal=HistoryPrincipal('clinica_demo','clinician')
        ordered=['maria_proxima','joao_proxima']
        out=[]
        for ref in ordered:
            b=build_briefing_view(store,principal,ref)
            if b['resumo_whatsapp'] is None:
                raise RuntimeError('Dados pendentes: não exportar briefing incompleto')
            b['nome_exemplo']={'maria_proxima':'Maria Oliveira','joao_proxima':'João Ferreira'}[ref]
            out.append(serializar_consulta(b))
    html=TEMPLATE.read_text(encoding='utf-8')
    serialized=json.dumps(out,ensure_ascii=False).replace('<',r'\u003c').replace('>',r'\u003e')
    html,n=re.subn(r'const data=\[\n.*?\n\];',lambda m:'const data='+serialized+';',html,count=1,flags=re.S)
    if n!=1:raise ValueError('Template original inesperado')
    html=html.replace('As observações ficam somente nesta demonstração enquanto ela estiver aberta.',
        'Dados obtidos de um banco SQLite fictício no momento da exportação. As observações nesta versão offline não são salvas no banco.')
    html=html.replace('Teste visual e funcional do briefing','Snapshot do banco de dados fictício do briefing')
    OUT.write_text(html,encoding='utf-8')
    print(str(OUT),len(html.encode('utf-8')),'bytes')

if __name__=='__main__':main()
