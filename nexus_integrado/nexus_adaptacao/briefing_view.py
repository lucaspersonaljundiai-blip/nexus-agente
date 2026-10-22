"""NEXUS: visão curta e painel detalhado de um mesmo histórico fictício.

Camada de apresentação OFFLINE para testes. Sem links públicos, sem WhatsApp,
sem dados reais ou garantia de segurança para uso clínico em produção.
"""
from __future__ import annotations

from datetime import datetime
import unicodedata

from .patient_history import HistoryPrincipal, PatientHistoryStore


EXPLICIT_NO_EXAMS = frozenset({
    'nao', 'nenhum', 'nenhum exame', 'nao tenho exames',
    'nao vou levar exames', 'nao vou apresentar exames',
    'nao tenho exame', 'sem exames', 'nao possuo exames',
})
BARE_YES = frozenset({
    'sim', 'tenho', 'vou levar', 'vou apresentar',
    'tenho exames', 'tenho exame', 'tenho uns exames',
    'sim tenho exames', 'sim tenho exame',
    'vou levar exames', 'vou levar alguns exames',
    'vou apresentar exames', 'vou apresentar alguns exames',
})
EXAMS_UNCERTAIN = frozenset({
    'talvez', 'nao sei', 'ainda nao sei', 'acho que sim',
    'acho que nao', 'preciso verificar', 'nao tenho certeza',
    'vou conferir', 'tenho que verificar', 'nao lembro',
    'a confirmar', 'nao informado',
})


def _fold(value: str) -> str:
    plain = ''.join(c for c in unicodedata.normalize('NFKD', value.casefold())
                    if not unicodedata.combining(c))
    # Punctuation within a short answer must not turn an affirmative
    # ("sim, tenho exames") into a fabricated exam description.
    return ' '.join(plain.replace(',', ' ').replace(';', ' ').replace(':', ' ')
                    .strip(' .!?').split())


def _last(records: list[dict], kind: str, ref: str) -> str | None:
    matches = [n['content'] for n in records if n['kind'] == kind
               and n['appointment_ref'] == ref and n['source'] == 'paciente']
    return matches[-1] if matches else None


def _stamp(s: str) -> str:
    # Preserve timezone and full timestamp for UI formatting downstream.
    datetime.fromisoformat(s)
    return s


def build_briefing_view(store: PatientHistoryStore, principal: HistoryPrincipal,
                        appointment_ref: str) -> dict:
    """A mesma consulta origina WhatsApp curto e seis abas do painel.

    `resumo_whatsapp` é None quando faltam respostas essenciais; a recepção
    deve perguntar sem impedir o agendamento. `painel` exige clinician.
    """
    if principal.role != 'clinician':
        raise PermissionError('Briefing e observações só para profissional autorizado')
    ap = store.briefing(principal, appointment_ref=appointment_ref)
    timeline = store.timeline(principal, patient_ref=ap['patient_ref'])
    target = next(a for a in timeline['appointments']
                  if a['appointment_ref'] == appointment_ref)
    notes = timeline['clinical_context']
    motivo = _last(notes, 'motivo_informado', appointment_ref)
    raw_exams = _last(notes, 'exames_previstos', appointment_ref)
    pending = []
    if not motivo:
        pending.append('Qual é o motivo da consulta?')
    if raw_exams is None:
        pending.append('Você tem algum exame para apresentar ao profissional?')
        exames = None
    elif _fold(raw_exams) in EXPLICIT_NO_EXAMS:
        exames = 'Não'
    elif _fold(raw_exams) in BARE_YES:
        exames = None
        pending.append('Quais exames você pretende apresentar?')
    elif not raw_exams.strip() or _fold(raw_exams) in EXAMS_UNCERTAIN:
        exames = None
        pending.append('Você tem algum exame para apresentar ao profissional?')
    else:
        # Only retain the patient's actual free-text description; never
        # interpret ambiguous "sim/tenho" as an exam name.
        exames = raw_exams.strip()

    retorno = 'Sim' if target['visit_kind'] == 'retorno' or target['return_of_ref'] else (
        'Não' if target['visit_kind'] == 'primeira_consulta' else 'A confirmar')
    if retorno == 'A confirmar':
        # O paciente não deve ser interrogado; usar o histórico ou a equipe.
        pending.append('Conferir com a agenda se é primeira consulta ou retorno')

    eventos = timeline['events']
    resumo_historico = {
        'consultas_realizadas': timeline['summary']['consultas_realizadas'],
        'consultas_canceladas': sum(e['kind'] == 'cancelamento' for e in eventos),
        'consultas_reagendadas': sum(e['kind'] == 'remarcacao' for e in eventos),
        'faltas_registradas': timeline['summary']['faltas_registradas'],
    }
    note_history = [
        {'data': n['occurred_at'], 'conteudo': n['content'],
         'appointment_ref': n['appointment_ref']}
        for n in notes if n['kind'] == 'observacao_retorno'
        and n['source'] == 'profissional'
    ]
    # Optional longitudinal physician-only record, separate from the
    # mandatory three-field WhatsApp briefing and administrative tabs.
    # Entries are append-only in the LOCAL fictional patient history.
    clinical_record = [
        {'data': n['occurred_at'], 'conteudo': n['content'],
         'appointment_ref': n['appointment_ref']}
        for n in notes if n['kind'] == 'nota_prontuario'
        and n['source'] == 'profissional'
    ]
    painel = {
        # STRICT three-field briefing. Administrative/history metrics belong
        # in their own panel tab and must never be mixed into the summary.
        'resumo': {'motivo': motivo, 'retorno': retorno, 'exames': exames},
        'historico': resumo_historico,
        'consultas': timeline['appointments'],
        'alteracoes': [e for e in eventos if e['kind'] in
                       ('remarcacao', 'cancelamento', 'falta')],
        'exames': {'pretende_apresentar': exames,
                   'tipo': 'informação relatada pelo paciente, não resultado clínico'},
        'convenio': {'modalidade': target['payment_mode'],
                    'operadora': target['insurer'], 'plano': target['insurance_plan']},
        'observacoes': note_history,
        'prontuario': {
            'opcional': True,
            'somente_medico': True,
            'registros': clinical_record,
            'modo_demonstracao': True,
            'whatsapp_compartilhamento': False,
        },
    }
    curto = None
    if not pending:
        curto = {
            'motivo': motivo,
            'retorno': retorno,
            'exames': exames,
        }
    return {
        'consulta': appointment_ref,
        'coleta_pendente': pending,
        'resumo_whatsapp': curto,
        'painel': painel,
        'status': 'pronto' if not pending else 'aguardando_informacoes',
        'demo_only': True,
    }
