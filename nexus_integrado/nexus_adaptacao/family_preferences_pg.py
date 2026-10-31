"""Default-off persisted preferences on existing session/outbox and READ scope.

No reservation, new queue, SQL schema or provider authority. PreferencePolls is
used as a read-only presentation over freshly validated Calendar bindings; its
in-memory booking/choose methods are deliberately not used.
"""
import json,secrets
from datetime import timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from .preference_polls import PreferencePolls

ZONE=ZoneInfo('America/Sao_Paulo')
STAGES=('preference_kind','preference_value')

def selected(offer):
    value=offer.get('preference') if offer else None
    if type(value) is not dict or set(value)!={'mode','value'}:return None
    mode,v=value['mode'],value['value']
    if mode=='any' and v is None:return value
    if type(v) is not str:return None
    from datetime import date,datetime
    try:
        if mode=='day' and date.fromisoformat(v).isoformat()==v:return value
        if mode=='time' and datetime.strptime(v,'%H:%M').strftime('%H:%M')==v:return value
    except ValueError:pass
    return None

def filter_mapped(mapped,preference):
    from .family_calendar_write_pg import _decode
    if selected({'preference':preference}) is None:raise ValueError('Invalid preference')
    mode,value=preference['mode'],preference['value']
    def matches(row):
        start=_decode(row[2]).intent.start.astimezone(ZONE)
        return mode=='any' or (start.date().isoformat() if mode=='day' else start.strftime('%H:%M'))==value
    return tuple(row for row in mapped if matches(row))

def prompt(cur,clinic,digest,session,*,calendar,ttl,key,plan,mode=None):
    from . import family_pilot_pg as p
    from .family_calendar_write_pg import _decode
    from .family_pilot_buttons import build_slot_menu
    p._validate_offer_configuration(ttl,key)
    if calendar is None:raise PermissionError('Current Calendar required for preferences')
    mapped=p._calendar_options(cur,clinic,digest,calendar);now=p._offer_now(cur)
    slots=tuple(SimpleNamespace(start=_decode(row[2]).intent.start) for row in mapped)
    # Already refreshed/revalidated under the caller's current READ/common lock.
    def available(patient,*,now):
        if patient!=digest:raise PermissionError('Preference identity mismatch')
        return slots
    polls=PreferencePolls(SimpleNamespace(available_for=available),refresh=lambda now:None,timezone=ZONE.key)
    poll=polls.begin(digest,now=now) if mode is None else polls.filters(digest,mode=mode,now=now)
    if not slots or not poll.options:
        session.update(stage='preference_kind',selected_slot=None,offer_snapshot=None)
        p._save_session(cur,clinic,digest,session)
        return 'Nao ha horarios para essa preferencia. Envie PREFERENCIA para consultar novamente; nenhuma reserva foi feita.'
    offer=dict(v=1,id=secrets.token_hex(16).upper(),clinic=clinic,contact=digest,created=now.isoformat(),
        expires=(now+timedelta(seconds=ttl)).isoformat(),ttl_seconds=ttl,
        options=[[o.id,o.label] for o in poll.options],preference_poll=mode or 'kind')
    session.update(stage='preference_kind' if mode is None else 'preference_value',selected_slot=None,
                   offer_snapshot=json.dumps(offer,separators=(',',':')))
    plan.update(build_slot_menu(poll.question,tuple((p._offer_code(offer,o.id,'select',key),o.label) for o in poll.options)))
    p._save_session(cur,clinic,digest,session)
    return poll.question

def turn(cur,clinic,digest,session,text,input_kind,*,calendar,ttl,key,plan):
    from . import family_pilot_pg as p
    def ask(mode=None):return prompt(cur,clinic,digest,session,calendar=calendar,ttl=ttl,key=key,plan=plan,mode=mode)
    if text=='PREFERENCIA' and input_kind=='text':return ask()
    offer=p._read_offer(session,clinic,digest,p._offer_now(cur))
    expected='kind' if session['stage']=='preference_kind' else None
    if (not offer or offer.get('preference_poll') not in ('kind','day','time')
            or (expected=='kind')!=(offer['preference_poll']=='kind')):return ask()
    import hmac
    choice=next((v for v,_ in offer['options'] if input_kind in ('button_reply','list_reply')
                 and hmac.compare_digest(text,p._offer_code(offer,v,'select',key))),None)
    if choice is None:return 'Escolha pela pergunta atual ou envie PREFERENCIA para mudar. Nenhuma reserva foi feita.'
    mode=offer['preference_poll']
    if mode=='kind':
        if choice in ('day','time'):return ask(choice)
        if choice!='any':raise ValueError('Invalid preference choice')
        preference=dict(mode='any',value=None)
    else:preference=dict(mode=mode,value=choice)
    return p._menu(cur,clinic,digest,session,offer_ttl_seconds=ttl,digest_key=key,reply_plan=plan,
                   _calendar=calendar,_preference=preference)
