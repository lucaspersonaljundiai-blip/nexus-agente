"""Approved NIA home list (#236). Pure presentation/navigation; no I/O."""
import copy

FLAG = 'NEXUS_NIA_HOME_MENU_ENABLED'
PREFIX = 'NXH1.'
OPTIONS = (
    ('agendar','Agendar consulta'),
    ('remarcar','Remarcar consulta'),
    ('cancelar','Cancelar consulta'),
    ('informacoes','Outras informações'),
)
WELCOME = ('Olá! Sou a NIA, assistente virtual da NEXUS Saúde. '
    'Como posso ajudar? Escolha uma opção no menu. Este é um atendimento de teste; '
    'nenhuma consulta foi confirmada.')
INFORMATION = ('Este é o atendimento de teste da NIA. Você pode solicitar agendamento, '
    'remarcação ou cancelamento pelo menu. A confirmação depende da disponibilidade '
    'e das etapas de aprovação. Para sair, envie PARAR.')
BOOKING_REQUIRED = ('Para remarcar ou cancelar, precisamos localizar um agendamento '
    'confirmado neste teste. Nenhuma alteração foi feita. Escolha outra opção no menu.')
CURRENT_MENU = 'Escolha uma opção no menu. Nenhum agendamento foi alterado.'
PENDING = ('Há uma etapa de agendamento em andamento. Abrir o menu não a cancela. '
    'Para continuar, use as opções da mensagem anterior. Nenhuma nova consulta foi confirmada.')
_BODIES = frozenset((WELCOME, INFORMATION, BOOKING_REQUIRED, CURRENT_MENU, PENDING))
_TEXT_ACTIONS = {'AGENDAR':'agendar','AGENDAR CONSULTA':'agendar',
    'REMARCAR':'remarcar','REMARCAR CONSULTA':'remarcar',
    'CANCELAR':'cancelar','CANCELAR CONSULTA':'cancelar',
    'OUTRAS INFORMACOES':'informacoes','OUTRAS INFORMAÇÕES':'informacoes'}


def action_for(body, input_kind):
    """Never use the displayed row title as an authenticated selection."""
    if input_kind == 'list_reply':
        return next((action for action,_ in OPTIONS if body == PREFIX+action),None)
    if input_kind == 'text':
        return _TEXT_ACTIONS.get(body)
    return None


def build_home_menu(body=WELCOME):
    if body not in _BODIES:
        raise ValueError('Unapproved home menu copy')
    return {'type':'interactive','interactive':{'type':'list',
        'body':{'text':body},'action':{'button':'Ver opções',
            'sections':[{'title':'Atendimento NIA','rows':[
                {'id':PREFIX+action,'title':title} for action,title in OPTIONS]}]}}}


def is_home_payload(payload):
    """Routing hint only. validate_home_menu must still run before persistence/I/O."""
    try:
        rows=payload['interactive']['action']['sections'][0]['rows']
        return any(type(row.get('id')) is str and row['id'].startswith(PREFIX) for row in rows)
    except (KeyError,IndexError,TypeError,AttributeError):
        return False


def validate_home_menu(payload):
    try:
        body=payload['interactive']['body']['text']
        expected=build_home_menu(body)
    except (KeyError,TypeError,ValueError):
        raise ValueError('Invalid home menu') from None
    if payload != expected:
        raise ValueError('Invalid home menu')
    return copy.deepcopy(payload)
