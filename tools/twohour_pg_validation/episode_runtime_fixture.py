"""Prepared-only successor runtime fixture for the existing disposable PG16.15 lab.

No connections, SQL, environment changes or network at import. Caller supplies
existing manual_cancel_pg16 Case (seeded predecessor) and existing guarded DDL.
Only authenticated configuration/scope and READ boundaries are fixture doubles.
The provider, shared owner (including admission/source/prepare), pilot ingress,
selection/revalidation persistence and CREATE journal are production classes.
No target successor booking/origin/journal is inserted by fixture SQL.

Use one service_boundary() around concurrent threads: do NOT nest per-thread
patches of the process-global connector. This fixture exercises privileged lab
SQL, not production runtime ACL acceptance, HTTP hosting, or provider CREATE.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import hmac
import json
import os
from types import SimpleNamespace as NS
from unittest.mock import patch

import manual_cancel_pg16 as base
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao.family_calendar_provider_pg import FamilyCalendarProviderPG,ApprovedConfiguration
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG,_decode
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
from nexus_adaptacao.pilot_shared_create_authority_pg import PilotSharedCreateAuthorityPG
from nexus_adaptacao.operator_pilot_scope_pg import OperatorApprovedConfigurationRepository
from nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.rules import ServiceProfile,Practitioner,Slot


def validate_disposable(connection, *, user='agent'):
    """Same narrow target/version contract as existing harness; never relaxed."""
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!='fictitious-local-service-only':
        raise PermissionError('Explicit disposable service acknowledgement required')
    if user not in ('agent','fixture_private_owner','nexus_pilot_runtime_v1'):
        raise PermissionError('Unexpected disposable principal')
    result=connection.execute("SELECT current_database(),current_user,session_user,current_setting('server_version_num')::int").fetchone()
    if result!=('nexus_test',user,user,160015):
        raise PermissionError('Only the existing disposable PostgreSQL16.15 target is allowed')
    return result


@dataclass(frozen=True)
class Confirmation:
    raw: bytes
    sender: str
    contact: str
    offer: str
    slot: str


def _fixture_connect():
    # Same fixed DSN as existing fixture, longer waits ONLY for observing real
    # lock blocking before the instrumented transaction is allowed to commit.
    return base.psycopg.connect(base.DSN,options='-c statement_timeout=15000 -c lock_timeout=12000')


class Case:
    def __init__(self, predecessor, *, connect=_fixture_connect, expected_user='agent'):
        self.predecessor=predecessor
        self._connect=connect
        self.expected_user=expected_user
        self._boundary=False
        self.clinic='clinic'
        self.now=predecessor.now
        self.expiry=predecessor.expiry
        start=self.now+timedelta(hours=4)
        self.config=ApprovedConfiguration('clinic','calendar','episode-runtime-v2','episode-approved-fixture',
            ServiceProfile('service','fixture',30),Practitioner('professional',frozenset({'fixture'}),frozenset({'service'})),
            'unit',(Slot('episode-slot-a','service','professional','unit',start,start+timedelta(minutes=30),source_version='episode-runtime-v2'),
                    Slot('episode-slot-b','service','professional','unit',start+timedelta(minutes=15),start+timedelta(minutes=45),source_version='episode-runtime-v2')),120)
        # Exact repository type preserves owner constructor checks. Only the
        # authenticated repository boundary is doubled; no owner methods patched.
        configs=object.__new__(OperatorApprovedConfigurationRepository)
        authority=NS(_binding=('operator','clinic','calendar','account','professional','unit'),
                     _digest=b'e'*32,_context=NS(expires_at=self.expiry))
        configs._scope=NS(_authority=authority,load_in_transaction=self._scope)
        configs.load_configuration=self._configuration
        configs.authenticate_configuration=self._authenticate
        self.owner=PilotSharedCreateAuthorityPG(configurations=configs,enabled=True)
        self.provider=FamilyCalendarProviderPG(self.connect,configs.load_configuration,configs.authenticate_configuration,
            self.owner,reader=self._read,enabled=True,episodes_enabled=True)
        self.journal=FamilyCalendarWritePG(self.connect,self.provider.write_authority,self._forbidden_write,enabled=True)
        self.composition=FamilyCalendarPilotComposition(calendar_provider=self.provider,calendar_adapter=self.journal,enabled=True)

    def connect(self):
        # Acknowledgement before acquisition; identity/version on same connection.
        if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!='fictitious-local-service-only':
            raise PermissionError('Explicit disposable service acknowledgement required')
        connection=self._connect()
        try:validate_disposable(connection,user=self.expected_user)
        except BaseException:
            connection.close()
            raise
        return connection

    def set_connect(self,factory):
        # Fault/observation wrapper captures the prior callable. Do not mutate
        # _connect: doing so would recurse when wrapper calls that original.
        if not callable(factory):raise TypeError('Fixture connection callable required')
        self.connect=factory
        self.provider.connect=factory
        self.journal._connect=factory

    def _scope(self,cur):
        cur.execute('SELECT CLOCK_TIMESTAMP()')
        if not self.now<=cur.fetchone()[0]<self.expiry:
            raise PermissionError('Fixture authenticated scope expired')
        return NS(operator_id='operator',google_account='account',revision=1,config_digest='c'*64,valid_until=self.expiry)

    def _configuration(self,cur,clinic,**kwargs):
        if clinic!=self.clinic:raise PermissionError('Fixture clinic differs')
        self._scope(cur)
        return self.config

    def _authenticate(self,cur,config):
        self._scope(cur)
        return config==self.config

    @staticmethod
    def _read(config,grant,start,end,now):
        # READ boundary only: real provider.refresh validates and persists it.
        if grant is not None:raise AssertionError('No real grant is allowed')
        return GoogleBusySnapshot(config.calendar_id,config.practitioner.professional_id,config.unit_id,
            start,end,now,(),hashlib.sha256(b'').hexdigest())

    @staticmethod
    def _forbidden_write(*args,**kwargs):
        raise AssertionError('Successor fixture stops at real origin+journal staging; no provider CREATE')

    def refresh(self):
        return self.provider.refresh(self.clinic,None,self.now,self.now+timedelta(days=1))

    @contextmanager
    def service_boundary(self):
        if self._boundary:raise AssertionError('Do not nest service boundaries')
        self._boundary=True
        try:
            # The sole connection replacement is the same fixed lab target.
            with patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=lambda *a,**kw:self.connect()):
                yield self
        finally:self._boundary=False

    def contact(self,sender):
        return pilot._digest(base.KEY,'family_contact',self.clinic,sender)

    def raw(self,body,identity,*,sender=base.SENDER,kind='text'):
        msg=dict(id=identity,**{'from':sender},type='text' if kind=='text' else 'interactive')
        if kind=='text':msg['text']={'body':body}
        elif kind in ('button_reply','list_reply'):
            msg['interactive']={'type':kind,kind:{'id':body,'title':'Fixture'}}
        else:raise ValueError('Unsupported fixture input kind')
        return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':
            {'messaging_product':'whatsapp','metadata':{'phone_number_id':base.PHONE},'messages':[msg]}}]}]},separators=(',',':')).encode()

    def ingest(self,raw,identity=None,button=False,*,sender=base.SENDER):
        if identity is not None:
            raw=self.raw(raw,identity,sender=sender,kind='button_reply' if button else 'text')
        if not self._boundary:raise AssertionError('Use one service_boundary around ingress/concurrent threads')
        signature='sha256='+hmac.new(base.SECRET,raw,hashlib.sha256).hexdigest()
        inspect_signed_webhook(raw,signature,app_secret=base.SECRET,clinic_phone_ids={self.clinic:base.PHONE})
        return self.composition.ingest(raw,clinic_id=self.clinic,digest_key=base.KEY,test_phone_number_id=base.PHONE,
            dsn=base.INGEST_DSN_URI,offer_ttl_seconds=60)

    def offer(self,sender=base.SENDER):
        with self.connect() as c:
            row=c.execute('SELECT offer_snapshot FROM nexus_family_pilot_sessions WHERE clinic_id=%s AND contact_digest=%s',
                (self.clinic,self.contact(sender))).fetchone()
        if not row or not row[0]:raise AssertionError('Expected persisted runtime offer')
        return row[0]

    def prepare_confirmation(self,*,sender=base.SENDER,slot='episode-slot-a',prefix='episode-runtime'):
        """Normal questionnaire and selection, followed by genuinely later READ."""
        if sender not in (base.SENDER,'5511888888888'):
            raise PermissionError('Only fixed fictional fixture senders allowed')
        if sender!=base.SENDER:
            with self.connect() as c:
                c.execute("INSERT INTO nexus_family_pilot_contacts (clinic_id,role,contact_digest,consent_confirmed) "
                    "VALUES (%s,'MAE',%s,TRUE) ON CONFLICT DO NOTHING",(self.clinic,self.contact(sender)))
                if c.execute('SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s',
                        (self.clinic,self.contact(sender))).fetchone()!=('MAE',True):
                    raise AssertionError('Secondary fictional participant conflicts')
        self.refresh()
        for suffix,text in (('restart','REINICIAR'),('motive','1'),('visit','1'),('exams','2')):
            self.ingest(self.raw(text,'wamid.'+prefix+'.'+suffix,sender=sender))
        offer=json.loads(self.offer(sender))
        self.ingest(self.raw(pilot._offer_code(offer,'preference:mode:any','preference',base.KEY),
            'wamid.'+prefix+'.preference',sender=sender,kind='button_reply'))
        offer=json.loads(self.offer(sender))
        if not any(option[0]==slot for option in offer['options']):raise AssertionError('Requested alias was not offered')
        self.ingest(self.raw(pilot._offer_code(offer,slot,'select',base.KEY),
            'wamid.'+prefix+'.select',sender=sender,kind='list_reply'))
        persisted=self.offer(sender)
        self.refresh()  # Provider enforces selected_at < query_started_at.
        raw=self.raw(pilot._offer_code(json.loads(persisted),slot,'confirm',base.KEY),
            'wamid.'+prefix+'.confirm',sender=sender,kind='button_reply')
        return Confirmation(raw,sender,self.contact(sender),persisted,slot)

    def with_identity(self,confirmation,identity):
        if not isinstance(confirmation,Confirmation):raise TypeError('Confirmation fixture required')
        data=json.loads(confirmation.raw)
        data['entry'][0]['changes'][0]['value']['messages'][0]['id']=identity
        raw=json.dumps(data,separators=(',',':')).encode()
        return Confirmation(raw,confirmation.sender,confirmation.contact,confirmation.offer,confirmation.slot)

    def confirm(self,confirmation):
        return self.ingest(confirmation.raw if isinstance(confirmation,Confirmation) else confirmation)

    def journal_binding(self,result):
        with self.connect() as c:
            rows=c.execute('SELECT binding_json FROM nexus_family_calendar_writes WHERE clinic_id=%s AND source_event_digest=%s',
                (self.clinic,result['event_digest'])).fetchall()
        if len(rows)!=1:raise AssertionError('Expected one runtime-staged journal binding')
        return _decode(rows[0][0])

    def snapshot(self):
        """Immutable history/IDs and state snapshot, no patient prose/credentials."""
        with self.connect() as c:
            return dict(
                sessions=c.execute('SELECT * FROM nexus_family_pilot_sessions WHERE clinic_id=%s ORDER BY contact_digest',(self.clinic,)).fetchall(),
                events=c.execute('SELECT * FROM nexus_family_pilot_events WHERE clinic_id=%s ORDER BY event_digest',(self.clinic,)).fetchall(),
                bookings=c.execute('SELECT episode_id,slot_id,contact_digest,confirmation_event_digest,confirmation_offer_snapshot FROM nexus_family_pilot_bookings WHERE clinic_id=%s ORDER BY episode_id',(self.clinic,)).fetchall(),
                journals=c.execute('SELECT operation_id,booking_id,source_event_digest,binding_json,state FROM nexus_family_calendar_writes WHERE clinic_id=%s ORDER BY operation_id',(self.clinic,)).fetchall(),
                origins=c.execute('SELECT booking_id,confirmation_json,state,occupancy_state,occupancy_release_json FROM trinity_test_booking_claim WHERE clinic_id=%s ORDER BY booking_id',(self.clinic,)).fetchall())

# Explicit descriptive export for the PG addon runner.
RuntimeEpisodeCase=Case
