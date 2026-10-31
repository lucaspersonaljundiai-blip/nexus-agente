"""Four synthetic participants: actual ingest with SQL doubles, never real I/O.

Not HMAC ingress, PostgreSQL locking, delivery, Google, or E2E evidence.
Enrollment is a fixture, not proof of permission. No operator principal/admin
record is created. Short offer TTL remains separate from the 2-hour window.
"""
import copy
from datetime import datetime, timedelta
import json
import unittest
from nexus_adaptacao import family_pilot_pg as p
from nexus_adaptacao.family_role_policy import allowed_patient_roles, role_allowed
from nexus_adaptacao.family_pilot_window import phase
from test_family_pilot_pg import offline_service_connection, event, PHONE
from test_family_confirmation_provenance import CaptureCursor, Connection
from test_family_pilot_offer_snapshot import KEY, NOW, TTL

ROLES=('PAI','ESPOSA','MAE','IRMA')
SEND_POLICY={'NEXUS_FAMILY_MULTI_ROLE_APPROVED':'1',
             'NEXUS_FAMILY_SEND_ALLOWED_ROLES':','.join(ROLES)}

class FourCursor(CaptureCursor):
    def __init__(self):
        super().__init__();self.window=(NOW,NOW+timedelta(hours=2))
        self.contacts={};self.audit=[];self.delivery={}
    def execute(self,sql,args=()):
        if sql.startswith('SELECT role,consent_confirmed'):
            self.calls.append((sql,args));row=self.contacts.get(args)
            self.result=[row] if row is not None else [];return
        if sql.startswith('UPDATE nexus_family_pilot_contacts'):
            self.calls.append((sql,args));role,_=self.contacts[args]
            self.contacts[args]=(role,'consent_confirmed=TRUE' in sql);return
        if sql.startswith('INSERT INTO nexus_family_pilot_audit'):
            self.audit.append(args);self.calls.append((sql,args));return
        if sql.startswith('INSERT INTO nexus_family_pilot_events'):
            self.delivery[args[:2]]=args[-1]
        if sql.startswith('INSERT INTO nexus_family_pilot_bookings'):
            # SQL-contract assertion; not PostgreSQL execution evidence.
            assert "c.consent_confirmed=TRUE" in sql
            assert "c.role IN ('PAI','ESPOSA','MAE','IRMA')" in sql
            role,consent=self.contacts.get((args[0],args[2]),(None,False))
            if not consent or role not in ROLES:
                self.calls.append((sql,args));self.rowcount=0;return
        super().execute(sql,args)

class FourConnection(Connection):
    def __enter__(self):
        super().__enter__();self.extra=copy.deepcopy((self.cur.contacts,self.cur.audit,self.cur.delivery));return self
    def __exit__(self,typ,value,tb):
        if typ:self.cur.contacts,self.cur.audit,self.cur.delivery=self.extra
        return super().__exit__(typ,value,tb)

class FourParticipantsTests(unittest.TestCase):
    def setUp(self):
        self.clinic='four-fictional-participants';self.cur=FourCursor();self.sequence=0
        self.phones={role:'551199990000'+str(i) for i,role in enumerate(ROLES)}
        self.contacts={role:p._digest(KEY,'family_contact',self.clinic,phone) for role,phone in self.phones.items()}
        for role,digest in self.contacts.items():self.cur.contacts[(self.clinic,digest)]=(role,False)
    def send(self,role,text,kind='text',identity=None):
        self.sequence+=1
        raw=json.loads(event(sender_id=self.phones[role],text=text,identity=identity or 'wamid.fixture.'+str(self.sequence)))
        if kind!='text':
            msg=raw['entry'][0]['changes'][0]['value']['messages'][0]
            msg.pop('text');msg['type']='interactive';msg['interactive']={'type':kind,kind:{'id':text}}
        with offline_service_connection(lambda *a,**k:FourConnection(self.cur)):
            return p.ingest_pilot_message(json.dumps(raw).encode(),clinic_id=self.clinic,digest_key=KEY,
                test_phone_number_id=PHONE,dsn='postgresql://fixture-never-connected',offer_ttl_seconds=TTL)
    def offer(self,role):
        return json.loads(self.cur.sessions[(self.clinic,self.contacts[role])]['offer_snapshot'])
    def ready(self,role):
        self.send(role,'ACEITO')
        for text in ('1','1','2'):self.send(role,text)
        return self.offer(role)
    def test_individual_optins_and_stop_only_one_without_admin(self):
        for role in ROLES:
            result=self.send(role,'NEXUS PILOTO')
            self.assertIsNone(result['reply']);self.assertIsNone(result['sender'])
        self.assertFalse(self.cur.sessions);self.assertFalse(self.cur.bookings)
        for index,role in enumerate(ROLES):
            self.send(role,'ACEITO')
            for j,other in enumerate(ROLES):
                self.assertEqual(j<=index,self.cur.contacts[(self.clinic,self.contacts[other])][1])
        before=copy.deepcopy(self.cur.sessions)
        stopped=self.send('PAI','PARAR',identity='wamid.fixture.stop')
        self.assertIsNone(stopped['reply']);self.assertIsNone(stopped['sender'])
        self.assertFalse(self.cur.contacts[(self.clinic,self.contacts['PAI'])][1])
        for role in ROLES[1:]:
            self.assertTrue(self.cur.contacts[(self.clinic,self.contacts[role])][1])
            self.assertEqual(before[(self.clinic,self.contacts[role])],self.cur.sessions[(self.clinic,self.contacts[role])])
            self.assertIsNotNone(self.send(role,'1')['reply'])
        self.assertIsNone(self.send('PAI','1')['reply'])
        count=len(self.cur.audit)
        self.assertFalse(self.send('PAI','PARAR',identity='wamid.fixture.stop')['new'])
        self.assertEqual(count,len(self.cur.audit))
        self.assertEqual(set(ROLES),{r for r,c in self.cur.contacts.values()})
        self.assertFalse(any('nexus_operator_v1' in sql for sql,_ in self.cur.calls))
    def test_four_distinct_bookings_and_each_confirmation_replay_is_inert(self):
        for role in ROLES:
            offer=self.ready(role);slot=offer['options'][0][0]
            self.send(role,p._offer_code(offer,slot,'select',KEY),kind='list_reply')
            code=p._offer_code(offer,slot,'confirm',KEY);identity='wamid.confirm.'+role
            result=self.send(role,code,kind='button_reply',identity=identity)
            self.assertIn('CONFIRMADA',result['reply']);self.assertFalse(result['real_booking'])
            snapshot=copy.deepcopy((self.cur.bookings,self.cur.sessions,self.cur.events,self.cur.audit))
            self.assertFalse(self.send(role,code,kind='button_reply',identity=identity)['new'])
            self.assertEqual(snapshot,(self.cur.bookings,self.cur.sessions,self.cur.events,self.cur.audit))
        self.assertEqual(4,len(self.cur.bookings));self.assertEqual(4,len({slot for clinic,slot in self.cur.bookings}))
        self.assertEqual(set(ROLES),{row[2] for row in self.cur.audit if row[-1]=='confirmed'})
    def test_two_hour_window_does_not_extend_short_offer_ttl(self):
        offers={role:self.ready(role) for role in ROLES}
        for offer in offers.values():
            self.assertEqual(TTL,offer['ttl_seconds'])
            self.assertEqual(timedelta(seconds=TTL),datetime.fromisoformat(offer['expires'])-datetime.fromisoformat(offer['created']))
        self.cur.now=NOW+timedelta(seconds=TTL)
        self.assertEqual('open',phase(self.cur,self.clinic))
        for role,offer in offers.items():
            result=self.send(role,p._offer_code(offer,offer['options'][0][0],'select',KEY),kind='list_reply')
            self.assertIn('venceu',result['reply']);self.assertNotEqual(offer['id'],self.offer(role)['id'])
        self.assertFalse(self.cur.bookings)
    def test_role_allowlist_requires_explicit_policy_and_never_admin_or_doctor(self):
        self.assertEqual(('PAI',),allowed_patient_roles({}))
        self.assertEqual(set(ROLES),set(allowed_patient_roles(SEND_POLICY)))
        for role in ROLES:self.assertTrue(role_allowed(role,SEND_POLICY))
        for forbidden in ('MEDICO','ADMIN','ROOT','OWNER','operator'):
            self.assertFalse(role_allowed(forbidden,SEND_POLICY))
            with self.assertRaises(PermissionError):allowed_patient_roles(SEND_POLICY|{'NEXUS_FAMILY_SEND_ALLOWED_ROLES':'PAI,'+forbidden})
        with self.assertRaises(PermissionError):allowed_patient_roles({'NEXUS_FAMILY_SEND_ALLOWED_ROLES':','.join(ROLES)})
