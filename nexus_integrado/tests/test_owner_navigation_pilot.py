"""One-owner ingress/state contract tests. No real provider or application DB."""
import hashlib
import hmac
import io
import json
import time
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,patch

from nexus_adaptacao import owner_navigation_pilot as pilot
from nexus_adaptacao import owner_navigation_public_wsgi as web
from nexus_adaptacao import nia_home_menu as home
from nexus_adaptacao.operator_whatsapp_send import TEST_PHONE_ID

OWNER='5511900000001'
SECRET='synthetic-app-secret-'+'x'*32


def environment():
    return {web.FLAG:'1','NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_SANDBOX_ACK':'1',
        'NEXUS_META_VERIFY_TOKEN':'synthetic-verify-'+'x'*32,'NEXUS_META_APP_SECRET':SECRET,
        'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':TEST_PHONE_ID}),
        'NEXUS_META_TEST_PHONE_NUMBER_ID':TEST_PHONE_ID,'NEXUS_META_ALLOWED_TEST_SENDER':OWNER,
        'NEXUS_META_EVENT_DIGEST_KEY':'k'*40,'NEXUS_META_POSTGRES_DSN':'postgresql://offline.invalid/fixture'}


def raw_event(body='MENU',kind='text',owner=OWNER,identity='wamid.owner.synthetic1',timestamp=None):
    msg={'from':owner,'id':identity,'timestamp':str(int(time.time()) if timestamp is None else timestamp),'type':kind}
    if kind=='text':msg['text']={'body':body}
    elif kind=='audio':msg['audio']={'id':'never-downloaded','mime_type':'audio/ogg'}
    else:msg.update(type='interactive',interactive={'type':kind,kind:{'id':body,'title':'Untrusted title'}})
    return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages',
        'value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':TEST_PHONE_ID},'messages':[msg]}}]}]},separators=(',',':')).encode()


def event(body,kind='text'):
    return pilot.parse(raw_event(body,kind),owner=OWNER,phone=TEST_PHONE_ID)


class TransitionTests(unittest.TestCase):
    def test_all_four_home_options_and_fixed_fictional_intake(self):
        state=['home',None,None,None,True]
        for action,body in (('informacoes',home.INFORMATION),('remarcar',home.BOOKING_REQUIRED),('cancelar',home.BOOKING_REQUIRED)):
            next_state,kind,reply,clip=pilot.transition(state,event(home.PREFIX+action,'list_reply'))
            self.assertEqual(next_state,state);self.assertEqual((kind,reply,clip),('home',body,None))
        state,_,reply,clip=pilot.transition(state,event('NXH1.agendar','list_reply'))
        self.assertEqual((state[0],reply,clip),('reason',pilot.REASON,None))
        state,_,_,clip=pilot.transition(state,event('2'));self.assertEqual((state[0],clip),('visit',3))
        state,_,_,clip=pilot.transition(state,event('1'));self.assertEqual((state[0],clip),('exams',4))
        state,_,reply,clip=pilot.transition(state,event('2'))
        self.assertEqual(state,['collected',2,1,2,True]);self.assertIn('Nenhuma consulta foi confirmada',reply)
        self.assertIsNone(clip)

    def test_menu_and_other_info_preserve_pending_answers(self):
        state=['exams',2,1,None,True]
        for body,kind in (('MENU','text'),('NEXUS PILOTO','text'),('NXH1.informacoes','list_reply')):
            after,reply_kind,reply,_=pilot.transition(state,event(body,kind))
            self.assertEqual(after,state);self.assertEqual(reply_kind,'home')
        self.assertEqual(pilot.transition(state,event('MENU'))[2],home.PENDING)

    def test_opt_out_opt_in_and_unsupported_audio_are_truthful(self):
        state=['visit',1,None,None,True]
        state,_,_,clip=pilot.transition(state,event('SO TEXTO'));self.assertFalse(state[4]);self.assertIsNone(clip)
        state,_,_,clip=pilot.transition(state,event('AUDIO E TEXTO'));self.assertTrue(state[4]);self.assertEqual(clip,28)
        after,_,reply,clip=pilot.transition(state,event('ignored','audio'))
        self.assertEqual(after,state);self.assertEqual(reply,pilot.UNSUPPORTED_AUDIO);self.assertIsNone(clip)

    def test_wrong_step_or_copied_id_never_advances(self):
        state=['visit',1,None,None,True]
        for body,kind in (('3','text'),('NXH1.agendar','list_reply'),('NXH1.agendar','text'),('radiografia real','text')):
            after,_,_,_=pilot.transition(state,event(body,kind));self.assertEqual(after,state)

    def test_parser_excludes_other_sender_and_requires_real_source_timestamp(self):
        with self.assertRaises(pilot.Unavailable):pilot.parse(raw_event(owner='5511900000002'),owner=OWNER,phone=TEST_PHONE_ID)
        data=json.loads(raw_event());data['entry'][0]['changes'][0]['value']['messages'][0].pop('timestamp')
        with self.assertRaises(pilot.Unavailable):pilot.parse(json.dumps(data).encode(),owner=OWNER,phone=TEST_PHONE_ID)

    def test_finite_scope_rejects_expired_disabled_or_wrong_owner_grant(self):
        now=datetime.now(timezone.utc);key=b'k'*40
        good=[pilot.APPROVAL,'nexus-piloto',pilot.digest(key,'owner-recipient','nexus-piloto',OWNER),'d'*64,
            now-timedelta(minutes=1),now+timedelta(minutes=19),True,'home',0,None,None,None,True,now]
        store=pilot.OwnerNavigationStore(lambda:None,clinic='nexus-piloto',owner=OWNER,key=key)
        for index,value in ((6,False),(2,'other-owner'),(0,'unapproved'),(13,now+timedelta(minutes=20))):
            cur=Mock();bad=list(good);bad[index]=value;cur.fetchone.side_effect=[(True,True,True),tuple(bad)]
            with self.assertRaises(pilot.Unavailable):store.scope(cur)
        cur=Mock();cur.fetchone.side_effect=[(True,True,True),tuple(good)]
        self.assertEqual(store.scope(cur),tuple(good))


class IngressTests(unittest.TestCase):
    def call(self,raw=None,*,signature=None,env=None,store=None,path='/webhooks/whatsapp'):
        raw=raw or raw_event();headers=[]
        factory=Mock(return_value=store or Mock())
        app=web.build_application(environment=lambda:env or environment(),store_factory=factory)
        request={'PATH_INFO':path,'REQUEST_METHOD':'POST','QUERY_STRING':'','CONTENT_TYPE':'application/json',
            'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
            'HTTP_X_HUB_SIGNATURE_256':signature or 'sha256='+hmac.new(SECRET.encode(),raw,hashlib.sha256).hexdigest()}
        response=b''.join(app(request,lambda status,h:headers.append(status)))
        return headers[0],response,factory

    def test_signed_exact_owner_event_commits_before_ack(self):
        store=Mock();result=self.call(raw_event('NXH1.agendar','list_reply'),store=store)
        self.assertEqual(result[:2],('200 OK',b'ok'));store.ingest.assert_called_once()

    def test_forged_signature_and_other_sender_never_touch_store(self):
        for kwargs in ({'signature':'sha256='+'0'*64},{'raw':raw_event(owner='5511900000002')}):
            status,body,factory=self.call(**kwargs)
            self.assertEqual(status,'403 Forbidden');factory.assert_not_called();self.assertNotIn(OWNER.encode(),body)

    def test_config_rejects_sending_google_and_private_credentials(self):
        for secret in ('NEXUS_META_ACCESS_TOKEN','NEXUS_GOOGLE_CLIENT_SECRET','PILOT_DATABASE_ADMIN_DSN','OPENAI_API_KEY'):
            env=environment();env[secret]='PRIVATE'
            status,_,factory=self.call(env=env);self.assertEqual(status,'503 Service Unavailable');factory.assert_not_called()
        env=environment();env[web.FLAG]='0'
        self.assertEqual(self.call(env=env)[0],'503 Service Unavailable')

    def test_no_ack_on_unknown_commit_and_no_sensitive_error_echo(self):
        store=Mock();store.ingest.side_effect=RuntimeError('PRIVATE')
        status,body,_=self.call(store=store)
        self.assertEqual(status,'503 Service Unavailable');self.assertNotIn(b'PRIVATE',body)

    def test_backpressure_does_not_ack_or_send_in_request(self):
        store=Mock();store.ingest.side_effect=pilot.Busy()
        self.assertEqual(self.call(store=store)[:2],('503 Service Unavailable',b'reply_pending'))

    def test_technical_test_message_preserves_original_receiver(self):
        def receive(environ,start):
            self.assertEqual(environ['wsgi.input'].read(),raw)
            start('200 OK',[]);return [b'legacy']
        raw=raw_event('NEXUS TESTE')
        with patch.object(web,'technical_receive',side_effect=receive):
            status,body,factory=self.call(raw)
        self.assertEqual((status,body),('200 OK',b'legacy'));factory.assert_not_called()

    def test_other_public_routes_remain_absent(self):
        for path in ('/operator/whatsapp/send','/operator/google/read','/oauth/google/callback'):
            self.assertEqual(self.call(path=path)[0],'404 Not Found')


if __name__=='__main__':unittest.main()
