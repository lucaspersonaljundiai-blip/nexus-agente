"""Read-model SQL-contract doubles only; not PostgreSQL or release authority."""
from datetime import datetime,timedelta,timezone
import unittest
from unittest.mock import patch
from nexus_adaptacao import family_pilot_report as m

NOW=datetime(2026,11,2,9,tzinfo=timezone.utc)

class Cursor:
    def __init__(self,*,migrated=True,episodes=(),legacy=()):
        self.migrated=migrated;self.episodes=episodes;self.legacy=legacy;self.rows=[];self.calls=[]
    def fetchone(self):return self.rows.pop(0) if self.rows else None
    def fetchall(self):r=self.rows;self.rows=[];return r
    def execute(self,sql,args=()):
        self.calls.append((sql,args));self.rows=[]
        if sql.startswith('SELECT EXISTS'):self.rows=[(self.migrated,)]
        elif sql.startswith('SELECT role,consent_confirmed'):self.rows=[('PAI',True),('MEDICO',True)]
        elif sql.startswith('SELECT role,slot_id'):self.rows=list(self.legacy)
        elif sql.startswith('SELECT f.role'):
            assert 'j.source_event_digest=f.confirmation_event_digest' in sql
            assert 'b.booking=j.booking_id' in sql
            self.rows=list(self.episodes)
        elif sql.startswith('SELECT COUNT(DISTINCT'):self.rows=[(0,0,0,0)]
        elif sql.startswith('SELECT opens_at'):self.rows=[(NOW,NOW+timedelta(hours=2))]
        elif sql.startswith(('SELECT delivery_state','SELECT outcome','SELECT provider_state','CREATE TABLE')):pass
        else:raise AssertionError(sql)


def episode(key,*,active=True,pending=None,revision=0,state='applied',slot='slot'):
    return ('PAI',slot,key,'booking-'+key,state,active,pending,revision,NOW,NOW+timedelta(hours=1))

class Tests(unittest.TestCase):
    def setUp(self):
        for target,value in [('nexus_adaptacao.family_pilot_report.bootstrap',None),
                             ('nexus_adaptacao.family_pilot_report.phase','closed'),
                             ('nexus_adaptacao.family_pilot_receipts.install_schema',None)]:
            p=patch(target,return_value=value);p.start();self.addCleanup(p.stop)
    def test_cancelled_history_and_current_successor_are_not_collapsed(self):
        cur=Cursor(episodes=[episode('old',active=False,revision=1),episode('new')])
        report=m.prepare_family_report(cur,'clinic',episodes_enabled=True)
        app=report['appointments'];person=app['participants']['pai']
        self.assertEqual(app['historical_episode_count'],2)
        self.assertEqual(app['fictional_confirmed'],1)
        self.assertEqual(app['cancelled_episode_count'],1)
        self.assertEqual(person['current_episode']['episode_id'],'new')
        self.assertTrue(person['confirmed']);self.assertIsNone(app['unique_slots'])
        self.assertFalse(app['availability_verified_by_report'])
        self.assertIn('episodios historicos: 2',m.render_family_report(report))
    def test_unknown_or_pending_is_not_current_confirmation(self):
        for row in (episode('x',state='unknown'),episode('x',pending='uncertain'),
                    episode('x',active=False,revision=1)):
            app=m.prepare_family_report(Cursor(episodes=[row]),'clinic',episodes_enabled=True)['appointments']
            self.assertFalse(app['participants']['pai']['confirmed'])
            self.assertEqual(app['fictional_confirmed'],0)
    def test_duplicate_current_or_duplicate_episode_rejected(self):
        for records in ([episode('x'),episode('y')],[episode('x'),episode('x')]):
            with self.assertRaises(ValueError):
                m.prepare_family_report(Cursor(episodes=records),'clinic',episodes_enabled=True)
    def test_migrated_schema_requires_explicit_mode_even_one_cancelled_row(self):
        with self.assertRaisesRegex(ValueError,'episode-aware'):
            m.prepare_family_report(Cursor(episodes=[episode('old',active=False)]),'clinic')
    def test_legacy_unchanged_shape_and_duplicate_role_fails_closed(self):
        app=m.prepare_family_report(Cursor(migrated=False,legacy=[('PAI','slot')]),'clinic')['appointments']
        self.assertEqual(app['fictional_confirmed'],1);self.assertTrue(app['unique_slots'])
        self.assertNotIn('episodes',app)
        with self.assertRaisesRegex(ValueError,'Historical bookings'):
            m.prepare_family_report(Cursor(migrated=False,legacy=[('PAI','slot'),('PAI','other')]),'clinic')
    def test_reschedule_does_not_label_initial_slot_current(self):
        app=m.prepare_family_report(Cursor(episodes=[episode('new',revision=1)]),'clinic',episodes_enabled=True)['appointments']
        self.assertIsNone(app['participants']['pai']['booked_slot'])
        self.assertEqual(app['participants']['pai']['current_episode']['starts_at_utc'],NOW.isoformat())

if __name__=='__main__':unittest.main()
