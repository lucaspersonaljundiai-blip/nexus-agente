"""Same-cursor local READ authority snapshot. No connection or grants created.

The host supplies a previously authenticated operator session, existing key
custody and an approved six-field binding. Checks are one PostgreSQL statement
snapshot, not a lock/lease against concurrent revocation or provider requests.
Missing local policy, session, token, privileges or schema fails closed. Google
can revoke a token independently; only the provider can report that revocation.
"""
from datetime import timedelta
import json
from zoneinfo import ZoneInfo
from .family_calendar_provider_pg import ApprovedConfiguration
from .google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository, _text as policy_text
from .google_oauth_backend_http import VerifiedAccountBinding
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver, COOKIE_NAME, _TOKEN, _COOKIE_NAME
from .google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage, _binding, _digest, _unique_object
from .google_operator_calendar_reader import GoogleOperatorCalendarReader, _aware
from .google_operator_login import session_digest
from .google_operator_login_pg import PostgresOperatorLoginStore, _session

_READ='https://www.googleapis.com/auth/calendar.events.readonly'
_SQL='''SELECT s.subject_hash,s.expires_at,s.revoked,s.key_id,s.nonce,s.ciphertext,
 p.clinic_hash,p.active,p.key_id,p.nonce,p.ciphertext,
 pol.revision,CASE WHEN pol.valid_until='infinity'::timestamptz
 THEN s.expires_at ELSE pol.valid_until END,
 pol.read_authorized,pol.clinic_consented,pol.paused,pol.revoked,
 pol.key_id,pol.nonce,pol.ciphertext,t.key_id,t.nonce,t.ciphertext,clock_timestamp()
 FROM nexus_operator_v1.sessions s
 JOIN nexus_operator_v1.principals p ON p.subject_hash=s.subject_hash
 JOIN nexus_calendar_policy_v1.policies pol ON pol.binding_hash=%s
 JOIN nexus_oauth_v1.tokens t ON t.binding_hash=%s
 WHERE s.session_hash=%s AND NOT EXISTS
 (SELECT 1 FROM nexus_oauth_v1.enrollment_locks l WHERE l.binding_hash=t.binding_hash)'''


def _cookie_digest(environ):
    raw=environ.get('HTTP_COOKIE')
    if (type(raw) is not str or not 1<=len(raw)<=8192 or
            any(ord(c)<32 or ord(c)>126 for c in raw)): raise ValueError()
    parts=raw.split(';');cookies={}
    if len(parts)>64: raise ValueError()
    for part in parts:
        name,separator,value=part.strip(' ').partition('=')
        if (not separator or not _COOKIE_NAME.fullmatch(name) or name in cookies
                or any(c in value for c in (',','"','\\',' '))): raise ValueError()
        cookies[name]=value
    token=cookies.get(COOKIE_NAME)
    if type(token) is not str or not _TOKEN.fullmatch(token): raise ValueError()
    return session_digest(token)


class CurrentOperatorReadAuthority:
    """Short-lived, session-bound capability for an already authenticated host.

    Construction resolves the current session BEFORE any caller transaction.
    Only its digest and encrypted-record context remain in memory; never log it.
    Use the same protected database/key custody as the reader and provider.
    """
    def __init__(self, *, reader, environ, binding, connect, cipher, index_key, clock, enabled=False):
        if (enabled is not True or type(reader) is not GoogleOperatorCalendarReader
                or reader._enabled is not True or type(reader._resolve) is not GoogleOAuthOperatorSessionResolver
                or type(environ) is not dict or type(binding) is not tuple or len(binding)!=6
                or any(type(v) is not str or not 1<=len(v)<=512 for v in binding)
                or not callable(connect) or type(cipher) is not EnvelopeCipher
                or type(index_key) is not bytes or len(index_key)!=32 or not callable(clock)):
            raise ValueError('Explicit protected READ authority required')
        policy_store=getattr(reader._policy,'__self__',None)
        vault=getattr(reader._credential,'__self__',None)
        session_store=getattr(reader._resolve._load,'__self__',None)
        if (type(policy_store) is not PostgresCalendarReadPolicyRepository
                or type(vault) is not PostgresOAuthStorage or vault.identity_profile_enabled is not True
                or type(session_store) is not PostgresOperatorLoginStore
                or any(item._connect != connect or item._cipher is not cipher or item._index_key != index_key
                       for item in (policy_store,vault,session_store))):
            raise ValueError('Shared protected READ custody required')
        context=reader._resolve(environ)
        if (context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)!=binding[:4]:
            raise ValueError('Authenticated READ binding required')
        self._context=context
        self._reader=reader
        self._binding=binding
        self._digest=_cookie_digest(environ)
        self._store=PostgresOperatorLoginStore(connect,cipher,index_key=index_key)
        self._cipher,self._index,self._clock=cipher,index_key,clock

    def __repr__(self): return 'CurrentOperatorReadAuthority(<protected snapshot>)'

    def __call__(self, cur, config, binding):
        try:
            if type(config) is not ApprovedConfiguration or binding!=self._binding: raise ValueError()
            ctx=self._context;operator,clinic,calendar,subject,professional,unit=binding
            if (config.clinic_id,config.calendar_id,config.practitioner.professional_id,config.unit_id)!=(clinic,calendar,professional,unit):
                raise ValueError()
            cur.execute('SHOW transaction_isolation')
            if cur.fetchone()!=('read committed',): raise ValueError()
            policy_hash=_digest(self._index,'calendar-read-policy-binding',[operator,clinic,calendar,subject])
            vault_hash=_binding(VerifiedAccountBinding(clinic,calendar,subject),self._index)
            cur.execute(_SQL,(policy_hash,vault_hash,self._digest))
            row=cur.fetchone()
            if row is None or len(row)!=24: raise ValueError()
            db_now=_aware(row[23]);start=_aware(self._clock())
            if start<db_now: raise ValueError()
            subject_hash=self._store._index('subject',['https://accounts.google.com',subject])
            clinic_hash=self._store._index('clinic',[clinic])
            if (bytes(row[0])!=subject_hash or row[2] is not False or row[7] is not True
                    or bytes(row[6])!=clinic_hash or not _aware(row[1])>start): raise ValueError()
            session=_session(self._store._open('operator-session',self._digest,row[3:6]))
            principal=self._store._open('operator-principal',subject_hash,row[8:11])
            if (session.context!=ctx or session.revoked is not False or session.google_link_authorized is not True
                    or _aware(session.authenticated_at)>db_now or session.context.expires_at!=row[1]
                    or type(principal) is not dict or set(principal)!={'issuer','subject','operator_id','clinic_id','calendar_id','google_link_authorized'}
                    or principal!={'issuer':'https://accounts.google.com','subject':subject,'operator_id':operator,
                                   'clinic_id':clinic,'calendar_id':calendar,'google_link_authorized':True}): raise ValueError()
            if (type(row[11]) is not int or row[11]<1 or
                    any(type(x) is not bool for x in row[13:17]) or
                    tuple(row[13:17])!=(True,True,False,False) or not _aware(row[12])>start): raise ValueError()
            policy=json.loads(self._cipher.open('calendar-read-policy',policy_hash,row[17:20]),object_pairs_hook=_unique_object)
            expected={'operator_id':operator,'clinic_id':clinic,'calendar_id':calendar,'google_account':subject,
                      'professional_id':professional,'unit_id':unit}
            if (type(policy) is not dict or set(policy)!=set(expected)|{'calendar_timezone'}
                    or any(policy_text(policy[k])!=v for k,v in expected.items())): raise ValueError()
            ZoneInfo(policy_text(policy['calendar_timezone']))
            token=json.loads(self._cipher.open('tokens',vault_hash,row[20:23]),object_pairs_hook=_unique_object)
            if (type(token) is not dict or set(token)!={'clinic_id','calendar_id','google_account','access_token','refresh_token','expires_at','granted_scopes'}
                    or any(token[k]!=v for k,v in (('clinic_id',clinic),('calendar_id',calendar),('google_account',subject)))
                    or token['granted_scopes']!=[_READ,'openid']
                    or any(type(token[k]) is not str or not 32<=len(token[k])<=4096
                           or any(not 33<=ord(c)<=126 for c in token[k]) for k in ('access_token','refresh_token'))): raise ValueError()
            from datetime import datetime
            expiry=_aware(datetime.fromisoformat(token['expires_at']))
            end=_aware(self._clock())
            if (end<start or end>=min(_aware(row[1]),_aware(row[12]))
                    or end+timedelta(minutes=2)>=expiry): raise ValueError()
            return True
        except Exception:
            return False
