"""Disposable PG18 media ACL/RLS; no provider, token or connected database."""
import json,unittest
from rehearse_current_test_finite_custody import Custody,acl
import prepare_current_test_media_once as media
from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import operator_whatsapp_send as operator


class Media(unittest.TestCase):
    def setUp(self):
        fixture=Custody();fixture.setUp()
        self.contact='c'*64;self.recipient='d'*64
        with acl.owner() as con:
            for table in reversed(media.TABLES):con.execute('DROP TABLE IF EXISTS '+table+' CASCADE')
            con.execute(audio.ASSET_SCHEMA_SQL)
            for ddl in operator._SCHEMA:con.execute(ddl.replace('EXISTS nexus_operator_','EXISTS public.nexus_operator_'))
            acl.insert(con,'public.nexus_family_pilot_contacts',dict(clinic_id='nexus-piloto',role='PAI',contact_digest=self.contact,consent_confirmed=True))
            acl.insert(con,'public.nexus_family_pilot_contacts',dict(clinic_id='foreign',role='PAI',contact_digest='e'*64,consent_confirmed=True))
            with con.cursor() as cur:media.prepare_schema(cur,contact=self.contact,recipient=self.recipient)

    def test_exact_preferences_and_media_are_isolated_from_foreign_bindings(self):
        with acl.runtime() as con:
            con.execute('INSERT INTO public.nexus_family_audio_preferences_v1(clinic_id,contact_digest,last_event_digest) VALUES(%s,%s,%s)',('nexus-piloto',self.contact,'a'*64))
        with self.assertRaises(Exception),acl.runtime() as con:
            con.execute('INSERT INTO public.nexus_family_audio_preferences_v1(clinic_id,contact_digest,last_event_digest) VALUES(%s,%s,%s)',('foreign','e'*64,'b'*64))
        with acl.owner() as con:
            con.execute('INSERT INTO public.nexus_family_audio_preferences_v1(clinic_id,contact_digest,last_event_digest) VALUES(%s,%s,%s)',('foreign','e'*64,'b'*64))
        with acl.runtime() as con:
            self.assertEqual(con.execute('SELECT clinic_id FROM public.nexus_family_audio_preferences_v1').fetchall(),[('nexus-piloto',)])
        with self.assertRaises(Exception),acl.runtime() as con:
            con.execute('INSERT INTO public.nexus_operator_whatsapp_attempts(clinic_id,request_id,recipient_digest,payload_digest,claimed_at,state) VALUES(%s,%s,%s,%s,1,%s)',('nexus-piloto','fixture-foreign','e'*64,'a'*64,'attempted'))
        with self.assertRaises(Exception),acl.runtime() as con:
            con.execute('DELETE FROM public.nexus_family_audio_preferences_v1')

    def test_schema_replay_is_refused_and_full_policy_drift_detected(self):
        with self.assertRaises(PermissionError),acl.owner() as con,con.cursor() as cur:
            media.prepare_schema(cur,contact=self.contact,recipient=self.recipient)
        with acl.owner() as con:
            con.execute('ALTER POLICY nia_solo_media ON public.nexus_family_audio_preferences_v1 USING(true) WITH CHECK(true)')
        with self.assertRaises(PermissionError),acl.owner() as con,con.cursor() as cur:
            media.verify_schema(cur,contact=self.contact,recipient=self.recipient)


def run():
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Media))
    print('SOLO_MEDIA_FIXTURE '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),provider_called=False,connected_execution=False)))
    return 0 if r.wasSuccessful() else 1
