"""One connected browser ceremony; signed provider fixtures + explicit DBAPI fakes.
No live Google, SQL durability, administrative session or deployed browser proof.
"""
from dataclasses import asdict,replace
from datetime import timedelta
import json
import subprocess
import unittest
from unittest.mock import Mock,patch
from urllib.parse import urlsplit,parse_qs,urlencode
from nexus_adaptacao.google_operator_ceremony import CeremonyApplication,PAGE,pairing_context,load_runtime_bootstrap
from nexus_adaptacao.google_operator_login import _digest
from nexus_adaptacao.google_operator_login_http import GoogleOperatorLoginHTTP
from nexus_adaptacao.google_operator_identification_http import BROWSER_COOKIE
from nexus_adaptacao.google_operator_ceremony_admin import AUTHORIZE,APPROVE,REVIEW
from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime,CEREMONY_ROUTES
from nexus_adaptacao.google_operator_login_pg import OperatorStorageRejected
import test_google_operator_identification_http as identity
import test_google_operator_login as login
import test_google_operator_ceremony_admin as admin
from test_google_operator_login_http import FakeBrowserStore

class ConnectedCeremonyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):identity.IdentificationHTTPTests.setUpClass()
    def setUp(self):
        self.h=identity.IdentificationHTTPTests();self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.a=admin.CeremonyAdminTests();self.a.setUp()
        self.l=login.GoogleLoginTests();self.l.setUp();self.addCleanup(self.l.doCleanups)
        now=self.h.f.f.now;self.a.now=now;self.l.now=now
        self.a.f.clock=lambda when=admin.NOW:('SELECT clock_timestamp()',(now if when==admin.NOW else when,))
        self.raw='b'*43;self.pair=_digest(b'identification-browser',self.raw).hex()
        self.context=pairing_context(b'h'*32,self.pair)
        self.a.pair=self.pair;_,self.a.challenge,self.a.browser,self.a.reference,self.a.approval_id=self.context
        self.a.f.a=replace(self.a.f.a,created_at=now,expires_at=now+timedelta(minutes=5),reference=self.a.reference,challenge_digest=self.a.challenge,browser_digest=self.a.browser)
        self.a.candidate=replace(self.a.candidate,verified_at=now,expires_at=now+timedelta(minutes=5),supervision_reference=self.a.reference,challenge_digest=self.a.challenge,subject=login.SUBJECT)
        self.h.f.challenge=self.context[0];self.h.f.store.approval=self.a.f.a
        self.h.app=self.h.build();self.ident=self.h.app
        self.browser=FakeBrowserStore(lambda:self.l.now);self.components_calls=[]
        def components(context):
            self.components_calls.append(context);self.assertEqual(self.context,context)
            def app(approval):return GoogleOperatorLoginHTTP(core=self.l.app,browser_store=self.browser,
                bootstrap=approval,clock=lambda:self.l.now,enabled=True)
            return self.ident,app,self.a.f.crypto
        self.components=components
        self.app=CeremonyApplication(origin=self.h.origin,index_key=b'h'*32,components=components,
            clock=lambda:self.l.now,enabled=True)
        self.jar={}
    def request(self,path,method='GET',query='',**changes):
        env=self.h.environ(path,method,query,cookie='; '.join(k+'='+v for k,v in self.jar.items()))
        env.update(changes);result={}
        def output(status,headers):result.update(status=int(status[:3]),headers=headers)
        result['raw']=b''.join(self.app(env,output))
        for k,v in result['headers']:
            if k.lower()=='set-cookie':
                key,value=v.split(';')[0].split('=',1);self.jar[key]=value
        if dict(result['headers']).get('Content-Type','').startswith('application/json'):result['body']=json.loads(result['raw'])
        return result
    def start(self,kind):
        pre=self.request('/operator/'+kind);self.assertEqual(200,pre['status'])
        r=self.request(PAGE+'/'+kind+'-start','POST',HTTP_ORIGIN=self.h.origin,HTTP_X_CSRF_TOKEN=pre['body']['csrf_token'])
        self.assertEqual(200,r['status']);return parse_qs(urlsplit(r['body']['redirect']).query)['state'][0]
    def test_browser_private_identification_approval_then_first_login(self):
        with patch('nexus_adaptacao.google_operator_ceremony.secrets.token_urlsafe',return_value=self.raw):
            page=self.request(PAGE)
        self.assertEqual(200,page['status']);self.assertIn(self.pair.encode(),page['raw'])
        self.assertEqual([],self.components_calls);self.assertEqual(0,self.a.f.calls)
        self.assertEqual({},self.l.repo.sessions)
        # Explicit private terminal action; actual adapter SQL is scripted, not PG.
        db=self.a.use(self.a.authorize_steps());record=self.a.operator.authorize(self.pair,confirmation=AUTHORIZE)
        self.assertEqual(self.a.f.a,record);self.assertEqual(1,db.commits)
        state=self.start('identify')
        result=self.request('/operator/identify/callback',query=urlencode({'state':state,'code':'synthetic-code-long'}))
        self.assertEqual(200,result['status']);self.assertIn('Aguardando aprovação humana'.encode(),result['raw']);self.assertEqual(1,len(self.h.candidates))
        candidate=self.h.candidates[0];self.assertFalse(candidate.administrator_authorized)
        self.assertEqual({},self.l.repo.sessions);self.assertNotIn(login.SUBJECT.encode(),result['raw'])
        # The candidate is still live when the browser tries to log in before approval.
        self.assertGreater(candidate.expires_at,self.l.now)
        self.a.f.use([('FROM nexus_operator_v1.bootstrap',None)])
        self.assertEqual(503,self.request('/operator/login')['status'])
        self.assertEqual({},self.l.repo.sessions)
        # The private review consumes the very candidate produced above.
        self.a.candidate=candidate
        self.a.use(self.a.review_steps());self.assertEqual(candidate,self.a.operator.review(self.pair,confirmation=REVIEW))
        approval=replace(self.l.approval,approval_id=self.a.approval_id,expires_at=candidate.expires_at)
        steps=self.a.review_steps()+[('SHOW transaction_isolation',('read committed',)),self.a.f.select(),
            ('FROM nexus_identification_v1.candidates',self.a.candidate_row()),self.a.f.clock(),
            ('SELECT approval_hash FROM nexus_identification_v1.candidate_approvals',None),
            ('INSERT INTO nexus_operator_v1.bootstrap',None),('INSERT INTO nexus_identification_v1.candidate_approvals',None),self.a.f.clock()]
        from test_google_operator_login_pg import ScriptDB
        split=steps.index(('SHOW transaction_isolation',('read committed',)))
        review_db=ScriptDB([('SHOW transaction_isolation',('read committed',))]+steps[:split])
        db=ScriptDB(steps[split:]);queue=[review_db,db]
        self.a.f.crypto._connect=lambda:queue.pop(0)
        self.assertTrue(self.a.operator.approve(self.pair,expected_subject=candidate.subject,
            operator_id=approval.operator_id,clinic_id=approval.clinic_id,calendar_id=approval.calendar_id,confirmation=APPROVE))
        params=next(args for sql,args in db.queries if sql.startswith('INSERT INTO nexus_operator_v1.bootstrap'))
        persisted=self.a.f.crypto._open('operator-bootstrap',params[0],params[2:])
        self.assertEqual(approval.approval_id,persisted['approval_id']);self.assertEqual(1,db.commits);self.assertEqual(1,review_db.commits)
        # Browser uses restricted runtime reader, never administrative adapter.
        self.l.repo.approvals={approval.approval_id:approval}
        readsteps=[('FROM nexus_operator_v1.bootstrap',(params[1],None,*params[2:])),self.a.f.clock()]
        queue[:]=[ScriptDB(readsteps),ScriptDB(readsteps)]
        state=self.start('login')
        result=self.request('/operator/login/callback',query=urlencode({'state':state,'code':'synthetic-code-long'}))
        self.assertEqual(200,result['status']);self.assertIn('Login concluído'.encode(),result['raw']);self.assertEqual(1,len(self.l.repo.sessions))
        self.assertIn('__Host-nexus_operator_session',self.jar)
        self.assertEqual({approval.approval_id},self.l.repo.used)
        self.assertEqual(403,self.request('/operator/login/callback',query=urlencode({'state':state,'code':'synthetic-code-long'}))['status'])
    def test_disabled_pairing_and_bad_origin_have_zero_dependencies(self):
        self.app.enabled=False;self.assertEqual(503,self.request(PAGE)['status'])
        self.app.enabled=True
        for change in ({'wsgi.url_scheme':'http','HTTP_X_FORWARDED_PROTO':'https'}, {'HTTP_HOST':'evil.invalid'}):
            self.assertEqual(400,self.request(PAGE,**change)['status'])
        self.assertEqual(400,self.request(PAGE,query='subject=never-reflect')['status'])
        self.assertEqual(405,self.request(PAGE,'POST')['status'])
        self.assertEqual([],self.components_calls);self.assertEqual(0,self.a.f.calls)
    def test_pairing_is_labelled_selectable_and_contains_only_the_public_identifier(self):
        self.jar[BROWSER_COOKIE]=self.raw
        response=self.request(PAGE)
        self.assertEqual(response['status'],200)
        html=response['raw'].decode()
        self.assertIn('<label for="pairing-id">Identificador público de pareamento</label>',html)
        self.assertRegex(html,r'<textarea id="pairing-id" readonly [^>]*>'+self.pair+r'</textarea>')
        self.assertIn('<button type="button" id="copy-pairing">Copiar identificador</button>',html)
        self.assertIn('<p id="copy-status" role="status"></p>',html)
        self.assertNotIn(self.raw, html)
        self.assertNotIn(self.context[4], html)
        self.assertNotIn('unsafe-inline', dict(response['headers'])['Content-Security-Policy'])
        self.assertEqual([],self.components_calls)

    def test_copy_requires_click_and_selects_for_manual_copy_when_unavailable(self):
        from nexus_adaptacao.google_operator_ceremony import SCRIPT
        code = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
async function verify(mode){
  const id='d'.repeat(64),copied=[],nodes={};
  const field={value:id,focus(){this.focused=true;},select(){this.selected=true;}};
  nodes['pairing-id']=field;
  const navigator=mode==='missing'?{}:{clipboard:{async writeText(value){
    if(mode==='denied')throw Error();copied.push(value);
  }}};
  vm.runInNewContext(SCRIPT,{document:{getElementById(key){
    return key==='completed'?null:(nodes[key]??={});
  }},navigator,fetch(){throw Error('network forbidden');}});
  assert.deepEqual(copied,[]);
  assert.equal(field.selected,undefined);
  await nodes['copy-pairing'].onclick();
  if(mode==='success'){
    assert.deepEqual(copied,[id]);assert.match(nodes['copy-status'].textContent,/copiado/);
  }else{
    assert.deepEqual(copied,[]);assert.ok(field.focused&&field.selected);
    assert.match(nodes['copy-status'].textContent,/Ctrl\+C/);
  }
}
Promise.all(['success','denied','missing'].map(verify)).catch(e=>{console.error(e);process.exitCode=1;});
"""
        result=subprocess.run(['node','-e','const SCRIPT='+json.dumps(SCRIPT)+';'+code],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(0,result.returncode,result.stderr)

    def test_unavailable_login_guides_private_approval_without_claiming_expiry(self):
        from nexus_adaptacao.google_operator_ceremony import SCRIPT
        code = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
async function verify(kind,status,failAt){
  const nodes={},calls=[];
  vm.runInNewContext(SCRIPT,{
    document:{getElementById(id){return id==='completed'?null:(nodes[id]??={});}},
    fetch:async(path)=>{
      calls.push(path);
      if(calls.length===failAt)return {ok:false,status};
      return {ok:true,json:async()=>({csrf_token:'fixture'})};
    }
  });
  await nodes[kind].onclick();
  assert.equal(calls.length,failAt);
  const message=nodes.status.textContent;
  if(kind==='login' && status===503){
    assert.match(message,/terminal privado/);
    assert.match(message,/Aprovação registrada/);
    assert.doesNotMatch(message,/etapa indisponível ou expirada/i);
  }else{
    assert.match(message,/Etapa indisponível ou expirada/);
  }
}
Promise.all([verify('login',503,1),verify('login',503,2),verify('identify',503,1),
             verify('login',403,2)]).catch(e=>{console.error(e);process.exitCode=1;});
"""
        result=subprocess.run(['node','-e','const SCRIPT='+json.dumps(SCRIPT)+';'+code],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(0,result.returncode,result.stderr)

    def test_public_pairing_never_approves_or_loads_admin_store(self):
        self.request(PAGE);self.assertEqual(0,self.a.f.calls);self.assertEqual([],self.components_calls)
        self.assertEqual(403,self.request(PAGE+'/login-start','POST')['status'])
        self.assertEqual(0,self.a.f.calls)
    def test_runtime_disabled_routes_and_transport_failure_once(self):
        runtime=GoogleIntegrationRuntime({},cert_fetch=Mock(side_effect=AssertionError()))
        for path in CEREMONY_ROUTES:
            statuses=[];runtime(self.h.environ(path),lambda status,headers:statuses.append(status))
            self.assertEqual(['503 Service Unavailable'],statuses)
        calls=[];error=BrokenPipeError()
        def broken(status,headers):calls.append(status);raise error
        with self.assertRaises(BrokenPipeError):self.app(self.h.environ(PAGE),broken)
        self.assertEqual(['200 OK'],calls)
    def test_reset_rotates_only_inert_pairing_and_requires_new_authorization(self):
        from nexus_adaptacao.google_operator_ceremony import RESET
        with patch('nexus_adaptacao.google_operator_ceremony.secrets.token_urlsafe',return_value=self.raw):self.request(PAGE)
        self.jar['__Host-nexus_operator_session']='existing-session-fixture'
        old=dict(self.jar)
        for changes in ({},{'HTTP_ORIGIN':self.h.origin},
                        {'HTTP_ORIGIN':'https://foreign.invalid','HTTP_X_NEXUS_PAIRING_RESET':'1'}):
            self.assertIn(self.request(RESET,'POST',**changes)['status'],(400,403));self.assertEqual(old,self.jar)
        self.assertEqual(405,self.request(RESET)['status'])
        with patch('nexus_adaptacao.google_operator_ceremony.secrets.token_urlsafe',return_value='z'*43):
            result=self.request(RESET,'POST',HTTP_ORIGIN=self.h.origin,HTTP_X_NEXUS_PAIRING_RESET='1')
        self.assertEqual(200,result['status']);self.assertEqual('z'*43,self.jar[BROWSER_COOKIE])
        self.assertEqual('existing-session-fixture',self.jar['__Host-nexus_operator_session'])
        self.assertEqual([],self.components_calls);self.assertEqual(0,self.a.f.calls)
        new=pairing_context(b'h'*32,_digest(b'identification-browser',self.jar[BROWSER_COOKIE]).hex())
        self.assertNotEqual(self.context[1],new[1]);self.assertNotEqual(self.context[4],new[4])
        self.assertFalse(any(v.startswith('__Host-nexus_operator_session=') for k,v in result['headers'] if k=='Set-Cookie'))
    def test_outcome_cannot_be_claimed_by_public_query(self):
        result=self.request(PAGE,query='success=1&operator_authenticated=true')
        self.assertEqual(400,result['status']);self.assertNotIn('Login concluído'.encode(),result['raw'])
        self.jar[BROWSER_COOKIE]=self.raw
        result=self.request('/operator/login/callback',query='success=1')
        self.assertNotEqual(200,result['status']);self.assertNotIn('Login concluído'.encode(),result['raw'])

    def test_runtime_snapshot_rejects_consumed_expired_or_bad_cipher(self):
        a=self.l.approval;locator=self.a.f.crypto._index('approval',[a.approval_id])
        envelope=self.a.f.crypto._seal('operator-bootstrap',locator,asdict(a))
        for row in (None,(a.expires_at,self.l.now,*envelope),(self.l.now,None,*envelope)):
            self.a.f.use([('FROM nexus_operator_v1.bootstrap',row)])
            with self.assertRaises(OperatorStorageRejected):load_runtime_bootstrap(self.a.f.crypto,a.approval_id,lambda:self.l.now)

if __name__=='__main__':unittest.main()
