"""Exact question buttons; no patient data, provider call or booking effect."""
import re
from .v6_intake_sequence import QUESTIONS
from .v7_conversation import LEGACY_MODE_PROMPT, Message, MODE_PROMPT, WELCOME, WELCOME_V8, prompt_labels, review_text
from .v7_whatsapp_answer_intake import question_token
from .v8_solo_medical_approval import is_v8_run

SYSTEM_TEXT = {
    'resume_notice':'Vamos continuar de onde você parou. Suas respostas confirmadas foram preservadas. A consulta só será confirmada após o aceite do profissional.',
    'approval_pending':'Recebi seu pedido. A consulta ainda aguarda o aceite do profissional. Vou avisar você por aqui quando houver uma confirmação.',
    'availability_lookup':'Obrigada pelas informações! Vou verificar os horários disponíveis para a sua consulta. Depois, você poderá escolher a opção que preferir.',
    'conversation_end':'Obrigada por procurar nossa clínica. Se precisar de ajuda com seu agendamento, é só chamar por aqui.',
}
VOICE_FALLBACK = 'Não consegui confirmar a entrega do áudio. Você pode continuar por texto.'
VOICE_FALLBACK_REVISION = 100009


def question_payload(message, *, recipient, clinic_id, conversation_ref, digest_key):
    if (type(message) is not Message or message.kind != 'text' or message.recording is not None
            or type(recipient) is not str or not re.fullmatch(r'[1-9][0-9]{9,14}',recipient)):
        raise ValueError('Exact question message required')
    base = dict(messaging_product='whatsapp',recipient_type='individual',to=recipient)
    if message.stage == 'welcome':
        welcome = WELCOME_V8 if is_v8_run(conversation_ref) else WELCOME
        if message.text == welcome:
            return {**base,'type':'text','text':{'body':welcome,'preview_url':False}}
    if message.stage in SYSTEM_TEXT and message.text == SYSTEM_TEXT[message.stage]:
        return {**base,'type':'text','text':{'body':message.text,'preview_url':False}}
    if (is_v8_run(conversation_ref) and message.stage == 'voice_fallback'
            and message.revision == VOICE_FALLBACK_REVISION and message.text == VOICE_FALLBACK):
        labels = ('Continuar por texto',)
    else:
        labels = prompt_labels(message.stage)
    if message.stage == 'slot_review' and is_v8_run(conversation_ref):
        if (type(message.choice_id) is not str or not re.fullmatch(r'NXS6\.[0-9a-f]{64}', message.choice_id)
                or not message.text.startswith('Resumo da consulta de teste:\n')
                or len(message.text)>1024):
            raise ValueError('Exact slot review required')
        return {**base,'type':'interactive','interactive':{'type':'button',
            'body':{'text':message.text},'action':{'buttons':[{'type':'reply',
                'reply':{'id':message.choice_id,'title':'Confirmar horário'}}]}}}
    if is_v8_run(conversation_ref) and message.stage.startswith('review_') and labels:
        options = prompt_labels(message.stage[7:])
        if message.text not in tuple(review_text(message.stage, str(i+1)) for i in range(len(options))):
            raise ValueError('Exact review text required')
    elif not (message.stage in QUESTIONS and message.text == QUESTIONS[message.stage][0]
              or is_v8_run(conversation_ref) and message.stage == 'mode'
              and message.text in (MODE_PROMPT, LEGACY_MODE_PROMPT)
              or message.stage == 'voice_fallback' and labels):
        raise ValueError('Exact question message required')
    buttons = []
    for index, title in enumerate(labels, 1):
        token = question_token(digest_key=digest_key, conversation_ref=conversation_ref,
            clinic_id=clinic_id, sender=recipient, revision=message.revision, choice=str(index))
        buttons.append({'type':'reply','reply':{'id':token,'title':title}})
    return {**base,'type':'interactive','interactive':{'type':'button',
        'body':{'text':message.text},'action':{'buttons':buttons}}}
