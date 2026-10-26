"""WSGI contract + real ingest rollback fixture + real journal dispatch.
No deployed WSGI import; no encrypted custody/PG/Meta end-to-end claim.
"""
from pathlib import Path
import io,sys,unittest
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests')]
from family_runtime_wsgi import build_application,execute_persisted_event
from nexus_adaptacao.family_pilot_pg import NotPilotMessage,_offer_code
import test_runtime_chain as chain
import test_family_pilot_calendar_gate as gate
from test_family_pilot_offer_snapshot import KEY


class WSGITests(unittest.TestCase):
    def setUp(self):
        self.f=chain.RuntimeChain();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.runtime=self.f.runtime
        self.legacy=Mock(return_value=[b'legacy'])
        self.factory=Mock(return_value=self.runtime)
        self.app=build_application(legacy_application=self.legacy,runtime_factory=self.factory,enabled=True)

    def request(self,raw=b'{}',**changes):
        env=dict(PATH_INFO='/webhooks/whatsapp',REQUEST_METHOD='POST',QUERY_STRING='',
            CONTENT_TYPE='application/json',CONTENT_LENGTH=str(len(raw)),
            **{'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':'fixture-signature'})
        env.update(changes);statuses=[]
        body=self.app(env,lambda status,headers:statuses.append(status))
        return statuses,body

    def test_default_off_and_other_routes_preserve_legacy(self):
        self.app=build_application(legacy_application=self.legacy,runtime_factory=self.factory)
        self.assertEqual(self.request()[1],[b'legacy']);self.factory.assert_not_called()
        self.app=build_application(legacy_application=self.legacy,runtime_factory=self.factory,enabled=True)
        self.request(REQUEST_METHOD='GET');self.request(PATH_INFO='/healthz')
        self.assertEqual(self.legacy.call_count,3);self.factory.assert_not_called()

    def test_missing_factory_and_disabled_runtime_fail_closed(self):
        self.app=build_application(legacy_application=self.legacy,enabled=True)
        self.assertEqual(self.request()[0],['503 Service Unavailable'])
        self.app=build_application(legacy_application=self.legacy,runtime_factory=self.factory,enabled=True)
        self.runtime.enabled=False
        self.assertEqual(self.request()[0],['503 Service Unavailable']);self.legacy.assert_not_called()

    def test_ack_requires_ingest_return_and_durable_ack(self):
        turn=dict(ack_authorized=True,new=True,kind='message',event_digest='a'*64)
        with patch.object(self.runtime,'ingest',return_value=turn) as ingest, patch.object(self.runtime,'process') as process:
            self.assertEqual(self.request(),(['200 OK'],[b'ok']))
            ingest.assert_called_once_with(b'{}','fixture-signature');process.assert_not_called()
            turn['ack_authorized']=False
            self.assertEqual(self.request()[0],['503 Service Unavailable'])
        self.legacy.assert_not_called()

    def test_rejections_do_not_fall_back_or_echo_exception(self):
        for exc,status in ((NotPilotMessage(),'403 Forbidden'),(PermissionError('private'),'403 Forbidden'),
                           (ValueError('private'),'400 Bad Request'),(OSError('private'),'503 Service Unavailable')):
            with self.subTest(status=status),patch.object(self.runtime,'ingest',side_effect=exc):
                statuses,body=self.request();self.assertEqual(statuses,[status]);self.assertNotIn(b'private',b''.join(body))
        self.legacy.assert_not_called()

    def test_real_ingest_rolls_back_without_ack_or_dispatch(self):
        f=gate.CalendarGateTests();f.setUp();self.addCleanup(f.doCleanups)
        offer=f.select();f.cur.fail_journal=True
        raw=f.raw(_offer_code(offer,f.template.slot_id,'confirm',KEY),'button_reply')
        # Authenticated-ingress boundary fixture; actual pilot SQL rollback runs.
        with patch.object(self.runtime,'ingest',side_effect=lambda raw,sig:f.ingest(raw)),patch.object(self.runtime,'process') as process:
            self.assertEqual(self.request(raw)[0],['503 Service Unavailable'])
            self.assertTrue(f.conn.rolled_back);self.assertFalse(f.cur.journal)
            process.assert_not_called()
        self.legacy.assert_not_called()

    def test_executor_only_existing_persisted_intent(self):
        f=self.f.f
        with self.assertRaises(ValueError):
            execute_persisted_event(runtime_factory=self.factory,event_digest='c'*64)
        self.assertEqual(f.calls,[])
        result=execute_persisted_event(runtime_factory=self.factory,event_digest=f.event)
        self.assertEqual(result['calendar'].state,'applied')
        self.assertEqual(f.outbox()[0],'queued');self.assertEqual(f.calls,['GET','POST'])


if __name__=='__main__':unittest.main()
