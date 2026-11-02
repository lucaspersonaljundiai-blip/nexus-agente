"""Default-OFF encrypted waitlist recipient custody, not send authority.

Only signed family ingest calls enroll AFTER its original event and explicit
JOIN commit staging, on the SAME cursor. No fake inbound event, phone lookup,
credential discovery or commit here. The separately provisioned cipher and
index key MUST belong exclusively to this domain, never Google/OAuth custody.
The host owns finite expiry deletion under separately approved ACLs.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
import re
from .google_operator_login_pg import PostgresOperatorLoginStore
from .google_oauth_pg_storage import EnvelopeCipher
from .family_pilot_pg import _digest, MOTIVE, VISIT, EXAMS, EXAM_KIND
from .family_waitlist_pg import FamilyWaitlistPG, JOIN, ROLES
from .family_waitlist_handoff_pg import fingerprint

PURPOSE = 'family-waitlist-recipient-v1'

@dataclass(frozen=True, repr=False)
class RecipientBinding:
    sender: str
    recipient_ref: str
    source_event: str
    source_time: datetime
    expires_at: datetime
    session_sha: str

class FamilyWaitlistRecipientPG:
    def __init__(self, *, waitlist, digest_key, cipher, index_key, enabled=False):
        if (type(waitlist) is not FamilyWaitlistPG or type(enabled) is not bool
                or type(digest_key) is not bytes or len(digest_key)<32
                or type(cipher) is not EnvelopeCipher or type(index_key) is not bytes
                or len(index_key)!=32 or hmac.compare_digest(index_key,digest_key)):
            raise ValueError('Independent injected waitlist custody required')
        self.waitlist,self.key,self.enabled=waitlist,digest_key,enabled
        self._store=PostgresOperatorLoginStore(waitlist.provider.connect,cipher,index_key=index_key)

    def __repr__(self): return 'FamilyWaitlistRecipientPG(<protected custody>)'

    def _locator(self,clinic,run,contact):
        return self._store._index(PURPOSE,[clinic,run,contact])

    def _key_scope(self,key_id=None):
        # Key manager provisioning must also prohibit reuse with other domains;
        # this code cannot discover or compare secrets held by other services.
        provider=self._store._cipher._provider
        key=provider.active()[1] if key_id is None else provider.get(key_id)
        if key in (self.key,self._store._index_key):
            raise PermissionError('Independent custody encryption key required')

    def _context(self,cur,clinic,run,contact):
        if (not self.enabled or clinic!=self.waitlist.clinic or run!=self.waitlist.run
                or type(contact) is not str or re.fullmatch('[0-9a-f]{64}',contact) is None):
            raise PermissionError('Current waitlist custody unavailable')
        w=self.waitlist._window(cur);configuration=self.waitlist._configuration(cur)
        # Same lock order as handoff: contact, entry, session, recipient.
        cur.execute('''SELECT role,consent_confirmed FROM nexus_family_pilot_contacts
            WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE''',(clinic,contact))
        c=cur.fetchone()
        if c is None or c[0] not in ROLES or c[1] is not True or self.waitlist._busy(cur,contact):
            raise PermissionError('Current consenting unbooked patient required')
        cur.execute('''SELECT source_event,state,config_sha FROM nexus_family_waitlist_entries
            WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s FOR UPDATE''',(clinic,run,contact))
        entry=cur.fetchone()
        if not entry or entry[1] not in ('active','prepared') or entry[2]!=configuration[2]:
            raise PermissionError('Current explicit enrollment required')
        cur.execute('''SELECT stage,motive,visit_kind,exams,exam_kind,selected_slot,offer_snapshot
            FROM nexus_family_pilot_sessions WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE''',(clinic,contact))
        session=cur.fetchone()
        if (not session or session[0]!='slots' or session[1] not in MOTIVE.values()
                or session[2] not in VISIT.values() or session[3] not in EXAMS.values()
                or (session[3]==EXAMS['1'] and session[4] not in EXAM_KIND.values())
                or session[5] is not None):
            raise PermissionError('Completed idle patient session required')
        return w,configuration,entry[0],fingerprint(list(session))

    def enroll(self,cur,*,parsed,clinic,contact,event):
        """Trusted signed-ingest hook; parsed alone is NOT signature evidence."""
        w,configuration,source_event,session=self._context(cur,clinic,self.waitlist.run,contact)
        if (type(parsed) is not dict or parsed.get('kind')!='message'
                or parsed.get('input_kind')!='text' or parsed.get('body')!=JOIN
                or type(parsed.get('sender')) is not str or re.fullmatch('[0-9]{10,15}',parsed['sender']) is None
                or _digest(self.key,'family_contact',clinic,parsed['sender'])!=contact
                or _digest(self.key,'family_pilot_event',clinic,'message',parsed['provider_id'],'')!=event
                or event!=source_event):
            raise PermissionError('Exact authenticated enrollment source required')
        stamp=parsed.get('provider_timestamp')
        if type(stamp) is not str or re.fullmatch('[1-9][0-9]{9}',stamp) is None:
            raise PermissionError('Authentic source timestamp required')
        source=datetime.fromtimestamp(int(stamp),timezone.utc);now=w['database_now']
        # Explicit JOIN must belong to this finite run; redelivery never renews.
        if not w['opens_at']<=source<=now<source+timedelta(hours=24):
            raise PermissionError('Stale or future enrollment source')
        expiry=min(w['closes_at'],source+timedelta(hours=24))
        locator=self._locator(clinic,self.waitlist.run,contact)
        data=dict(v=1,clinic=clinic,run=self.waitlist.run,contact=contact,event=event,
            sender=parsed['sender'],source_time=source.isoformat(),expires_at=expiry.isoformat(),session_sha=session)
        self._key_scope();envelope=self._store._seal(PURPOSE,locator,data)
        cur.execute('''INSERT INTO nexus_family_waitlist_recipients
            (clinic_id,run_id,contact_digest,recipient_ref,source_event,source_time,expires_at,session_sha,key_id,nonce,ciphertext)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (clinic,self.waitlist.run,contact,locator.hex(),event,source,expiry,session,*envelope))
        # Duplicate retains original expiry and ciphertext; only exact data binds.
        binding=self.resolve(cur,clinic=clinic,run=self.waitlist.run,contact=contact)
        if (binding.source_event!=event or binding.source_time!=source or binding.expires_at!=expiry
                or binding.sender!=parsed['sender']):
            raise PermissionError('Enrollment cannot replace recipient custody')
        if self.waitlist._configuration(cur)!=configuration:
            raise PermissionError('Enrollment authority changed')
        return binding.recipient_ref

    def resolve(self,cur,*,clinic,run,contact):
        """Internal dispatch only: current patient/run/session -> sealed recipient.

        Not a general directory and never accepts a raw destination argument.
        Returning a recipient grants no transport/template/send authorization.
        """
        w,configuration,event,session=self._context(cur,clinic,run,contact)
        locator=self._locator(clinic,run,contact)
        cur.execute('''SELECT recipient_ref,source_event,source_time,expires_at,session_sha,key_id,nonce,ciphertext
            FROM nexus_family_waitlist_recipients WHERE clinic_id=%s AND run_id=%s AND contact_digest=%s FOR UPDATE''',
            (clinic,run,contact))
        row=cur.fetchone()
        if (row is None or row[0]!=locator.hex() or row[1]!=event or row[4]!=session
                or not w['opens_at']<=row[2]<=w['database_now']<min(row[3],w['closes_at'],row[2]+timedelta(hours=24))):
            raise PermissionError('Finite current recipient custody required')
        self._key_scope(row[5]);data=self._store._open(PURPOSE,locator,row[5:])
        if (type(data) is not dict or set(data)!={'v','clinic','run','contact','event','sender','source_time','expires_at','session_sha'}
                or data['v']!=1 or data['clinic']!=clinic or data['run']!=run or data['contact']!=contact
                or data['event']!=event or data['source_time']!=row[2].isoformat()
                or data['expires_at']!=row[3].isoformat() or data['session_sha']!=session
                or type(data['sender']) is not str or re.fullmatch('[0-9]{10,15}',data['sender']) is None
                or _digest(self.key,'family_contact',clinic,data['sender'])!=contact):
            raise PermissionError('Recipient envelope binding differs')
        final=self.waitlist._window(cur)
        if (self.waitlist._configuration(cur)!=configuration
                or not final['database_now']<min(row[3],final['closes_at'],row[2]+timedelta(hours=24))):
            raise PermissionError('Recipient authority changed')
        return RecipientBinding(data['sender'],row[0],event,row[2],row[3],session)
