"""Private composition for the finite solo V6 pilot. No public START/WRITE.

Construction requires an explicit protected config and an already approved V6
CREATE policy. It never provisions a run or sends anything. START, offer issue
and one tick are separate private calls; unknown outcomes are not retried.
"""
import base64
from contextlib import closing
from dataclasses import replace
from datetime import datetime,timezone,timedelta
import hashlib
import hmac
import os

from .v6_private_pilot_config import SoloPilotConfig
from .v6_private_credential_preflight import configuration
from .v6_private_google_capability import V6CurrentWriteAuthority,V6GoogleCalendarTransport
from .v6_exclusive_meta_line import V6ExclusiveMetaLine,LEGACY_META
from .v6_meta_test_transport import V6MetaTestTransport
from .v6_pg_offer_store import V6PgOfferStore
from .v6_pg_meta_outbox import V6PgMetaOutbox
from .v6_pg_ledger import V6PgStore
from .v6_signed_ingress import V6SignedIngress
from .v6_private_run_controller import V6RunController
from .v6_private_confirmed_executor import V6ConfirmedPrivateExecutor,confirmed_request
from .v6_private_meta_menu_sender import V6PrivateMenuSender
from .v6_private_pilot_composition import V6PrivatePilotComposition
from .v6_private_pilot_host import V6PrivatePilotHost,Tick
from .v6_fresh_prewrite_availability import V6FinalSlotReadAuthority
from .v6_independent_gate import V6WriteGate
from .v6_reused_menus import V6Offer
from .v8_solo_medical_approval import approval_recorded, is_v8_run
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,WriteIntent
from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_integrado.nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write

WORKER='srv-dbrclc56e07s73b94ceg'


def owner_connection(env):
    from .v6_google_storage_metadata_probe import approved_dsn
    dsn=env['NEXUS_CATALOG_DATABASE_URL']
    if not approved_dsn(dsn):raise PermissionError()
    import psycopg
    conn=psycopg.connect(dsn,autocommit=False,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,
        options='-c statement_timeout=5000 -c lock_timeout=2000')
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT current_database(),current_user,session_user')
            if cur.fetchone()!=('nexus_whatsapp_inbox_teste','nexus_inbox_teste','nexus_inbox_teste'):raise ValueError()
        conn.rollback();return conn
    except Exception:conn.close();raise PermissionError() from None


class V6PrivateSoloRuntime:
    def __init__(self,env,*,clock=lambda:datetime.now(timezone.utc)):
        if (env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')!='YES'
                or env.get('RENDER_SERVICE_ID')!=WORKER):raise PermissionError('Private solo pilot disabled')
        self.env,self.clock=env,clock
        self.line=V6ExclusiveMetaLine.from_env(env)
        meta_binding = self.line.binding
        self.config=c=SoloPilotConfig.parse(env['NEXUS_V6_PILOT_CONFIG_JSON'],now=clock(),
                                           recipient=meta_binding.recipient)
        app_secret_name = ('NEXUS_V6_META_APP_SECRET' if meta_binding is LEGACY_META
                           else 'NEXUS_META_APP_SECRET')
        self.binding,(key,index)=configuration(env);b=self.binding
        self.digest_key=base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'],validate=True)
        if len(self.digest_key)!=32:raise ValueError()
        self.sender_digest=hmac.new(self.digest_key,('sender\0'+b['clinic_id']+'\0'+c.recipient).encode(),hashlib.sha256).hexdigest()
        self.connect=lambda:connect_v6_write(env['NEXUS_V6_PRIVATE_DATABASE_URL'])
        self.owner_connect=lambda:owner_connection(env)
        cipher=EnvelopeCipher(_KeyProvider(key))
        kw=dict(index_key=index,clock=clock,storage_profile='v6-isolated-v1')
        vault=PostgresWriteCredentialVault(self.connect,cipher,**kw)
        policies=PostgresWritePolicyRepository(self.connect,cipher,**kw)
        self.authority=V6CurrentWriteAuthority(binding=b,config=c,vault=vault,policies=policies,clock=clock,
            approved=lambda:env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')=='YES')
        grant=self.authority.grant()
        if (type(env.get('NEXUS_V6_PILOT_APPROVED_POLICY_REVISION')) is not str
                or not env['NEXUS_V6_PILOT_APPROVED_POLICY_REVISION'].isdigit()
                or int(env['NEXUS_V6_PILOT_APPROVED_POLICY_REVISION'])!=self.authority.initial[0].revision):
            raise PermissionError('Exact private provision receipt required')
        self.google=V6GoogleCalendarTransport(self.authority)
        offers=self.offers=V6PgOfferStore(self.connect,run_id=c.run_id,clinic_id=b['clinic_id'],sender_digest=self.sender_digest)
        ledger=self.ledger=V6PgStore(self.connect,run_id=c.run_id,clinic_id=b['clinic_id'],calendar_id=b['calendar_id'])
        run_binding=(c.run_id,b['clinic_id'],b['calendar_id'])
        controller=V6RunController(self.owner_connect,run_id=c.run_id,clinic_id=b['clinic_id'],calendar_id=b['calendar_id'],
            operator_start_authority=lambda binding:binding==run_binding and self.authority.current(),
            operator_stop_authority=lambda binding:binding==run_binding and env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')=='YES')
        ingress=V6SignedIngress(offers=offers,app_secret=env[app_secret_name].encode('ascii'),
            clinic_phone_ids={b['clinic_id']:meta_binding.phone_id},test_phone_number_id=meta_binding.phone_id,allowed_sender=c.recipient,
            digest_key=self.digest_key,enabled=True)
        meta=V6MetaTestTransport(access_token=self.line._token,graph_version=meta_binding.version,test_phone_number_id=meta_binding.phone_id,
            allowed_recipient=c.recipient,exclusive_line_authority=self.line,enabled=True)
        outbox=V6PgMetaOutbox(self.connect,run_id=c.run_id,clinic_id=b['clinic_id'],sender_digest=self.sender_digest,
            digest_key=self.digest_key,private_send_authority=lambda *args:self.authority.current(),enabled=True)
        sender=V6PrivateMenuSender(offers=offers,outbox=outbox,meta=meta,digest_key=self.digest_key,
            allowed_recipient=c.recipient,clock=clock,operator_authority=lambda *args:self.authority.current(),enabled=True)
        primary, *additional = c.slots(b)
        slots = {slot.slot_id: slot for slot in (primary, *additional)}
        def intent(req):
            if (req.run_id,req.clinic_id)!=(c.run_id,b['clinic_id']) or req.slot_id not in slots:raise ValueError()
            slot = slots[req.slot_id]
            return WriteIntent(b['clinic_id'],b['calendar_id'],b['professional_id'],b['unit_id'],
                req.run_id+':'+req.operation_ref,req.operation_ref,'create',slot.start,slot.end)
        def local(req,snapshot,*args):
            return (self.authority.current() and snapshot.offer.offer_ref==c.offer_ref
                    and (req.run_id,req.clinic_id)==(c.run_id,b['clinic_id']) and req.slot_id in slots
                    and any(slot.slot_id==req.slot_id for slot in c.available_slots(b,(),now=self.clock()))
                    and (not is_v8_run(c.run_id) or approval_recorded(self.connect, snapshot)))
        fresh=V6FinalSlotReadAuthority(trusted_slot=primary,calendar_id=b['calendar_id'],clock=clock,
            read_busy_fresh=self.google.busy,local_authority=local,additional_slots=tuple(additional))
        candidate=CalendarWriteCandidate(grant,transport=self.google,clock=clock,
            prewrite_check=lambda i:self.authority.current() and
                any((i.start,i.end)==(slot.start,slot.end) for slot in slots.values()))
        self.executor=V6ConfirmedPrivateExecutor(offer_store=offers,ledger=ledger,gate=self.gate(False),candidate=candidate,
            intent_for_request=intent,professional_authority=local,offer_ref=c.offer_ref,final_slot_authority=fresh,enabled=True)
        pilot=self.pilot=V6PrivatePilotComposition(run_controller=controller,offer_store=offers,ingress=ingress,
            executor=self.executor,menu_sender=sender,enabled=True)
        self.host=V6PrivatePilotHost(pilot,offer_ref=c.offer_ref,current_operator_authority=lambda binding,ref:
            binding==run_binding and ref==c.offer_ref and self.authority.current(),
            current_stop_authority=lambda binding,ref:binding==run_binding and ref==c.offer_ref
                and env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')=='YES',enabled=True)

    def gate(self,lease_verified):
        c,b=self.config,self.binding
        with closing(self.connect()) as conn,conn.cursor() as cur:
            cur.execute('SELECT opens_at,closes_at,authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive '
                        'FROM nexus_v6_test.runs WHERE run_id=%s AND clinic_id=%s AND calendar_id=%s',
                        (c.run_id,b['clinic_id'],b['calendar_id']))
            row=cur.fetchone()
        if row is None or row[:3]!=(c.opens_at,c.closes_at,c.authority_until):raise PermissionError()
        return V6WriteGate(self.clock(),*row[:3],c.run_id,b['calendar_id'],'nexus_v6_test',
            row[3]=='RUNNING' and row[4] is True,lease_verified is True,row[6] is True,row[5] is True)

    def start_once(self):
        if not self.line.verify_configured():
            return 'DENIED_LINE_UNVERIFIED'
        return self.host.start_once()

    def offer_availability(self):
        c,b=self.config,self.binding
        starts = [start for _,start,_ in c.intervals]
        ends = [end for _,_,end in c.intervals]
        return self.google.busy(b['calendar_id'],b['professional_id'],b['unit_id'],min(starts),max(ends))

    def issue_offer_once(self):
        c,b=self.config,self.binding
        evidence=self.offer_availability()
        # BUSY never generates a slot. Only the explicitly configured test slot
        # registry/rules above may be offered, and existing blockers deny it.
        now = self.clock()
        v8 = is_v8_run(c.run_id)
        if v8:
            expires = now + timedelta(seconds=300)
            if expires > c.closes_at - timedelta(seconds=60):
                return 'DENIED_SHORT_WINDOW'
            free = c.available_slots(b,evidence.blockers,now=now)
            if not free:
                return 'DENIED_BUSY'
            options = tuple((slot.slot_id, slot.start.isoformat()) for slot in free)
        else:
            if evidence.blockers:return 'DENIED_BUSY'
            expires = min(now+timedelta(minutes=9),c.closes_at-timedelta(seconds=60))
            options = ((c.slot_id,c.start.isoformat()),)
        offer=V6Offer(c.run_id,b['clinic_id'],self.sender_digest,c.offer_ref,expires,options)
        def approval(approved_offer):
            try:
                evidence.require_fresh(now=self.clock(),max_age=timedelta(seconds=5))
                return (approved_offer==offer and self.authority.current()
                        and (options==tuple((s.slot_id,s.start.isoformat()) for s in
                            c.available_slots(b,evidence.blockers,now=self.clock())) if v8
                            else c.eligible(b,now=self.clock())))
            except Exception:return False
        return self.pilot.issue_offer_once(offer,digest_key=self.digest_key,fresh_availability_approval=approval)

    def tick_once(self, *, defer_receipt=False):
        snapshot=self.offers.current(self.config.offer_ref)
        req=confirmed_request(snapshot)
        if req is None:return self.host.tick_once(defer_receipt=defer_receipt)
        # The admission gate's lease evidence must be real, not a literal True.
        # Hold a private outer lease across the host tick; the existing booking
        # coordinator still creates/checks its own exact per-operation lease.
        try:
            if not self.authority.current():raise PermissionError()
            with self.ledger.provider_lease(req) as lease:
                verified=self.ledger.provider_lease_active_under_lock(req,lease)
                self.executor._gate=self.gate(verified)
                return self.host.tick_once(defer_receipt=defer_receipt)
        finally:
            self.executor._gate=replace(self.executor._gate,lease_valid_verified=False)

    def hold_once(self):return self.host.hold_once()

    def welcome_once(self):
        from pathlib import Path
        from .v6_private_welcome_media import welcome_once
        return welcome_once(self,Path(__file__).resolve().parents[1])
