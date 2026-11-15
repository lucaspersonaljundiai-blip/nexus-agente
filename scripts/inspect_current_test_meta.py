"""Read-only credential/phone check on the existing Agenda TEST backend.

No message, OAuth exchange, callback mutation or response/token output.
"""
import json,os,re,sys,urllib.request,urllib.error

SERVICE='srv-dbqgsqgn74is73c5hn40'
PHONE='1368227223044885'
FLAG='--inspect-current-test-meta-only'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def inspect(env,*,opener=None):
    if env.get('RENDER_SERVICE_ID')!=SERVICE or env.get('NEXUS_CURRENT_TEST_SUPERVISOR_ENABLED')!='0':
        raise PermissionError('Inert exact TEST service required')
    if env.get('NEXUS_META_TEST_PHONE_NUMBER_ID')!=PHONE:raise PermissionError('Exact TEST phone required')
    token=env.get('NEXUS_META_ACCESS_TOKEN','');version=env.get('NEXUS_META_GRAPH_VERSION','')
    if not isinstance(token,str) or not 32<=len(token)<=8192 or any(not 33<=ord(c)<=126 for c in token):raise ValueError('Invalid credential shape')
    if not isinstance(version,str) or not re.fullmatch(r'v[0-9]{1,2}\.[0-9]{1,2}',version):raise ValueError('Invalid Graph version')
    request=urllib.request.Request('https://graph.facebook.com/'+version+'/'+PHONE+'?fields=id',
        headers={'Authorization':'Bearer '+token,'Accept':'application/json'},method='GET')
    opener=opener or urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(request,timeout=10) as response:
            raw=response.read(4097)
            if response.status!=200 or len(raw)>4096:return 'UNCONFIRMED'
            data=json.loads(raw)
            return 'EXISTING_TEST_META_PHONE_VERIFIED' if type(data) is dict and data.get('id')==PHONE else 'UNCONFIRMED'
    except urllib.error.HTTPError as error:
        try:
            raw=error.read(4097)
            if len(raw)>4096:return 'UNCONFIRMED'
            data=json.loads(raw);detail=data.get('error') if type(data) is dict else None
            if type(detail) is dict and detail.get('code')==190:
                return 'EXISTING_META_TOKEN_EXPIRED' if detail.get('error_subcode')==463 else 'EXISTING_META_TOKEN_INVALID'
        except Exception:pass
        return 'META_READ_REFUSED'
    except Exception:return 'UNCONFIRMED'


def main():
    result=dict(status='INPUTS_REFUSED',read_only=True,message_sent=False,pilot_started=False)
    try:
        if sys.argv[1:]!=[FLAG]:raise PermissionError()
        env={key:os.environ.get(key) for key in ('RENDER_SERVICE_ID','NEXUS_CURRENT_TEST_SUPERVISOR_ENABLED','NEXUS_META_TEST_PHONE_NUMBER_ID','NEXUS_META_ACCESS_TOKEN','NEXUS_META_GRAPH_VERSION')}
        for key in list(os.environ):
            if key.startswith(('PILOT_','NEXUS_')):os.environ.pop(key,None)
        result['status']=inspect(env)
    except Exception:pass
    print('CURRENT_TEST_META_READ '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='EXISTING_TEST_META_PHONE_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())
