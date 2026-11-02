"""Opt-in cancellation in the existing signed ingest, supervisor and outbox.

No runtime DDL or I/O at import. Supports a first cancellation or explicitly
enabled reschedule of a v3 CREATE, and cancellation of that first destination.
A second reschedule remains unsupported. An uncertain claim/mutation is never retried, including on redelivery.
The cancellation table/API names remain for backward compatibility; snapshot
target data selects reschedule and is covered by the same confirmation HMAC.
"""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import secrets

from . import google_create_origin_release as origin
from . import google_shared_occupancy_projection as projection
from .calendar_write_candidate import WriteIntent
from .family_calendar_write_pg import _decode
from .family_pilot_buttons import build_slot_confirmation
from .family_role_policy import role_allowed
from .pilot_cancel_worker_v3 import CancelCommand, CancelProgress, PilotCancelWorkerV3
from .family_cancel_notice_pg import FamilyCancelNoticePG
from .pilot_occupancy_evidence_v3 import OccupancyV3
from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _now(cur):
    cur.execute('SELECT CLOCK_TIMESTAMP()')
    return cur.fetchone()[0]


def _reference(cur, binding, *, allow_rescheduled=False):
    i=binding.intent
    row,_=origin._read(cur,'SELECT '+','.join(origin._ORIGIN_COLUMNS)+
        ' FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s FOR UPDATE',
        (i.clinic_id,i.booking_id),origin._ORIGIN_COLUMNS)
    origin._same_values((row['state'],row['event_id'],row['occupancy_version']),('applied',i.event_id,3))
    if allow_rescheduled and row['occupancy_state']=='superseded':
        origin._same_values((row['occupancy_revision'],),(2,))
    else:origin._same_values((row['occupancy_state'],row['occupancy_revision']),('held',1))
    data,sha=projection._create(dict(row,booking_id=i.booking_id,occupancy_version=2),i.clinic_id)
    fields={k:row[k] for k in ('confirmation_ref','execution_id','execution_fence',
        'occupancy_revision','professional_id','event_id','starts_at','ends_at',
        'buffer_before_seconds','buffer_after_seconds','buffer_policy_revision',
        'buffer_policy_digest','occupancy_digest')}
    fields['occupancy_revision']=1
    ref=origin.CreateOriginClaimReferenceV1(clinic_id=i.clinic_id,booking_id=i.booking_id,
        confirmation_sha256=sha,calendar_id=i.calendar_id,unit_id=i.unit_id,
        service_id=data['service_id'],occupancy_version=3,**fields)
    projection._matches_origin(dict(row,booking_id=i.booking_id,occupancy_version=2),data,sha,
                               replace(ref,occupancy_version=2))
    ev=OccupancyV3(i.clinic_id,i.professional_id,i.calendar_id,i.unit_id,ref.service_id,
        i.booking_id,ref.buffer_policy_revision,i.start,i.end,ref.buffer_before_seconds,ref.buffer_after_seconds)
    if (data['patient_ref']!=binding.contact_digest or data['confirmation_ref']!=binding.source_event_digest
            or (ref.starts_at,ref.ends_at)!=(i.start,i.end)
            or ev.buffer_digest()!=ref.buffer_policy_digest or ev.occupancy_digest()!=ref.occupancy_digest):
        raise PermissionError('CREATE provenance mismatch')
    return ref


def stage_initial_booking(cur,binding,outcome):
    """Called after CREATE owner finalization, on the SAME ingest journal cursor."""
    if outcome.state!='applied':return
    ref=_reference(cur,binding)
    origin._number(ref.occupancy_version,3,3)
    values=dict(clinic=ref.clinic_id,booking=ref.booking_id,calendar=ref.calendar_id,
        professional=ref.professional_id,unit=ref.unit_id,event=ref.event_id,
        starts=ref.starts_at,ends=ref.ends_at,etag=outcome.etag,active=True,pending=None,
        revision=0,occupancy_version=3,service_id=ref.service_id,
        buffer_before_seconds=ref.buffer_before_seconds,buffer_after_seconds=ref.buffer_after_seconds,
        buffer_policy_revision=ref.buffer_policy_revision,buffer_policy_digest=ref.buffer_policy_digest,
        occupancy_digest=ref.occupancy_digest,origin_claim_reference=origin._canonical(ref))
    cur.execute('INSERT INTO morpheus_changes_v1.bookings ('+','.join(values)+') VALUES ('+
                ','.join('%s' for _ in values)+') RETURNING booking',tuple(values.values()))
    origin._same_values(cur.fetchone(),(ref.booking_id,))


class FamilyCancelIntegrationPG:
    def __init__(self, *, provider, factory, enabled=False,reschedule_enabled=False,cancel_enabled=True,run_window_required=False):
        from .family_calendar_provider_pg import FamilyCalendarProviderPG
        from .family_operator_write_factory import OperatorWriteCandidateFactory
        if (enabled is not True or type(provider) is not FamilyCalendarProviderPG
                or type(factory) is not OperatorWriteCandidateFactory or factory._provider is not provider):
            raise ValueError('Protected cancellation composition required')
        if type(reschedule_enabled) is not bool or type(cancel_enabled) is not bool:raise ValueError()
        if type(run_window_required) is not bool:raise ValueError()
        self.run_window_required=run_window_required
        self.provider,self.factory=provider,factory
        self.reschedule_enabled=reschedule_enabled
        self.cancel_enabled=cancel_enabled
        self._refresh=None  # Mounted only by the existing supervised host.
        self.factory._cancel_enabled=cancel_enabled
        self.factory._reschedule_enabled=reschedule_enabled

    def _run_window(self,cur,clinic,snapshot=None):
        if not getattr(self,'run_window_required',False):return None
        from .family_pilot_window import locked_current_window
        window=locked_current_window(cur,clinic)
        if (window['duration_seconds']!=7200 or not window['run_id']
                or not window['opens_at']<=window['database_now']<window['closes_at']):
            raise PermissionError('Current approved run required')
        expected=dict(run_id=window['run_id'],opens_at=window['opens_at'].isoformat(),closes_at=window['closes_at'].isoformat())
        if snapshot is not None and snapshot.get('run')!=expected:
            raise PermissionError('Confirmation belongs to another run')
        return window

    def _policy(self, *, executing=False,operation='cancel'):
        if operation=='reschedule' and not getattr(self,'reschedule_enabled',False):raise PermissionError('Reschedule disabled')
        if operation=='cancel' and not getattr(self,'cancel_enabled',True):raise PermissionError('Cancel disabled')
        return self.factory.check_ready(operation=operation,require_execution=executing)[0]

    def _episodes(self):
        return getattr(self.provider, 'episodes_enabled', False) is True

    def _booking(self,cur,clinic,contact,*,booking_id=None):
        # Current selection and historical operation recovery are deliberately
        # separate. Never infer an old command's booking from today's patient.
        extra = ''
        params = (clinic,contact)
        if booking_id is not None:
            extra = ' AND j.booking_id=%s'
            params += (booking_id,)
        elif self._episodes():
            extra = """ AND EXISTS (SELECT 1 FROM morpheus_changes_v1.bookings current_booking
                WHERE current_booking.clinic=j.clinic_id AND current_booking.booking=j.booking_id
                  AND current_booking.active=TRUE AND current_booking.pending IS NULL)"""
        cur.execute('''SELECT j.binding_json,j.state,j.event_id,j.etag,b.confirmation_event_digest,
            b.confirmation_offer_snapshot,c.consent_confirmed,c.role
            FROM nexus_family_calendar_writes j
            JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
              AND b.contact_digest=j.contact_digest AND b.slot_id=j.slot_id
              AND b.confirmation_event_digest=j.source_event_digest
            JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id AND c.contact_digest=j.contact_digest
            WHERE j.clinic_id=%s AND j.contact_digest=%s'''+extra+' FOR UPDATE OF j,b,c',params)
        row=cur.fetchone()
        if row is None or cur.fetchone() is not None:raise PermissionError('One current booking required')
        binding=_decode(row[0]);i=binding.intent
        if ((i.clinic_id,binding.contact_digest)!=(clinic,contact) or row[1:3]!=('applied',i.event_id)
                or row[4]!=binding.source_event_digest or _sha(row[5])!=binding.offer_sha256
                or row[6] is not True or not role_allowed(row[7])
                or (booking_id is not None and i.booking_id!=booking_id)):
            raise PermissionError('Current patient provenance required')
        return binding,row[3],row[7]

    def _snapshot(self,cur,clinic,contact):
        binding,etag,role=self._booking(cur,clinic,contact)
        ref=_reference(cur,binding,allow_rescheduled=True)
        book,_=origin._read(cur,'SELECT '+','.join(origin._BOOK_COLUMNS)+
            ' FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE',
            (clinic,ref.booking_id),origin._BOOK_COLUMNS)
        expected=dict(calendar=ref.calendar_id,professional=ref.professional_id,unit=ref.unit_id,
            event=ref.event_id,etag=etag,active=True,pending=None,revision=0,occupancy_version=3,
            origin_claim_reference=origin._canonical(ref),occupancy_digest=ref.occupancy_digest,
            **dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                        'buffer_policy_revision','buffer_policy_digest'),origin._source_values(ref))))
        data=dict(origin=origin._canonical(ref),etag=etag,role=role)
        if type(book['revision'])is int and book['revision']==1:
            current=OccupancyV3(clinic,ref.professional_id,ref.calendar_id,ref.unit_id,ref.service_id,
                ref.booking_id,book['buffer_policy_revision'],book['starts'],book['ends'],book['buffer_before_seconds'],book['buffer_after_seconds'])
            from .pilot_cancel_finalize_v3 import _current_rescheduled
            _current_rescheduled(cur,ref,current,pending=None,etag=book['etag'])
            cur.execute('SELECT occupancy_release_json FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s',(clinic,ref.booking_id))
            data.update(etag=book['etag'],booking_revision=1,current=current.data(),first_change=cur.fetchone()[0])
        else:
            for key,value in expected.items():origin._same_values((book[key],),(value,))
        window=self._run_window(cur,clinic)
        if window is not None:
            cur.execute('SELECT recorded_at FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s',
                (clinic,binding.source_event_digest,contact))
            evidence=cur.fetchone()
            if evidence is None or not window['opens_at']<=evidence[0]<window['closes_at']:
                raise PermissionError('CREATE evidence belongs to another run')
            data['run']=dict(run_id=window['run_id'],opens_at=window['opens_at'].isoformat(),closes_at=window['closes_at'].isoformat())
        return _json(data),binding

    @staticmethod
    def _button(key,clinic,contact,challenge,snapshot,action):
        return 'NXS1.'+hmac.new(key,_json(['cancel-v3',clinic,contact,challenge,snapshot,action]).encode(),
                              hashlib.sha256).hexdigest()

    def turn(self,cur,*,scope,clinic,contact,text,input_kind,event_digest,digest_key,reply_plan,pending):
        """Only invoked by signed ingest after contact consent/window validation."""
        if not (text in ('CANCELAR','REMARCAR') and input_kind=='text' or input_kind=='button_reply'):
            return None
        scope.begin(cur)
        window=self._run_window(cur,clinic)
        if text=='REMARCAR' and input_kind=='text' and not getattr(self,'reschedule_enabled',False):return None
        now=_now(cur)
        episode_booking = None
        if self._episodes():
            episode_booking = self._booking(cur,clinic,contact)[0].intent.booking_id
        episode_where = ' AND booking_id=%s' if episode_booking is not None else ''
        episode_args = (episode_booking,) if episode_booking is not None else ()
        if text in ('CANCELAR','REMARCAR') and input_kind=='text':
            policy=self._policy(operation='reschedule' if text=='REMARCAR' else 'cancel')
            snapshot,binding=self._snapshot(cur,clinic,contact)
            if text=='REMARCAR':
                from .family_reschedule_target_pg import choose_target
                data=json.loads(snapshot)
                if data.get('booking_revision',0)!=0:raise PermissionError('Only one reschedule supported')
                ref=projection._decode(origin.CreateOriginClaimReferenceV1,data['origin'])
                data['target']=choose_target(scope,cur,ref).data()
                snapshot=_json(data)
            revision=json.loads(snapshot).get('booking_revision',0)
            challenge=secrets.token_hex(16)
            expires=min(now+timedelta(minutes=5),policy.valid_until,self.factory._authority._context.expires_at)
            if window is not None:expires=min(expires,window['closes_at'])
            cur.execute('''SELECT confirmation_event FROM nexus_family_cancel_confirmations
                WHERE clinic_id=%s AND contact_digest=%s AND booking_revision=%s'''+episode_where+' FOR UPDATE',(clinic,contact,revision)+episode_args)
            previous=cur.fetchone()
            if previous and previous[0] is not None:
                return 'Solicitacao de alteracao ja registrada. Aguarde a verificacao.'
            episode_column = ',booking_id' if episode_booking is not None else ''
            episode_value = ',%s' if episode_booking is not None else ''
            cur.execute(f'''INSERT INTO nexus_family_cancel_confirmations
                (clinic_id,contact_digest,booking_revision,challenge,snapshot_json,requested_event,expires_at{episode_column})
                VALUES (%s,%s,%s,%s,%s,%s,%s{episode_value})
                ON CONFLICT (clinic_id,contact_digest,booking_revision{episode_column}) DO UPDATE SET challenge=EXCLUDED.challenge,
                  snapshot_json=EXCLUDED.snapshot_json,requested_event=EXCLUDED.requested_event,
                  expires_at=EXCLUDED.expires_at WHERE nexus_family_cancel_confirmations.confirmation_event IS NULL''',
                (clinic,contact,revision,challenge,snapshot,event_digest,expires)+episode_args)
            if cur.rowcount!=1:raise PermissionError('Cancellation challenge changed')
            displayed=json.loads(snapshot).get('current',{}).get('start',binding.intent.start.isoformat())
            body=('Remarcar o agendamento de teste de '+binding.intent.start.isoformat()+' para '+data['target']['start']+'?'
                  if text=='REMARCAR' else 'Cancelar o agendamento de teste de '+displayed+'?')
            reply_plan.update(build_slot_confirmation(body,
                self._button(digest_key,clinic,contact,challenge,snapshot,'confirm'),
                self._button(digest_key,clinic,contact,challenge,snapshot,'back')))
            return body
        if input_kind!='button_reply':return None
        cur.execute('''SELECT challenge,snapshot_json,expires_at,confirmation_event FROM nexus_family_cancel_confirmations
            WHERE clinic_id=%s AND contact_digest=%s'''+episode_where+' ORDER BY booking_revision DESC LIMIT 1 FOR UPDATE',(clinic,contact)+episode_args)
        row=cur.fetchone()
        if row is None:return None
        challenge,snapshot,expires,confirmed=row
        data=json.loads(snapshot)
        if episode_booking is not None:
            selected_ref=projection._decode(origin.CreateOriginClaimReferenceV1,data['origin'])
            if (selected_ref.clinic_id,selected_ref.booking_id)!=(clinic,episode_booking):
                raise PermissionError('Confirmation belongs to another episode')
        revision=data.get('booking_revision',0)
        if type(revision)is not int or revision not in (0,1):raise PermissionError('Unsupported confirmation revision')
        self._run_window(cur,clinic,data)
        self._policy(operation='reschedule' if 'target' in data else 'cancel')
        if confirmed is not None:return 'Solicitacao de alteracao ja registrada. Aguarde a verificacao.'
        if not now<expires:return 'Confirmacao expirada. Solicite a alteracao novamente.'
        if hmac.compare_digest(text,self._button(digest_key,clinic,contact,challenge,snapshot,'back')):
            if episode_booking is not None:
                # Keep unconfirmed historical challenges too; expiry is not
                # release evidence and cannot permit a successor by itself.
                cur.execute('UPDATE nexus_family_cancel_confirmations SET expires_at=LEAST(expires_at,CLOCK_TIMESTAMP()) WHERE clinic_id=%s AND contact_digest=%s AND booking_revision=%s AND confirmation_event IS NULL'+episode_where,(clinic,contact,revision)+episode_args)
            else:
                cur.execute('DELETE FROM nexus_family_cancel_confirmations WHERE clinic_id=%s AND contact_digest=%s AND booking_revision=%s AND confirmation_event IS NULL',(clinic,contact,revision))
            return 'Agendamento mantido.'
        if not hmac.compare_digest(text,self._button(digest_key,clinic,contact,challenge,snapshot,'confirm')):
            return 'Esse botao nao vale mais. Solicite a alteracao novamente.'
        current,_=self._snapshot(cur,clinic,contact)
        if 'target' in data:
            from .family_reschedule_target_pg import choose_target,decode_target
            ref=projection._decode(origin.CreateOriginClaimReferenceV1,data['origin'])
            target=choose_target(scope,cur,ref,expected=decode_target(data['target']))
            current=_json(dict(json.loads(current),target=target.data()))
        if current!=snapshot:raise PermissionError('Reservation changed; new confirmation required')
        confirmation=_sha(_json(['cancel-confirmation-v3',clinic,contact,challenge,snapshot,event_digest]))
        operation=_sha(_json(['cancel-operation-v3',clinic,contact,challenge]))
        cur.execute('''UPDATE nexus_family_cancel_confirmations SET confirmation_event=%s,
            confirmation_digest=%s,operation_id=%s WHERE clinic_id=%s AND contact_digest=%s
            AND booking_revision=%s AND challenge=%s AND confirmation_event IS NULL'''+episode_where,
            (event_digest,confirmation,operation,clinic,contact,revision,challenge)+episode_args)
        if cur.rowcount!=1:raise PermissionError('Cancellation confirmation consumed')
        pending.update(clinic=clinic,contact=contact,event=event_digest,operation=operation,
                       expires=expires.isoformat(),role=json.loads(snapshot)['role'])
        return ''

    def _load(self,cur,clinic,contact,operation,*,executing=False):
        self.provider._config(cur,clinic)
        episode_column=',booking_id' if self._episodes() else ''
        cur.execute(f'''SELECT snapshot_json,confirmation_event,confirmation_digest,expires_at,challenge{episode_column}
            FROM nexus_family_cancel_confirmations WHERE clinic_id=%s AND contact_digest=%s
            AND operation_id=%s FOR UPDATE''',(clinic,contact,operation))
        row=cur.fetchone()
        if row is None or cur.fetchone() is not None:raise PermissionError('Confirmed cancellation required')
        snapshot,event,digest,expiry,challenge=row[:5]
        expected=_sha(_json(['cancel-confirmation-v3',clinic,contact,challenge,snapshot,event]))
        if (digest!=expected or operation!=_sha(_json(['cancel-operation-v3',clinic,contact,challenge]))):
            raise PermissionError('Confirmation binding mismatch')
        data=json.loads(snapshot)
        self._run_window(cur,clinic,data)
        ref=projection._decode(origin.CreateOriginClaimReferenceV1,data['origin'])
        if self._episodes() and row[5]!=ref.booking_id:
            raise PermissionError('Stored confirmation episode differs')
        from .family_reschedule_target_pg import decode_target
        target=decode_target(data['target']) if 'target' in data else None
        current=decode_target(data['current']) if 'current' in data else None
        if current is not None:
            if data.get('booking_revision')!=1 or type(data.get('booking_revision'))is not int or target is not None:raise PermissionError('Only current cancellation supported')
            cur.execute('SELECT occupancy_release_json FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s',(clinic,ref.booking_id))
            if cur.fetchone()!=(data.get('first_change'),):raise PermissionError('First change evidence changed')
        elif data.get('booking_revision',0)!=0:raise PermissionError('Unsupported booking revision')
        self._policy(executing=executing,operation='reschedule' if target else 'cancel')
        intent=WriteIntent(ref.clinic_id,ref.calendar_id,ref.professional_id,ref.unit_id,ref.booking_id,
                           operation,'reschedule' if target else 'cancel',target.start if target else current.start if current else ref.starts_at,target.end if target else current.end if current else ref.ends_at,data['etag'])
        binding,etag,role=self._booking(cur,clinic,contact,**({'booking_id':ref.booking_id} if self._episodes() else {}))
        if (binding.intent.booking_id!=ref.booking_id or binding.intent.event_id!=ref.event_id
                or (current is None and etag!=intent.expected_etag) or role!=data['role'] or clinic!=ref.clinic_id):
            raise PermissionError('Current owner mismatch')
        return CancelCommand(ref,intent,event,digest,target,current),expiry,role

    def run_once(self,*,clinic,contact,operation):
        selected_after=None
        with self.provider(clinic,contact) as scope:
            with self.provider.connect() as conn, closing(conn.cursor()) as cur:
                scope.begin(cur)
                command,expiry,role=self._load(cur,clinic,contact,operation,executing=True)
                if command.target:
                    cur.execute('SELECT operation_id FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s',
                                (clinic,operation))
                    if cur.fetchone() is not None:return CancelProgress('reconciliation_required',False)
                    cur.execute('SELECT recorded_at FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s',
                                (clinic,command.confirmation_reference,contact))
                    row=cur.fetchone()
                    if row is None or not row[0]<=_now(cur)<expiry:raise PermissionError('Selection expired')
                    selected_after=row[0]
        if command.target:
            # Both the common authority and SQL transaction have closed before READ.
            try:
                refresh=getattr(self,'_refresh',None)
                if not callable(refresh):raise PermissionError('Supervised READ not mounted')
                evidence=refresh(clinic,self.factory._can_execute)
                with self.provider(clinic,contact) as scope:
                    with self.provider.connect() as conn, closing(conn.cursor()) as cur:
                        scope.begin(cur)
                        loaded,expiry,_=self._load(cur,clinic,contact,operation,executing=True)
                        if loaded!=command or _now(cur)>=expiry:raise PermissionError('Selection changed during READ')
                        from .family_reschedule_target_pg import choose_target
                        choose_target(scope,cur,command.origin,expected=command.target,
                                      after=selected_after,evidence_id=evidence)
            except Exception:
                return CancelProgress('reconciliation_required',False)
        @contextmanager
        def authority(cmd):
            with self.provider(clinic,contact) as scope:
                def check(cur,current,phase):
                    scope.begin(cur)
                    loaded,expiry,_=self._load(cur,clinic,contact,operation,executing=True)
                    if loaded!=current or current!=command or _now(cur)>=expiry:return False
                    ref=current.origin
                    book,_=origin._read(cur,'SELECT '+','.join(origin._BOOK_COLUMNS)+
                        ' FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE',
                        (clinic,ref.booking_id),origin._BOOK_COLUMNS)
                    expected_pending=None if phase=='prepare' else operation
                    expected_revision=1 if current.current is not None else 0
                    if (book['active'] is not True or type(book['revision']) is not int or book['revision']!=expected_revision
                            or book['pending']!=expected_pending or book['etag']!=current.intent.expected_etag
                            or book['origin_claim_reference']!=origin._canonical(ref)
                            or _reference(cur,self._booking(cur,clinic,contact)[0],allow_rescheduled=current.current is not None)!=ref):return False
                    if current.current is not None:
                        from .pilot_cancel_finalize_v3 import _current_rescheduled
                        _current_rescheduled(cur,ref,current.current,pending=expected_pending,etag=current.intent.expected_etag)
                    if current.target:
                        from .family_reschedule_target_pg import choose_target
                        if choose_target(scope,cur,ref,expected=current.target,
                                pending_operation=None if phase=='prepare' else operation,
                                after=selected_after)!=current.target:return False
                    # Complete projection recomputes every occupancy field and fingerprint.
                    read_occupancy_v3_in_transaction(cur,clinic_id=clinic,professional_id=ref.professional_id,enabled=True)
                    cur.execute('''SELECT sender_digest,reply_text,reply_payload,delivery_state FROM nexus_family_pilot_events
                        WHERE clinic_id=%s AND event_digest=%s FOR UPDATE''',(clinic,current.confirmation_reference))
                    return cur.fetchone()==(contact,'',None,'none')
                yield check
        notice=FamilyCancelNoticePG(contact_digest=contact,allowed_roles=(role,),enabled=True)
        def stage_notice(cur,command):
            if notice(cur,command) is not True:raise PermissionError('Applied notice required')
            release=getattr(self,'_waitlist_release',None)
            if release is not None:release(cur,command)
            return True
        return PilotCancelWorkerV3(connect=self.provider.connect,authority=authority,
            candidate_factory=self.factory,stage_notice=stage_notice,enabled=True,
            stage_claim_notice=getattr(self,'_briefing_invalidate',None)).run_once(command)

    def current(self,entry,state):
        clinic,contact,operation=entry['clinic'],entry['contact'],entry['operation']
        if state=='applied':
            result=self.recover(clinic=clinic,contact=contact,operation=operation)
            if result.state!='applied' or not result.persisted:
                raise PermissionError('Cancellation outcome unavailable')
        with self.provider(clinic,contact) as scope:
            with self.provider.connect() as conn, closing(conn.cursor()) as cur:
                scope.begin(cur)
                cmd,expiry,role=self._load(cur,clinic,contact,operation)
                if (cmd.confirmation_reference!=entry['event'] or role!=entry['role']
                        or _now(cur)>=expiry):raise PermissionError('Cancellation handoff unavailable')

    def doctor_view(self,cur,clinic,contact):
        """Current authenticated read model; never display initial slot as current."""
        cur.execute('SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s',
                    (clinic,contact))
        if cur.fetchone()!=('MEDICO',True):raise PermissionError('Doctor consent required')
        config,_,_=self.provider._config(cur,clinic)
        authority=getattr(self.provider,'_current_read_authority',None)
        if authority is None or authority(cur,config,authority._binding) is not True:
            raise PermissionError('Current READ authority required')
        holds=read_occupancy_v3_in_transaction(cur,clinic_id=clinic,
            professional_id=config.practitioner.professional_id,enabled=True)
        cur.execute('''SELECT b.booking,b.starts,b.ends,b.active,b.pending,b.revision,f.role
            FROM morpheus_changes_v1.bookings b
            JOIN nexus_family_calendar_writes j ON j.clinic_id=b.clinic AND j.booking_id=b.booking
            JOIN nexus_family_pilot_bookings f ON f.clinic_id=j.clinic_id AND f.slot_id=j.slot_id
              AND f.contact_digest=j.contact_digest AND f.confirmation_event_digest=j.source_event_digest
            WHERE b.clinic=%s AND b.professional=%s AND b.calendar=%s AND b.unit=%s
              AND j.state='applied' ORDER BY b.starts,b.booking LIMIT 1001''',
            (clinic,config.practitioner.professional_id,config.calendar_id,config.unit_id))
        rows=cur.fetchmany(1001)
        if len(rows)>1000:raise PermissionError('Read model limit exceeded')
        lines=['MEDICO - AGENDA FICTICIA NEXUS (estado atual, somente leitura):']
        for booking,start,end,active,pending,revision,role in rows:
            status='CANCELADO' if not active else 'REMARCADO' if revision==1 else 'AGENDADO'
            if pending:status='ALTERACAO PENDENTE; horario original mantido'
            lines.append(f'{role}: {status} | {start.isoformat()} a {end.isoformat()}.')
            for hold in holds:
                if hold.lane=='change-destination' and hold.occupancy.booking==booking:
                    lines.append(f'Destino reservado, NAO CONFIRMADO: {hold.occupancy.start.isoformat()} a {hold.occupancy.end.isoformat()}.')
        if not rows:lines.append('Nenhum agendamento comprovado para este escopo.')
        lines.append('Reservas pendentes nao indicam disponibilidade. Nenhum agendamento clinico real.')
        return '\n'.join(lines)

    def recover(self,*,clinic,contact,operation):
        """Read-only durable recovery after lost COMMIT ACK; NEVER calls Google."""
        try:
            with self.provider(clinic,contact) as scope:
                with self.provider.connect() as conn, closing(conn.cursor()) as cur:
                    scope.begin(cur)
                    cmd,_,_=self._load(cur,clinic,contact,operation)
                    holds=read_occupancy_v3_in_transaction(cur,clinic_id=clinic,
                        professional_id=cmd.intent.professional_id,enabled=True)
                    if cmd.target:
                        own=[h for h in holds if h.occupancy.booking==cmd.intent.booking_id]
                        if len(own)!=1 or own[0].lane!='booking' or own[0].occupancy!=cmd.target:
                            return CancelProgress('reconciliation_required',False)
                    if cmd.current is not None and any(h.occupancy.booking==cmd.intent.booking_id for h in holds):return CancelProgress('reconciliation_required',False)
                    cur.execute('''SELECT o.state,o.fingerprint,o.confirmation_reference,o.confirmation_digest,
                        b.active,b.pending,b.revision,c.occupancy_state,e.delivery_state
                        FROM morpheus_changes_v1.operations o
                        JOIN morpheus_changes_v1.bookings b ON b.clinic=o.clinic AND b.booking=o.booking
                        JOIN trinity_test_booking_claim c ON c.clinic_id=o.clinic AND c.booking_id=o.booking
                        JOIN nexus_family_pilot_events e ON e.clinic_id=o.clinic AND e.event_digest=o.confirmation_reference
                        WHERE o.clinic=%s AND o.operation_id=%s AND o.booking=%s AND e.sender_digest=%s''',
                        (clinic,operation,cmd.intent.booking_id,contact))
                    row=cur.fetchone()
                    moving=cmd.target is not None
                    expected=('applied',cmd.intent.fingerprint,cmd.confirmation_reference,cmd.confirmation_digest,
                              moving,None,2 if cmd.current is not None else 1,'superseded' if moving or cmd.current is not None else 'cancelled')
                    if row is None or tuple(row[:8])!=expected or row[4] is not moving or type(row[6]) is not int:
                        return CancelProgress('reconciliation_required',False)
                    result=CancelProgress('applied',True,row[8]=='queued')
                return result
        except Exception:
            return CancelProgress('reconciliation_required',False)
