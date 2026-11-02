"""Temporary SQLite SQL translation; not PG constraints/locking/authentication."""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nexus_adaptacao.family_calendar_provider_pg import (
    ApprovedConfiguration, FamilyCalendarProviderPG, ProviderUnavailable, OfferRefreshRequired,
)
from nexus_adaptacao.family_calendar_write_pg import _encode
from nexus_adaptacao.google_readonly import GoogleBusySnapshot, CalendarReadOnlyError
from nexus_adaptacao.rules import ServiceProfile, Practitioner, Slot, Appointment
from test_family_calendar_write_pg import FixtureHooks, guard_sql


# Test-only binding parameter; production tenant guards remain unchanged.
FIXTURE_CLINIC = 'clinic'

class ProviderTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket','socket.create_connection'):
            guard=patch(name,side_effect=AssertionError('Network forbidden'))
            guard.start(); self.addCleanup(guard.stop)
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'fixture.sqlite'
        self.now=datetime(2026,10,26,12,tzinfo=timezone.utc)
        self.start=self.now+timedelta(days=1)
        self.contact='a'*64; self.source='b'*64; self.active=0; self.locked=False
        self.authorized=True; self.owner_approved=True; self.holds=[]; self.blockers=()
        self.reader_calls=0; self.read_error=False; self.config_drift=False
        self.config=ApprovedConfiguration(FIXTURE_CLINIC,'test@example.invalid','rev1','host-approved',
            ServiceProfile('service','test',30,buffer_before_minutes=5,buffer_after_minutes=5),
            Practitioner('professional',frozenset(['test'])),'unit',
            (Slot('slot','service','professional','unit',self.start,self.start+timedelta(minutes=35),
                  source_version='rev1'),),120)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript('''
                CREATE TABLE nexus_family_calendar_configurations(clinic_id,revision,configuration_sha,configuration_json,
                  PRIMARY KEY(clinic_id,revision),UNIQUE(clinic_id,configuration_sha));
                CREATE TABLE nexus_family_calendar_evidence(clinic_id,evidence_id,configuration_sha,query_started_at,observed_at,snapshot_json,
                  PRIMARY KEY(clinic_id,evidence_id),UNIQUE(clinic_id,configuration_sha,query_started_at));
                CREATE TABLE nexus_family_calendar_selections(clinic_id,contact_digest,offer_id,slot_id,selection_event_digest,selected_at,
                  PRIMARY KEY(clinic_id,contact_digest,offer_id));
                CREATE TABLE nexus_family_calendar_revalidations(clinic_id,source_event_digest,contact_digest,offer_id,evidence_id,selected_at,binding_fingerprint,
                  PRIMARY KEY(clinic_id,source_event_digest));
                CREATE TABLE nexus_family_pilot_sessions(clinic_id,contact_digest,offer_snapshot,PRIMARY KEY(clinic_id,contact_digest));
                ''')
        self.provider=FamilyCalendarProviderPG(self.connect,lambda cur,clinic:self.config,
            lambda cur,config:self.authorized,self.authority,reader=self.reader,enabled=True)

    @contextmanager
    def connect(self):
        test=self
        class Cursor:
            def __init__(self,db): self.cur=db.cursor(); self.clock=False
            def execute(self,sql,args=()):
                guard_sql(self,sql)
                self.clock=sql=='SELECT CLOCK_TIMESTAMP()'
                if not self.clock:
                    self.cur.execute(sql.replace(' FOR UPDATE OF b,e','').replace(' FOR UPDATE','').replace('%s','?'),args)
            @property
            def rowcount(self): return self.cur.rowcount
            def fetchone(self): return (test.now,) if self.clock else self.cur.fetchone()
            def close(self): self.cur.close()
        class Connection:
            def __init__(self,db): self.db=db
            def cursor(self): return Cursor(self.db)
        with closing(sqlite3.connect(self.path)) as db:
            self.active+=1
            try:
                with db: yield Connection(db)
            finally: self.active-=1

    @contextmanager
    def authority(self,clinic,digest):
        self.assertEqual((clinic,digest),(FIXTURE_CLINIC,self.contact))
        self.locked=True
        try: yield self
        finally: self.locked=False

    def appointments(self,cur,config,binding):
        self.assertTrue(self.locked); self.assertGreater(self.active,0)
        return tuple(self.holds)

    def begin(self,cur):
        self.assertTrue(self.locked)
        self.assertGreater(self.active,0)
        cur._begun=True

    def prepare(self,cur,binding): FixtureHooks(self.check).prepare(cur,binding)
    def claim(self,cur,binding,*,recovery=False):
        FixtureHooks(self.check).claim(cur,binding,recovery=recovery)
    def finalize(self,cur,binding,outcome): FixtureHooks(self.check).finalize(cur,binding,outcome)

    def check(self,cur,binding):
        self.assertTrue(self.locked)
        return self.owner_approved

    def reader(self,config,grant,start,end,now):
        self.assertEqual(self.active,0,'Reader called inside SQL scope')
        self.reader_calls+=1
        if self.read_error: raise CalendarReadOnlyError('offline incomplete read')
        if self.config_drift: self.config=replace(self.config,revision='rev2')
        fingerprint=hashlib.sha256('|'.join(f'{b.appointment_id}:{b.start.isoformat()}:{b.end.isoformat()}'
            for b in sorted(self.blockers,key=lambda b:(b.start,b.appointment_id))).encode()).hexdigest()
        return GoogleBusySnapshot(config.calendar_id,config.practitioner.professional_id,config.unit_id,
            start,end,now,self.blockers,fingerprint)

    def refresh(self):
        return self.provider.refresh(FIXTURE_CLINIC,object(),self.start-timedelta(days=1),self.start+timedelta(days=1))

    def options(self):
        before=self.reader_calls
        with self.provider(FIXTURE_CLINIC,self.contact) as scope, self.connect() as conn, closing(conn.cursor()) as cur:
            scope.begin(cur)
            result=scope.options(cur)
        self.assertEqual(self.reader_calls,before)
        return result

    def prepare_selection(self):
        evidence=self.refresh(); template=self.options()[0][1]
        self.now+=timedelta(seconds=1)
        offer={'v':1,'id':'A'*32,'clinic':FIXTURE_CLINIC,'contact':self.contact,
            'created':(self.now-timedelta(seconds=1)).isoformat(),
            'expires':(self.now+timedelta(seconds=100)).isoformat(),
            'options':[['slot',self.start.isoformat()]],'calendar_bindings':{'slot':_encode(template)},
            'selected_at':self.now.isoformat()}
        with self.provider(FIXTURE_CLINIC,self.contact) as scope,self.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            scope.record_selection(cur,offer,'slot','c'*64,self.now)
            cur.execute('INSERT INTO nexus_family_pilot_sessions VALUES(%s,%s,%s)',
                (FIXTURE_CLINIC,self.contact,json.dumps(offer)))
        binding=replace(template,source_event_digest=self.source,offer_sha256='d'*64)
        return offer,binding,evidence

    def test_refresh_persists_and_post_click_revalidation_is_local(self):
        offer,binding,original=self.prepare_selection()
        with self.provider(FIXTURE_CLINIC,self.contact) as scope,self.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            with self.assertRaisesRegex(ProviderUnavailable,'after selection'):
                scope.revalidate_selection(cur,binding,offer)
        self.now+=timedelta(seconds=1); newer=self.refresh()
        self.assertNotEqual(original,newer)
        self.assertEqual(self.options()[0][1].availability_ref,original)
        calls=self.reader_calls
        with self.provider(FIXTURE_CLINIC,self.contact) as scope,self.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            self.assertTrue(scope.revalidate_selection(cur,binding,offer))
            self.assertTrue(scope.check(cur,binding))
        self.assertEqual(calls,self.reader_calls)
        with self.provider.write_authority(binding) as check,self.connect() as conn,closing(conn.cursor()) as cur:
            check.begin(cur)
            self.assertTrue(check(cur,binding))
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute('SELECT evidence_id,selected_at FROM nexus_family_calendar_revalidations').fetchone()
            self.assertEqual(row,(newer,offer['selected_at']))

    def test_absent_authority_and_unauthenticated_configuration_fail_closed(self):
        self.provider.authority=None
        with self.assertRaises(ProviderUnavailable): self.refresh()
        self.assertEqual(self.reader_calls,0)
        self.provider.authority=self.authority; self.authorized=False
        with self.assertRaises(ProviderUnavailable): self.refresh()
        self.assertEqual(self.reader_calls,0)

    def test_disabled_and_missing_persisted_evidence_fail_closed(self):
        self.provider.enabled=False
        with self.assertRaises(ProviderUnavailable): self.options()
        self.provider.enabled=True
        with self.assertRaises(ProviderUnavailable): self.options()
        self.assertEqual(self.reader_calls,0)

    def test_partial_read_does_not_replace_evidence(self):
        original=self.refresh(); self.read_error=True; self.now+=timedelta(seconds=1)
        with self.assertRaises(CalendarReadOnlyError): self.refresh()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT evidence_id FROM nexus_family_calendar_evidence').fetchall(),[(original,)])

    def test_config_drift_during_read_persists_nothing(self):
        self.config_drift=True
        with self.assertRaises(ProviderUnavailable): self.refresh()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM nexus_family_calendar_evidence').fetchone()[0],0)

    def test_expired_future_and_buffer_coverage_fail_closed(self):
        self.refresh(); self.now+=timedelta(seconds=121)
        with self.assertRaises(OfferRefreshRequired): self.options()
        self.now-=timedelta(seconds=122)
        with self.assertRaises(ProviderUnavailable): self.options()
        self.now+=timedelta(seconds=2)
        with self.assertRaisesRegex(ProviderUnavailable,'buffers'):
            self.provider.refresh(FIXTURE_CLINIC,object(),self.start,self.start+timedelta(hours=1))

    def test_common_unknown_hold_and_buffer_overlap_block_options(self):
        self.refresh()
        # Begins exactly at clinical end, but overlaps protected buffer.
        self.holds=[Appointment('hold','other','professional','other-unit',
            self.start+timedelta(minutes=30),self.start+timedelta(minutes=40),status='unknown')]
        self.assertEqual(self.options(),())
        self.holds=[]; self.owner_approved=False
        self.assertEqual(self.options(),())

    def test_scope_tamper_and_old_configuration_rejected(self):
        self.refresh()
        self.config=replace(self.config,calendar_id='other@example.invalid')
        with self.assertRaises(ProviderUnavailable): self.options()
        self.now+=timedelta(seconds=1)
        with self.assertRaisesRegex(ProviderUnavailable,'Immutable configuration'):
            self.refresh()

    def test_selected_at_cannot_be_invented_or_changed(self):
        offer,binding,original=self.prepare_selection()
        self.now+=timedelta(seconds=1); self.refresh()
        offer['selected_at']=(self.now-timedelta(seconds=10)).isoformat()
        with self.provider(FIXTURE_CLINIC,self.contact) as scope,self.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            with self.assertRaisesRegex(ProviderUnavailable,'explicit selection'):
                scope.revalidate_selection(cur,binding,offer)


if __name__=='__main__': unittest.main()
