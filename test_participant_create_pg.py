"""Default-off test-participant producer; no clinical identity claim or I/O.

Administrative roster rows are protected configuration, not self-enrollment.
Caller owns rollback/commit. Returns provisional hold identity, never permission
to call Google. Existing owner performs the separately fenced execution claim.
"""
import hashlib,json,secrets
from datetime import datetime,timedelta

class TestParticipantRejected(RuntimeError): pass

def _command(raw, confirmation_ref=None):
    from nexus_adaptacao.google_create_booking import ConfirmedCreate
    from nexus_adaptacao.calendar_write_candidate import WriteIntent
    from nexus_adaptacao.google_confirmed_create_owner_pg import _canonical
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result: raise ValueError()
            result[k]=v
        return result
    d=json.loads(raw,object_pairs_hook=unique)
    if confirmation_ref is not None:d['confirmation_ref']=confirmation_ref
    intent=WriteIntent(*(d[k] for k in ('clinic_id','calendar_id','professional_id','unit_id',
        'booking_id','operation_id','operation')),datetime.fromisoformat(d['start']),
        datetime.fromisoformat(d['end']),d['expected_etag'])
    c=ConfirmedCreate(intent,*(d[k] for k in ('operator_id','patient_ref','google_account','service_id',
        'slot_id','time_zone','schedule_version','confirmation_ref','idempotency_key')))
    canonical=_canonical(c)
    if json.loads(canonical)!=d:raise ValueError()
    return c,canonical

class TestParticipantCreateProducer:
    def __init__(self, *, ingress, configurations, delegation, execution_delegation=None, enabled=False):
        # Existing protected implementations, not payload DTOs or callbacksTrue.
        from nexus_adaptacao.meta_authenticated_ingress_pg import PostgresAuthenticatedMetaIngress
        from nexus_adaptacao.google_service_approved_config_pg import GoogleServiceApprovedConfigReader
        if type(ingress) is not PostgresAuthenticatedMetaIngress or type(configurations) is not GoogleServiceApprovedConfigReader:
            raise ValueError('Existing protected custody required')
        if ingress._store._connect != configurations._store._connect:
            raise ValueError('Same database custody required')
        if (ingress._store._cipher is not configurations._store._cipher
                or ingress._store._index_key != configurations._store._index_key):
            raise ValueError('Same protected custody required')
        self.ingress,self.configurations,self.delegation=ingress,configurations,delegation
        self.enabled=enabled
        self.execution_delegation=execution_delegation

    def verify_execution(self,cur,roster_id,prompt_id,raw,signature,*,action):
        """Re-read protected evidence; raw/signature are authenticated again.

        No returned confirmation object is authority. Caller starts a fresh
        transaction after confirm committed; all locks remain until its commit.
        Expired/revoked authority retains the hold and blocks even reconciliation.
        """
        try:
            if action not in ('claim','reconcile'):raise ValueError()
            row,r,_,_,_,config,now=self._roster(cur,roster_id)
            from nexus_adaptacao.meta_authenticated_ingress_pg import _PURPOSE
            from nexus_adaptacao.google_service_delegation_pg import _principal,_SCOPE
            from nexus_adaptacao.google_confirmed_create_owner_pg import VerifiedCreateExecution,VerifiedCreateProducer
            logical=self.ingress._message(raw,signature)
            locator=self.ingress._store._index(_PURPOSE+'-event',[logical['clinic_id'],logical['channel_id'],logical['provider_message_id']])
            receipt=self.ingress._read(cur,locator,logical)
            cur.execute('''SELECT roster_revision,command_json,reply_text,created_at,expires_at,
              consumed_ingress,execution_fence FROM nexus_test_create_prompts
              WHERE roster_id=%s AND prompt_id=%s FOR UPDATE''',(roster_id,prompt_id))
            p=cur.fetchone()
            if (not p or len(p)!=7 or p[0]!=row[0] or p[5]!=receipt['ingress_ref']
                    or p[5] is None or type(p[6]) is not int or p[6]<1
                    or not p[3]<=datetime.fromisoformat(receipt['received_at'])<p[4]
                    or logical['text']!=p[2] or receipt['sender_ref']!=r['sender_ref']
                    or (logical['clinic_id'],logical['channel_id'])!=(r['clinic_id'],r['channel_id'])
                    or receipt['routing_revision']!=self.ingress._revision):raise ValueError()
            command,canonical=_command(r['command_json'],prompt_id)
            if p[1]!=canonical:raise ValueError()
            return self._persisted_execution(cur,r,command,canonical,config,now,prompt_id,p[6],action)
        except Exception:raise TestParticipantRejected('Test execution unavailable; roll back') from None

    def _persisted_execution(self,cur,r,command,canonical,config,now,prompt_id,fence,action):
        from nexus_adaptacao.google_service_delegation_pg import _principal,_SCOPE
        from nexus_adaptacao.google_confirmed_create_owner_pg import VerifiedCreateExecution,VerifiedCreateProducer
        # A read grant cannot authorize CREATE. Independently re-read the
        # exact current calendar_create grant through existing custody.
        expected=self.execution_delegation
        if expected is None or expected.purpose!='calendar_create':raise ValueError()
        scope={k:getattr(expected,k) for k in _SCOPE}
        i=command.intent
        if (scope['clinic_id'],scope['calendar_id'],scope['professional_id'],scope['unit_id'],
                scope['service_id'],scope['google_account'],scope['sponsor_operator_id'])!=(
                i.clinic_id,i.calendar_id,i.professional_id,i.unit_id,
                command.service_id,command.google_account,command.operator_id):raise ValueError()
        principal=_principal(cur)
        current,checked=self.configurations._reader._grant(cur,principal|scope,now)
        if current!=expected or _principal(cur)!=principal:raise ValueError()
        cur.execute('''SELECT confirmation_json,confirmation_ref,execution_id,execution_fence,
          policy_version,execution_expires_at,state,occupancy_revision,buffer_before_seconds,
          buffer_after_seconds,buffer_policy_revision,buffer_policy_digest,occupancy_digest,
          schema_version,occupancy_version,occupancy_state
          FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s FOR UPDATE''',
          (i.clinic_id,i.booking_id))
        h=cur.fetchone()
        if (not h or len(h)!=16 or h[0]!=canonical or h[1]!=prompt_id or h[3]!=fence
                or h[4]!=r['policy_version'] or not checked<h[5]<=min(current.valid_until,
                    config.content.valid_until,datetime.fromisoformat(r['valid_until']),
                    datetime.fromisoformat(r['execution_valid_until']))
                or h[6] not in (('confirmed',) if action=='claim' else
                    ('confirmed','claimed','unknown') if action=='check' else ('claimed','unknown'))
                or h[7]!=1 or h[8:13]!=(config.content.buffer_before_seconds,
                    config.content.buffer_after_seconds,r['buffer_policy_revision'],
                    r['buffer_policy_digest'],r['occupancy_digest'])
                or h[13:]!=(2,2,'held')):raise ValueError()
        execution=VerifiedCreateExecution(i.clinic_id,prompt_id,
            hashlib.sha256(canonical.encode()).hexdigest(),h[2],h[3],h[4],h[5],True)
        return command,VerifiedCreateProducer(execution,h[7],*h[8:13],True)

    def stage_execution(self,cur,roster_id,prompt_id,raw,signature,*,action):
        """Only claim or GET-only reconciliation; host owns commit and dispatch."""
        from nexus_adaptacao.google_confirmed_create_owner_pg import stage_confirmed_create_in_transaction
        command,_=self.verify_execution(cur,roster_id,prompt_id,raw,signature,action=action)
        def verify():
            reread,proof=self.verify_execution(cur,roster_id,prompt_id,raw,signature,action=action)
            if reread!=command:raise TestParticipantRejected('Command changed; roll back')
            return proof
        return stage_confirmed_create_in_transaction(cur,command=command,verify_producer=verify,
            clock=self.configurations._clock,action=action,enabled=self.enabled)

    def _roster(self,cur,roster_id,*,family=False):
        if self.enabled is not True or self.ingress._enabled is not True:raise ValueError()
        from nexus_adaptacao.google_service_delegation_pg import _principal
        if cur.connection.autocommit is not False:raise ValueError()
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise ValueError()
        principal=_principal(cur)
        cur.execute("""SELECT
          pg_catalog.has_table_privilege(%s::oid,'nexus_test_create_roster','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
          pg_catalog.has_any_column_privilege(%s::oid,'nexus_test_create_roster','INSERT,UPDATE,REFERENCES'),
          EXISTS(SELECT 1 FROM pg_catalog.pg_class WHERE oid='nexus_test_create_roster'::regclass AND relowner=%s::oid)
          """,(principal['role_oid'],)*3)
        if cur.fetchone()!=(False,False,False):raise ValueError()
        cur.execute('SELECT revision,configuration FROM nexus_test_create_roster WHERE roster_id=%s',(roster_id,))
        row=cur.fetchone()
        if not row or type(row[0]) is not int or row[0]<1:raise ValueError()
        r=json.loads(row[1]);c,canonical=_command(r['command_json'])
        if (r['scope']!='test_participant_only' or r['enabled'] is not True
                or c.patient_ref!=r['participant_ref'] or c.intent.clinic_id!=r['clinic_id']
                or not r['sender_ref'] or not r['channel_id']):raise ValueError()
        from nexus_adaptacao.google_shared_occupancy_projection import read_create_occupancy_in_transaction
        holds=read_create_occupancy_in_transaction(cur,clinic_id=c.intent.clinic_id,
            professional_id=c.intent.professional_id,enabled=True)
        # Re-read after common lock; administrative replacement requires new attempt.
        cur.execute('SELECT revision,configuration FROM nexus_test_create_roster WHERE roster_id=%s',(roster_id,))
        if cur.fetchone()!=row:raise ValueError()
        # Only heads accompanied by the new protected administrative history
        # are eligible. Existing/manual roster rows are not promoted silently.
        cur.execute('''SELECT configuration,configuration_sha256 FROM
          nexus_test_participant_admin_v1.roster_revisions WHERE roster_id=%s AND revision=%s''',
          (roster_id,row[0]))
        if cur.fetchone()!=(row[1],hashlib.sha256(row[1].encode()).hexdigest()):raise ValueError()
        # Admin roster explicitly maps the prospective source to a TEST participant.
        # Neither that source nor its selection is authorization on its own.
        if not family:
            source=bytes.fromhex(r['selection_event_hash'])
            # Existing selection writers serialize on this request row too.
            cur.execute('SELECT request_ref FROM nexus_meta_pilot_requests_v1.requests WHERE request_ref=%s FOR UPDATE',(r['request_ref'],))
            if cur.fetchone()!=(r['request_ref'],):raise ValueError()
            cur.execute('''SELECT s.selection_ref,s.request_ref,s.revision,s.key_id,s.nonce,s.ciphertext,
              h.selection_ref,h.revision FROM nexus_meta_pilot_selections_v1.selections s
              JOIN nexus_meta_pilot_selections_v1.heads h ON h.request_ref=s.request_ref
              WHERE s.origin_event_hash=%s''',(source,))
            selected=cur.fetchone()
            if not selected or len(selected)!=8:raise ValueError()
            data=self.ingress._store._open('meta-fictional-service-selection-v1',source,selected[3:6])
            if (selected[:3]!=(r['selection_ref'],r['request_ref'],r['selection_revision'])
                    or selected[6:]!=(r['selection_ref'],r['selection_revision'])
                    or any(data[k]!=v for k,v in dict(selection_ref=r['selection_ref'],request_ref=r['request_ref'],
                        revision=r['selection_revision'],clinic_id=r['clinic_id'],contact_ref=r['sender_ref'],
                        patient_ref=r['source_patient_ref'],requested_service_id=c.service_id).items())):raise ValueError()
        config=self.configurations.revalidate_pinned_in_transaction(cur,expected_delegation=self.delegation,
            expected_source_ref=r['config_source_ref'],expected_revision=r['config_revision'],
            expected_config_digest=r['config_digest'])
        if ((config.clinic_id,config.calendar_id,config.content.professional_id,config.content.unit_id,
             config.content.service_id)!=(c.intent.clinic_id,c.intent.calendar_id,c.intent.professional_id,
                                         c.intent.unit_id,c.service_id)
                or c.intent.end-c.intent.start!=timedelta(minutes=config.content.duration_minutes)
                or c.time_zone!=config.content.time_zone):raise ValueError()
        cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]
        if (not datetime.fromisoformat(r['valid_from'])<=now<datetime.fromisoformat(r['valid_until'])
                or c.intent.start<=now):raise ValueError()
        return row,r,c,canonical,holds,config,now

    def prepare_prompt(self,cur,roster_id):
        """Admin-approved exact offer/intent only; no request-selected role/slot."""
        try:
            row,r,c,canonical,holds,config,now=self._roster(cur,roster_id)
            deadline=min(datetime.fromisoformat(r['offer_expires_at']),datetime.fromisoformat(r['valid_until']),config.content.valid_until)
            if now>=deadline:raise ValueError()
            nonce=secrets.token_hex(24);prompt_id='test-confirm-'+nonce
            c,canonical=_command(canonical,prompt_id)
            text='CONFIRMO TESTE '+nonce
            cur.execute('''INSERT INTO nexus_test_create_prompts
              (prompt_id,roster_id,roster_revision,command_json,reply_text,created_at,expires_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(roster_id,roster_revision) DO NOTHING''',
              (prompt_id,roster_id,row[0],canonical,text,now,deadline))
            cur.execute('SELECT prompt_id,reply_text,expires_at,command_json,consumed_ingress FROM nexus_test_create_prompts WHERE roster_id=%s AND roster_revision=%s',(roster_id,row[0]))
            saved=cur.fetchone()
            if not saved or now>=saved[2] or saved[4] is not None:raise ValueError()
            if _command(r['command_json'],saved[0])[1]!=saved[3]:raise ValueError()
            return dict(prompt_id=saved[0],reply_text=saved[1],expires_at=saved[2],scope='test_participant_only',persisted=False)
        except Exception:raise TestParticipantRejected('Test prompt unavailable; roll back') from None

    def confirm(self,cur,roster_id,prompt_id,raw,signature):
        try:
            row,r,c,canonical,holds,config,now=self._roster(cur,roster_id)
            logical=self.ingress._message(raw,signature)
            from nexus_adaptacao.meta_authenticated_ingress_pg import _PURPOSE
            locator=self.ingress._store._index(_PURPOSE+'-event',[logical['clinic_id'],logical['channel_id'],logical['provider_message_id']])
            receipt=self.ingress._read(cur,locator,logical)  # Must already be persisted/authenticated.
            cur.execute('SELECT roster_revision,command_json,reply_text,created_at,expires_at,consumed_ingress FROM nexus_test_create_prompts WHERE roster_id=%s AND prompt_id=%s FOR UPDATE',(roster_id,prompt_id))
            p=cur.fetchone()
            if (not p or p[0]!=row[0] or p[5] is not None or not p[3]<=datetime.fromisoformat(receipt['received_at'])<=now<p[4]
                    or logical['text']!=p[2] or receipt['sender_ref']!=r['sender_ref']
                    or (logical['clinic_id'],logical['channel_id'])!=(r['clinic_id'],r['channel_id'])
                    or receipt['routing_revision']!=self.ingress._revision):raise ValueError()
            c,canonical=_command(r['command_json'],prompt_id)
            if canonical!=p[1]:raise ValueError()
            i=c.intent;before=config.content.buffer_before_seconds;after=config.content.buffer_after_seconds
            if any(h.occupied_start<i.end+timedelta(seconds=after) and h.occupied_end>i.start-timedelta(seconds=before) for h in holds):raise ValueError()
            cur.execute("SELECT nextval('nexus_test_create_fence_seq')");fence=cur.fetchone()[0]
            if type(fence) is not int or fence<1:raise ValueError()
            execution='test-exec-'+secrets.token_hex(24)
            expiry=min(datetime.fromisoformat(r['execution_valid_until']),datetime.fromisoformat(r['valid_until']),config.content.valid_until,self.delegation.valid_until)
            if now>=expiry:raise ValueError()
            cur.execute('''UPDATE nexus_test_create_prompts SET consumed_ingress=%s,execution_fence=%s
              WHERE prompt_id=%s AND roster_revision=%s AND consumed_ingress IS NULL RETURNING prompt_id''',
              (receipt['ingress_ref'],fence,prompt_id,row[0]))
            if cur.fetchone()!=(prompt_id,):raise ValueError()
            cur.execute('''INSERT INTO trinity_test_booking_claim
              (clinic_id,booking_id,slot_key,state,schema_version,confirmation_json,confirmation_ref,
               professional_id,starts_at,ends_at,buffer_before_seconds,buffer_after_seconds,
               execution_id,execution_fence,policy_version,execution_expires_at,occupancy_version,
               occupancy_revision,occupancy_state,buffer_policy_revision,buffer_policy_digest,occupancy_digest)
              VALUES(%s,%s,%s,'confirmed',2,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,2,1,'held',%s,%s,%s)''',
              (i.clinic_id,i.booking_id,c.idempotency_key,canonical,prompt_id,i.professional_id,i.start,i.end,
               before,after,execution,fence,r['policy_version'],expiry,r['buffer_policy_revision'],
               r['buffer_policy_digest'],r['occupancy_digest']))
            return dict(booking_id=i.booking_id,execution_id=execution,execution_fence=fence,
                command_sha256=hashlib.sha256(canonical.encode()).hexdigest(),scope='test_participant_only',persisted=False)
        except Exception:raise TestParticipantRejected('Test confirmation unavailable; roll back') from None
