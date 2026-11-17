import io
import json
import unittest
from datetime import datetime, timezone, timedelta
from scripts.v6_exclusive_meta_line import V6ExclusiveMetaLine, APP, DEVX, PHONE, CALLBACK
from scripts.v6_meta_test_transport import V6MetaTestTransport


class LineTests(unittest.TestCase):
    def setUp(self):
        self.token='x'*48
        self.now=datetime.now(timezone.utc)
        self.apps={'data':[
            {'whatsapp_business_api_data':{'id':APP},'override_callback_uri':CALLBACK},
            {'whatsapp_business_api_data':{'id':DEVX}}]}
        self.phones={'data':[{'id':PHONE}], 'paging':{'cursors':{'after':'opaque'}}}
        self.reads=[]
        self.posts=[]
    def open(self,request,timeout):
        self.reads.append(request)
        self.assertEqual(request.method,'GET')
        self.assertEqual(timeout,5)
        self.assertEqual(request.get_header('Authorization'),'Bearer '+self.token)
        data=self.apps if request.full_url.endswith('subscribed_apps') else self.phones
        class Response(io.BytesIO):status=200
        return Response(json.dumps(data).encode())
    def authority(self):
        return V6ExclusiveMetaLine(access_token=self.token,graph_version='v27.0',
            clock=lambda:self.now,opener=self.open,enabled=True)
    def verify(self):
        return self.authority().verify(access_token=self.token,graph_version='v27.0',phone_number_id=PHONE)
    def test_current_exclusive_line_reads_both_edges_every_time(self):
        a=self.authority()
        for _ in range(2):
            self.assertTrue(a.verify(access_token=self.token,graph_version='v27.0',phone_number_id=PHONE))
        self.assertEqual(len(self.reads),4)
    def test_legacy_or_unknown_app_reappearance_denies(self):
        self.apps['data'].append({'whatsapp_business_api_data':{'id':'1762959595004254'}})
        self.assertFalse(self.verify())
        self.apps['data'][-1]['whatsapp_business_api_data']['id']='unknown'
        self.assertFalse(self.verify())
    def test_changed_callback_phone_pagination_duplicate_denies(self):
        self.apps['data'][0]['override_callback_uri']='https://example.com'
        self.assertFalse(self.verify())
        self.apps['data'][0]['override_callback_uri']=CALLBACK
        self.phones['data'][0]['id']='other'
        self.assertFalse(self.verify())
        self.phones['data'][0]['id']=PHONE
        self.phones['paging']['next']='https://graph.facebook.com/hidden'
        self.assertFalse(self.verify())
        del self.phones['paging']['next']
        self.apps['data'][1]['whatsapp_business_api_data']['id']=APP
        self.assertFalse(self.verify())
    def test_disabled_foreign_token_version_phone_never_read(self):
        a=self.authority()
        for token,version,phone in [('other'*10,'v27.0',PHONE),(self.token,'v26.0',PHONE),(self.token,'v27.0','other')]:
            self.assertFalse(a.verify(access_token=token,graph_version=version,phone_number_id=phone))
        a._enabled=False
        self.assertFalse(a.verify(access_token=self.token,graph_version='v27.0',phone_number_id=PHONE))
        self.assertEqual(self.reads,[])
    def test_network_unknown_never_authorizes(self):
        def broken(*a,**kw):raise TimeoutError()
        a=self.authority();a._opener=broken
        self.assertFalse(a.verify(access_token=self.token,graph_version='v27.0',phone_number_id=PHONE))
    def test_no_boolean_or_missing_authority_can_remove_legacy_stop(self):
        for authority in (None,True,lambda:True):
            with self.assertRaises(PermissionError):
                V6MetaTestTransport(access_token=self.token,graph_version='v27.0',test_phone_number_id=PHONE,
                    allowed_recipient='5511999999999',enabled=True,exclusive_line_authority=authority)
    def test_transport_rechecks_before_every_post_and_never_sends_after_revoke(self):
        a=self.authority()
        def send(request,timeout):
            self.posts.append(request)
            class Response(io.BytesIO):status=200
            return Response(b'{"messages":[{"id":"wamid.test"}]}')
        t=V6MetaTestTransport(access_token=self.token,graph_version='v27.0',test_phone_number_id=PHONE,
            allowed_recipient='5511999999999',opener=send,enabled=True,exclusive_line_authority=a)
        t._post_once({'test':'first'})
        self.assertEqual(len(self.posts),1)
        self.apps['data'].append({'whatsapp_business_api_data':{'id':'legacy'}})
        self.assertEqual(t._post_once({'test':'second'}).state,'REJECTED')
        self.assertEqual(len(self.posts),1)
        self.assertEqual(len(self.reads),3)


if __name__=='__main__':unittest.main()
