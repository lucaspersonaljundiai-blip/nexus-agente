"""No provider/network/connected writes. Test authorization boundaries only."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
import unittest
from unittest.mock import patch
from nexus_adaptacao import operator_whatsapp_send as sender
from nexus_adaptacao import family_professional_notice as notice
from nexus_adaptacao.operator_supervisor_wsgi import OperatorSupervisorApplication

class PilotControlAudit(unittest.TestCase):
    def test_sender_disabled_by_default(self):
        with self.assertRaises(sender.SendError):sender._config({})
    def test_other_recipient_denied_before_durable_claim_or_http(self):
        config=dict(recipient='5511999999999',clinic='fixture',key=b'k'*32)
        with patch.object(sender,'_claim') as claim,patch.object(sender,'_post_once') as http:
            with self.assertRaises(sender.SendError) as error:
                sender.send_once(config,dict(request_id='fixture-request-01',to='5511888888888',text='Fictitious test'))
            self.assertEqual(error.exception.code,'recipient_not_authorized')
            claim.assert_not_called();http.assert_not_called()
    def test_disabled_notice_never_sends(self):
        with patch.object(sender,'send_once') as send:
            r=notice.notify_applied_booking({},clinic_id='fixture',operation_id='operation',source_event_digest='a'*64,contact_digest='b'*64,current_authority=lambda:True)
            self.assertEqual(r['external_attempts_this_call'],0);send.assert_not_called()
    def test_supervisor_default_off_does_not_compose_or_connect(self):
        app=OperatorSupervisorApplication({});statuses=[]
        with patch.object(app,'_compose') as compose:
            list(app({'PATH_INFO':'/operator/pilot/supervisor/start','REQUEST_METHOD':'POST'},lambda status,headers:statuses.append(status)))
            compose.assert_not_called()
        self.assertTrue(statuses and not statuses[0].startswith('2'))

if __name__=='__main__':unittest.main()
