from datetime import datetime,timedelta,timezone
import base64
from urllib.parse import urlsplit, unquote
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao import google_service_config_approval_ui as ui


class CurrentTestConfigTarget(unittest.TestCase):
    def env(self,target='current-test-v1'):
        now=datetime(2030,1,1,12,tzinfo=timezone.utc)
        host,database=ui.TARGETS[target]
        return {ui.TARGET_SETTING:target,ui.DSN_SETTING:'postgresql://'+ui.ROLE+':fixture@'+host+'/'+database+'?sslmode=require',
            'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['nexus-piloto-admin','nexus-piloto',ui.CALENDAR,'123456']]),
            'NEXUS_GOOGLE_ORIGIN':'https://fixture.example',
            ui.PROPOSAL_SETTING:json.dumps(dict(effective_from=now.isoformat(),valid_until=(now+timedelta(hours=2)).isoformat(),
                slot_starts=[(now+timedelta(minutes=15*i)).isoformat() for i in range(4)]))}

    def test_current_target_requires_explicit_profile_and_fixed_approver_role(self):
        env=self.env();dsn,_,_,content=ui.configuration(env)
        self.assertIn('/nexus_whatsapp_inbox_teste?',dsn)
        self.assertEqual(content.service_id,'consulta-piloto')
        self.assertEqual(len(content.scheduling_rules.candidates),4)
        self.assertEqual(content.scheduling_rules.candidates[0].slot_id,'nexus-pilot-slot-01')
        del env[ui.TARGET_SETTING]
        with self.assertRaises(ValueError):ui.configuration(env)

    def test_legacy_default_stays_legacy(self):
        env=self.env('legacy-test-v1');del env[ui.TARGET_SETTING]
        self.assertIn('/nexus_whatsapp_test_inbox?',ui.configuration(env)[0])

    def test_provider_secret_constructs_only_current_dedicated_dsn(self):
        env=self.env();del env[ui.DSN_SETTING]
        password=base64.b64encode(bytes(range(224,256))).decode()
        env[ui.PASSWORD_SETTING]=password
        dsn=ui.configuration(env)[0];parsed=urlsplit(dsn)
        self.assertEqual(parsed.username,ui.ROLE)
        self.assertEqual(unquote(parsed.password),password)
        self.assertEqual(parsed.hostname,ui.TARGETS['current-test-v1'][0])
        self.assertEqual(parsed.path,'/nexus_whatsapp_inbox_teste')
        env[ui.DSN_SETTING]=dsn
        with self.assertRaises(ValueError):ui.configuration(env)
        del env[ui.DSN_SETTING];env[ui.TARGET_SETTING]='legacy-test-v1'
        with self.assertRaises(ValueError):ui.configuration(env)

    def test_malformed_or_missing_provider_secret_never_falls_back(self):
        for value in ('',None,'fixture',base64.b64encode(b'x'*31).decode(),'x'*44):
            env=self.env();del env[ui.DSN_SETTING];env[ui.PASSWORD_SETTING]=value
            with self.subTest(value=value),self.assertRaises((ValueError,TypeError)):ui.configuration(env)

    def test_foreign_host_database_owner_or_runtime_dsn_refused(self):
        for old,new in ((ui.TARGETS['current-test-v1'][0],'foreign.example'),('nexus_whatsapp_inbox_teste','production'),
            (ui.ROLE,'nexus_inbox_teste'),(ui.ROLE,'nexus_pilot_runtime_v1')):
            with self.subTest(new=new):
                env=self.env();env[ui.DSN_SETTING]=env[ui.DSN_SETTING].replace(old,new)
                with self.assertRaises(ValueError):ui.configuration(env)

    def test_unknown_target_or_extra_dsn_parameters_refused(self):
        env=self.env();env[ui.TARGET_SETTING]='arbitrary'
        with self.assertRaises(ValueError):ui.configuration(env)
        env=self.env();env[ui.DSN_SETTING]+='&options=-crole=owner'
        with self.assertRaises(ValueError):ui.configuration(env)

    def test_no_slots_outside_explicit_coverage(self):
        env=self.env();data=json.loads(env[ui.PROPOSAL_SETTING]);data['slot_starts'][3]=data['valid_until'];env[ui.PROPOSAL_SETTING]=json.dumps(data)
        with self.assertRaises(ValueError):ui.configuration(env)

    def test_mobile_approver_factory_off_by_default_and_no_credential_substitution(self):
        with patch.dict(os.environ,{},clear=True),patch('logging.Logger.warning'):
            from nexus_adaptacao import mobile_calendar_auth_wsgi as mobile
        self.assertIsNone(mobile.runtime._config_approval_factory)
        with patch.dict(os.environ,{},clear=True):
            response=mobile.build_mobile_config_approval()
            statuses=[]
            body=response({},lambda status,headers:statuses.append(status))
        self.assertEqual(statuses,['503 Service Unavailable'])
        self.assertIn(b'configuration_approval_disabled',b''.join(body))


if __name__=='__main__':unittest.main()
