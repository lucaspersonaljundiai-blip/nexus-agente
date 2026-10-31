"""Default-off doctor-only delivery contract; transport/resolver must be injected.

Concrete custody/Meta adapters exist separately; none is mounted by default here.
Never uses patient send flags. Dedicated connection, common session advisory lock
through claim COMMIT and bounded transport; fresh SQL transaction retains consent
and booking row locks during the attempt. No automatic retry of attempted/unknown.
"""
from dataclasses import dataclass,field
from datetime import timedelta
import hashlib,hmac,re
from .family_briefing_pg import FamilyBriefingPG,KIND
from .google_create_origin_release import occupancy_lock_key
from .family_pilot_receipts import require_schema,bind_accepted_reply,_PROVIDER

PURPOSE='fictional_three_field_preconsult_briefing'
MAX_ATTEMPT_SECONDS=5
_LOCK='SELECT pg_try_advisory_lock(hashtextextended(%s,0))'
_UNLOCK='SELECT pg_advisory_unlock(hashtextextended(%s,0))'

@dataclass(frozen=True)
class DoctorRecipient:
    clinic: str
    professional: str
    doctor_digest: str
    purpose: str
    phone: str=field(repr=False)

@dataclass(frozen=True)
class BriefingDeliveryResult:
    state: str
    persisted: bool=False
    retry_allowed: bool=False

class DoctorBriefingDelivery:
    def __init__(self,*,preparer,resolve_recipient,transport,digest_key,enabled=False):
        if (type(preparer) is not FamilyBriefingPG or not callable(resolve_recipient)
                or not callable(transport) or type(digest_key) is not bytes or len(digest_key)<32):
            raise ValueError('Explicit doctor delivery dependencies required')
        from .family_doctor_briefing_meta import DoctorMetaTemplateTransport,ProcessDoctorCustody
        if type(transport) is DoctorMetaTemplateTransport:
            resolver=getattr(resolve_recipient,'__self__',None)
            if type(resolver) is not ProcessDoctorCustody or transport.custody is not resolver:
                raise ValueError('Concrete transport requires the same bounded custody resolver')
        self.preparer=preparer;self.resolve=resolve_recipient;self.transport=transport
        self._key=digest_key;self.enabled=enabled is True
    def __repr__(self):return 'DoctorBriefingDelivery(<protected>)'

    def _current(self,cur,event,state,professional):
        actual,candidates=self.preparer.candidates_in_transaction(cur)
        if actual!=professional:raise PermissionError('Professional changed')
        matching=[(text,payload) for identity,text,payload in candidates if identity==event]
        if len(matching)!=1:raise PermissionError('Briefing no longer current')
        text,payload=matching[0]
        cur.execute("""SELECT event_digest FROM nexus_family_pilot_events
            WHERE clinic_id=%s AND reply_payload->>'type'=%s AND reply_payload->>'booking'=%s
              AND event_digest<>%s AND delivery_state IN ('attempted','unknown','accepted') LIMIT 1""",
            (self.preparer.clinic,KIND,payload['booking'],event))
        if cur.fetchone() is not None:raise PermissionError('Previous briefing attempt requires review')
        cur.execute('''SELECT sender_digest,reply_text,reply_payload,delivery_state
            FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s FOR UPDATE''',
            (self.preparer.clinic,event))
        if cur.fetchone()!=(self.preparer.doctor,text,payload,state):raise PermissionError('Prepared snapshot changed')
        cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]
        # Fail closed near consultation start; transport contract has a hard bound.
        from datetime import datetime
        if datetime.fromisoformat(payload['starts'])<=now+timedelta(seconds=MAX_ATTEMPT_SECONDS):
            raise PermissionError('Briefing delivery window closing')
        cur.execute('''SELECT authorized,consent_confirmed,valid_until,revision,approval_ref
            FROM nexus_family_doctor_briefing_policy_v1
            WHERE clinic_id=%s AND professional_id=%s AND doctor_digest=%s AND purpose=%s FOR SHARE''',
            (self.preparer.clinic,professional,self.preparer.doctor,PURPOSE))
        policy=cur.fetchone()
        if (not policy or policy[0] is not True or policy[1] is not True
                or policy[2]<=now+timedelta(seconds=MAX_ATTEMPT_SECONDS)
                or type(policy[3]) is not int or policy[3]<1 or type(policy[4]) is not str or not policy[4]):
            raise PermissionError('Doctor briefing policy unavailable')
        return text,payload,policy

    def _recipient(self,professional):
        r=self.resolve(self.preparer.clinic,professional,self.preparer.doctor,PURPOSE)
        if (type(r) is not DoctorRecipient or (r.clinic,r.professional,r.doctor_digest,r.purpose)!=
                (self.preparer.clinic,professional,self.preparer.doctor,PURPOSE)
                or type(r.phone) is not str or re.fullmatch('[0-9]{10,15}',r.phone) is None):
            raise PermissionError('Doctor recipient binding unavailable')
        actual=hmac.new(self._key,('family_contact\0'+r.clinic+'\0'+r.phone).encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(actual,r.doctor_digest):raise PermissionError('Doctor address mismatch')
        return r

    def drain_once(self):
        """At most one queued preparation; no patient sender, no exception detail."""
        if not self.enabled or not self.preparer.enabled or self.preparer.active() is not True:
            return BriefingDeliveryResult('disabled')
        try:
            with self.preparer.provider.connect() as conn,conn.cursor() as cur:
                cur.execute('''SELECT event_digest FROM nexus_family_pilot_events
                    WHERE clinic_id=%s AND sender_digest=%s AND reply_payload->>'type'=%s
                      AND delivery_state='queued' AND NOT EXISTS (
                        SELECT 1 FROM nexus_family_pilot_events previous
                        WHERE previous.clinic_id=nexus_family_pilot_events.clinic_id
                          AND previous.reply_payload->>'type'=nexus_family_pilot_events.reply_payload->>'type'
                          AND previous.reply_payload->>'booking'=nexus_family_pilot_events.reply_payload->>'booking'
                          AND previous.event_digest<>nexus_family_pilot_events.event_digest
                          AND previous.delivery_state IN ('attempted','unknown','accepted'))
                    ORDER BY recorded_at,event_digest LIMIT 1''',
                    (self.preparer.clinic,self.preparer.doctor,KIND))
                row=cur.fetchone()
            if not row:return BriefingDeliveryResult('empty',True)
            return self.deliver(row[0])
        except Exception:return BriefingDeliveryResult('unavailable')

    def deliver(self,event):
        if not self.enabled or self.preparer.active() is not True:return BriefingDeliveryResult('disabled')
        conn=None;locked=False;key=None;result=BriefingDeliveryResult('unavailable')
        try:
            if type(event) is not str or re.fullmatch('[0-9a-f]{64}',event) is None:raise ValueError()
            # Dedicated owned connection. A pool lease MUST NOT be supplied here:
            # close must release all session locks even after database errors.
            conn=self.preparer.provider.connect()
            if conn.autocommit is not False:raise PermissionError('Transaction required')
            with conn.cursor() as cur:
                cur.execute('SHOW transaction_isolation')
                if cur.fetchone()!=('read committed',):raise PermissionError()
                config,_,_=self.preparer.provider._config(cur,self.preparer.clinic)
                professional=config.practitioner.professional_id
                key=occupancy_lock_key(self.preparer.clinic,professional)
                cur.execute(_LOCK,(key,));locked=cur.fetchone()==(True,)
                if not locked:raise PermissionError('Scheduling resource busy')
                require_schema(cur)
                before=self._current(cur,event,'queued',professional)
                recipient=self._recipient(professional)
                cur.execute("UPDATE nexus_family_pilot_events SET delivery_state='attempted' WHERE clinic_id=%s AND event_digest=%s AND delivery_state='queued'",
                    (self.preparer.clinic,event))
                if cur.rowcount!=1:raise PermissionError('Already consumed')
            conn.commit()  # Lost ACK stops here. No transport and no automatic retry.
            with conn.cursor() as cur:
                current=self._current(cur,event,'attempted',professional)
                if current!=before or self._recipient(professional)!=recipient:raise PermissionError('Delivery authority changed')
                # Resolver can consume its own bounded budget. Recheck the final
                # send horizon AFTER it, so custody latency cannot cross start/expiry.
                cur.execute('SELECT CLOCK_TIMESTAMP()');send_now=cur.fetchone()[0]
                from datetime import datetime
                horizon=min(datetime.fromisoformat(current[1]['starts']),current[2][2])
                if horizon<=send_now+timedelta(seconds=MAX_ATTEMPT_SECONDS):
                    raise PermissionError('Delivery horizon elapsed during custody')
                if self.preparer.active() is not True:raise PermissionError('Supervisor paused')
                # Purpose-specific adapter gets exactly the three-field text and
                # ephemeral destination; no metadata/admin/patient records in body.
                accepted=None
                try:
                    accepted=self.transport(recipient,current[0],timeout_seconds=MAX_ATTEMPT_SECONDS)
                except Exception:pass
                if type(accepted) is not str or not _PROVIDER.fullmatch(accepted):accepted=None
                state='accepted' if accepted else 'unknown'
                if accepted:
                    bind_accepted_reply(cur,event_digest=event,clinic_id=self.preparer.clinic,
                        phone_id='1368227223044885',sender_digest=self.preparer.doctor,
                        provider_id=accepted,digest_key=self._key)
                cur.execute("UPDATE nexus_family_pilot_events SET delivery_state=%s WHERE clinic_id=%s AND event_digest=%s AND delivery_state='attempted'",
                    (state,self.preparer.clinic,event))
                if cur.rowcount!=1:raise PermissionError('Attempt state changed')
            conn.commit()
            result=BriefingDeliveryResult(state,True)
        except Exception:
            result=BriefingDeliveryResult('reconciliation_required')
        finally:
            if conn is not None:
                try:
                    conn.rollback()
                    if locked:
                        with conn.cursor() as cur:cur.execute(_UNLOCK,(key,))
                        conn.commit()
                except Exception:pass
                finally:conn.close()
        return result
