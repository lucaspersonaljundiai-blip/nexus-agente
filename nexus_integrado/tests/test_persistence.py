"""Persistência real SQLite (mas somente dados fictícios e sem envio/Google)."""
from __future__ import annotations
import concurrent.futures
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.dashboard import OperationalEvent, SlotState
from nexus_adaptacao.persistence import NexusStore, EventConflict
from demo_persistence import seed, append

AT = datetime(2026,10,20,14,0,tzinfo=timezone.utc)


def ev(id='e1',clinic='horizonte',kind='new_booking_confirmed',specialty='Medicina',
       at=AT,booking='b1',origin='cancelamento',price='200.00'):
    if kind != 'new_booking_confirmed':
        origin,price=None,None
    return OperationalEvent(id,clinic,at,kind,specialty,booking,origin,price)


def slot(id='s1',clinic='horizonte',specialty='Medicina',offset=2,state='livre'):
    return SlotState(id,clinic,AT+timedelta(hours=offset),specialty,state)


class DBCase(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file=Path(self.temp.name)/'isolated.sqlite'
        self.store=NexusStore(self.file)

    def rpt(self,**kwargs):
        return self.store.report(clinic_id=kwargs.pop('clinic_id','horizonte'),
                                 end=kwargs.pop('end',AT+timedelta(hours=1)),**kwargs)

    def test_database_created(self): self.assertTrue(self.file.exists())
    def test_schema_version(self):
        with sqlite3.connect(self.file) as db:
            self.assertEqual(db.execute('pragma user_version').fetchone()[0],1)
    def test_file_permissions(self):
        import os
        if os.name=='posix': self.assertEqual(self.file.stat().st_mode&0o777,0o600)
    def test_first_event_insert(self): self.assertTrue(self.store.append_event(ev()))
    def test_identical_event_idempotent(self):
        self.assertTrue(self.store.append_event(ev()))
        self.assertFalse(self.store.append_event(ev()))
        self.assertEqual(self.rpt()['new_bookings'],1)
    def test_reload_idempotent(self):
        self.store.append_event(ev())
        self.assertFalse(NexusStore(self.file).append_event(ev()))
    def test_conflicting_duplicate_rejected(self):
        self.store.append_event(ev())
        with self.assertRaises(EventConflict): self.store.append_event(ev(price='500.00'))
    def test_conflict_does_not_overwrite(self):
        self.store.append_event(ev())
        try: self.store.append_event(ev(price='500.00'))
        except EventConflict: pass
        self.assertEqual(self.rpt()['potential_brl'],'200.00')
    def test_same_id_different_clinic(self):
        self.store.append_event(ev())
        self.assertTrue(self.store.append_event(ev(clinic='movimento')))
    def test_other_clinic_not_counted(self):
        self.store.append_event(ev(clinic='movimento'))
        self.assertEqual(self.rpt()['new_bookings'],0)
    def test_other_clinic_can_read_own(self):
        self.store.append_event(ev(clinic='movimento'))
        self.assertEqual(self.rpt(clinic_id='movimento')['new_bookings'],1)
    def test_pseudonym_no_person_columns(self):
        with sqlite3.connect(self.file) as db:
            columns=[col[1] for col in db.execute('pragma table_info(operational_events)')]
        self.assertNotIn('patient_name',columns)
        self.assertNotIn('phone',columns)
        self.assertNotIn('cpf',columns)
    def test_money_decimal_canonical_idempotent(self):
        self.store.append_event(ev(price='200.0'))
        self.assertFalse(self.store.append_event(ev(price=Decimal('200.00'))))
    def test_timezone_equivalent_idempotent(self):
        self.store.append_event(ev())
        brasil=timezone(timedelta(hours=-3))
        self.assertFalse(self.store.append_event(ev(at=AT.astimezone(brasil))))
    def test_price_rejects_negative(self):
        with self.assertRaises(ValueError): self.store.append_event(ev(price='-1'))
    def test_price_rejects_nan(self):
        with self.assertRaises(ValueError): self.store.append_event(ev(price='NaN'))
    def test_event_fuso_required(self):
        with self.assertRaises(ValueError): self.store.append_event(ev(at=AT.replace(tzinfo=None)))
    def test_advances_not_revenue(self):
        self.store.append_event(ev(kind='advance_confirmed'))
        r=self.rpt()
        self.assertEqual((r['new_bookings'],r['potential_brl'],r['advances']),(0,'0.00',1))
    def test_report_booking_dedup(self):
        self.store.append_event(ev())
        self.store.append_event(ev(id='e2'))
        self.assertEqual(self.rpt()['new_bookings'],1)
    def test_report_price_is_not_double(self):
        self.store.append_event(ev())
        self.store.append_event(ev(id='e2'))
        self.assertEqual(self.rpt()['potential_brl'],'200.00')
    def test_report_origin_cascade(self):
        self.store.append_event(ev(origin='cascata'))
        self.assertEqual(self.rpt()['by_origin']['cascata'],1)
    def test_report_preexisting_not_recovered(self):
        self.store.append_event(ev(origin='vaga_preexistente'))
        self.assertEqual(self.rpt()['recovered'],0)
    def test_event_filter_start_inclusive(self):
        self.store.append_event(ev(at=AT-timedelta(days=7)))
        self.assertEqual(self.rpt(end=AT,days=7)['new_bookings'],1)
    def test_event_filter_end_exclusive(self):
        self.store.append_event(ev())
        self.assertEqual(self.rpt(end=AT)['new_bookings'],0)
    def test_filter_specialty(self):
        self.store.append_event(ev())
        self.assertEqual(self.rpt(specialty='Fisioterapia')['new_bookings'],0)
        self.assertEqual(self.rpt(specialty='Medicina')['new_bookings'],1)
    def test_invalid_days_low(self):
        with self.assertRaises(ValueError): self.rpt(days=0)
    def test_invalid_days_high(self):
        with self.assertRaises(ValueError): self.rpt(days=367)
    def test_invalid_end_naive(self):
        with self.assertRaises(ValueError): self.rpt(end=AT.replace(tzinfo=None))
    def test_missing_clinic(self):
        with self.assertRaises(ValueError): self.store.report(clinic_id='',end=AT)
    def test_no_snapshot_is_stale(self):
        r=self.rpt()
        self.assertTrue(r['snapshot_stale'])
        self.assertTrue(r['snapshot_missing'])
        self.assertEqual(r['free_slots'],0)
    def test_snapshot_added(self):
        n=self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        self.assertEqual(n,1)
        self.assertEqual(self.rpt()['free_slots'],1)
    def test_snapshot_future_not_in_historic_window(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        self.assertEqual(self.rpt(days=7)['free_slots'],1)
    def test_snapshot_outside_horizon(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot(offset=24*12)],observed_at=AT)
        self.assertEqual(self.rpt()['free_slots'],0)
    def test_snapshot_occupied_and_blocked(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot(),slot('s2',state='ocupado'),slot('s3',state='bloqueado')],observed_at=AT)
        r=self.rpt()
        self.assertEqual((r['free_slots'],r['occupied_slots'],r['blocked_slots']),(1,1,1))
    def test_snapshot_replace_not_append(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot('s1'),slot('s2')],observed_at=AT)
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot('s3')],observed_at=AT+timedelta(seconds=1))
        self.assertEqual(self.rpt()['slots_sampled'],1)
    def test_empty_snapshot_clears(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[],observed_at=AT+timedelta(seconds=1))
        self.assertEqual(self.rpt()['slots_sampled'],0)
        self.assertFalse(self.rpt()['snapshot_missing'])
    def test_snapshot_wrong_clinic_fail_closed(self):
        with self.assertRaises(ValueError):self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot(clinic='movimento')],observed_at=AT)
        self.assertTrue(self.rpt()['snapshot_missing'])
    def test_snapshot_wrong_specialty_fail_closed(self):
        with self.assertRaises(ValueError):self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot(specialty='Estética')],observed_at=AT)
    def test_snapshot_duplicate_slot_fail_closed(self):
        with self.assertRaises(ValueError):self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot(),slot()],observed_at=AT)
    def test_snapshot_older_rejected(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        with self.assertRaises(ValueError):self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[],observed_at=AT-timedelta(seconds=1))
        self.assertEqual(self.rpt()['free_slots'],1)
    def test_snapshot_same_time_rejected(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        with self.assertRaises(ValueError):self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[],observed_at=AT)

    def test_snapshot_same_time_same_contents_is_idempotent(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        self.assertEqual(self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT),1)
    def test_snapshot_empty_other_clinic_not_deleted(self):
        self.store.replace_snapshot(clinic_id='movimento',specialty='Medicina',slots=[slot(clinic='movimento')],observed_at=AT)
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[],observed_at=AT)
        self.assertEqual(self.rpt(clinic_id='movimento')['free_slots'],1)
    def test_specialties_clinic_scoped(self):
        self.store.append_event(ev(specialty='Medicina'))
        self.store.append_event(ev(id='e2',clinic='movimento',specialty='Estética'))
        self.assertEqual(self.store.specialties(clinic_id='horizonte'),['Medicina'])
    def test_specialties_from_snapshot(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Odontologia',slots=[],observed_at=AT)
        self.assertEqual(self.store.specialties(clinic_id='horizonte'),['Odontologia'])
    def test_stale_snapshot(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        self.assertTrue(self.rpt(end=AT+timedelta(minutes=16))['snapshot_stale'])
    def test_fresh_snapshot(self):
        self.store.replace_snapshot(clinic_id='horizonte',specialty='Medicina',slots=[slot()],observed_at=AT)
        self.assertFalse(self.rpt(end=AT+timedelta(minutes=5))['snapshot_stale'])
    def test_snapshot_other_clinic_not_visible(self):
        self.store.replace_snapshot(clinic_id='movimento',specialty='Medicina',slots=[slot(clinic='movimento')],observed_at=AT)
        self.assertEqual(self.rpt()['free_slots'],0)
    def test_report_source_label_demo(self):
        r=self.rpt()
        self.assertTrue(r['demo_only'])
        self.assertFalse(r['automated_sync_enabled'])
    def test_concurrent_duplicate_event_one_insert(self):
        def write(_):return NexusStore(self.file).append_event(ev())
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            values=list(pool.map(write,range(16)))
        self.assertEqual(values.count(True),1)
        self.assertEqual(values.count(False),15)
    def test_concurrent_conflicting_event_rejected(self):
        def write(i):
            try:return NexusStore(self.file).append_event(ev(price='200' if i%2 else '250'))
            except EventConflict:return 'conflict'
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            values=list(pool.map(write,range(12)))
        self.assertEqual(values.count(True),1)
        self.assertEqual(values.count('conflict'),6)
    def test_reject_unsupported_schema(self):
        with sqlite3.connect(self.file) as db:db.execute('pragma user_version=99')
        with self.assertRaises(RuntimeError):NexusStore(self.file)
    def test_seed_demo_events(self):
        count=seed(self.file,reference=AT)
        self.assertGreater(count,0)
        self.assertGreater(self.rpt()['new_bookings'],0)
    def test_seed_idempotent(self):
        self.assertGreater(seed(self.file,reference=AT),0)
        self.assertEqual(seed(self.file,reference=AT),0)
    def test_seed_does_not_mix_clinics(self):
        seed(self.file,reference=AT)
        self.assertEqual(self.rpt()['clinic_id'],'horizonte')
    def test_append_demo_event(self):
        before=self.rpt()['new_bookings']
        append(self.file,reference=AT)
        self.assertEqual(self.rpt()['new_bookings'],before+1)
    def test_append_demo_automatically_branded(self):
        append(self.file,reference=AT)
        self.assertEqual(self.rpt()['by_origin']['cascata'],1)
    def test_independent_store_same_db(self):
        self.store.append_event(ev())
        self.assertEqual(NexusStore(self.file).report(clinic_id='horizonte',end=AT+timedelta(hours=1))['new_bookings'],1)


if __name__=='__main__':unittest.main()
