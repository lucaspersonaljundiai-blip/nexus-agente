"""Pure renderer; protected first-offer/confirmation bridges own send authority.

No network, persistence, consent assertion or send authority. Generic sender
continues rejecting this reserved plan; only exact, separately enabled bridges
can use this renderer after current custody/policy/dispatch revalidation.
"""
from datetime import datetime
import re,hashlib,hmac
from .family_waitlist_handoff_pg import canonical,payload,protocol
from .family_pilot_pg import _read_offer


def render_waitlist_plan(*,to,reply,plan,offer,digest_key,now,step):
    """Render exactly one existing plan; reject rather than text-fallback.

    Caller must supply server-owned offer/key/time. Rendering is not an
    authorization, and validates no delivery, 24h policy or current DB state.
    """
    if (type(to) is not str or re.fullmatch(r'[0-9]{10,15}',to) is None
            or type(reply) is not str or type(plan) is not dict or type(offer) is not dict
            or type(now) is not datetime or now.tzinfo is None
            or type(digest_key) is not bytes or len(digest_key)<32
            or step not in ('select','accept')):
        raise ValueError('Invalid protected waitlist render inputs')
    keys={'v','id','clinic','contact','run','operation','slot','slot_digest','created','expires',
          'ttl_seconds','options','calendar_bindings'}
    if protocol(offer)==2:keys|={'handoff_version','purpose'}
    if set(offer)!=keys or any(type(offer[k]) is not str or not 1<=len(offer[k])<=200 for k in ('clinic','run','operation','slot')):
        raise ValueError('Exact bounded waitlist offer required')
    if (type(offer['contact']) is not str or type(offer['slot_digest']) is not str
            or re.fullmatch('[0-9a-f]{64}',offer['contact']) is None or re.fullmatch('[0-9a-f]{64}',offer['slot_digest']) is None
            or len(offer['options'])!=1 or offer['options'][0][0]!=offer['slot']
            or type(offer['calendar_bindings']) is not dict or set(offer['calendar_bindings'])!={offer['slot']}
            or _read_offer({'offer_snapshot':canonical(offer)},offer['clinic'],offer['contact'],now)!=offer):
        raise ValueError('Malformed, stale or foreign waitlist plan')
    contact=hmac.new(digest_key,('family_contact\0'+offer['clinic']+'\0'+to).encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(contact,offer['contact']):raise ValueError('Destination differs from protected contact')
    expected=payload(offer,step,digest_key)
    if plan!=expected or reply!=expected['text']:
        raise ValueError('Plan, HMAC, stage or visible text differs')
    return {'messaging_product':'whatsapp','recipient_type':'individual','to':to,'type':'interactive',
            'interactive':{'type':'button','body':{'text':reply},'action':{'buttons':[
                {'type':'reply','reply':dict(expected['button'])}]}}}
