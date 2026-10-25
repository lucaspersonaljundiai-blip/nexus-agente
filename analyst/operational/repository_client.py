"""External one-shot issuer/caller for the fixed repository read. Default off."""
import json
import re
import ssl
import sys
import urllib.error
import urllib.request

from analyst.operational.identity_issuer import IdentityReadIssuer, IssuerError
from analyst.operational import identity_transport as transport
from analyst.operational import repository_read as read


class RepositoryReadIssuer(IdentityReadIssuer):
    domain, operation = read.DOMAIN, read.OPERATION

    def authorization_binding(self):
        return dict(read.BINDING)

    def validate_audience(self, audience):
        if audience != read.AUDIENCE:
            raise IssuerError('invalid_repository_audience')


def valid_envelope(payload):
    try:
        if type(payload) is not bytes or not 0 < len(payload) <= transport.LIMIT:
            return False
        obj = transport._json(payload)
        if type(obj) is not dict or set(obj) != {'authorization','signature_hex'}:
            return False
        auth, sig = obj['authorization'], obj['signature_hex']
        return (type(auth) is dict and set(auth) == transport.AUTH_FIELDS | read.BINDING.keys()
            and type(sig) is str and bool(re.fullmatch('[0-9a-f]{128}',sig))
            and auth['operation'] == read.OPERATION and auth['audience'] == read.AUDIENCE
            and all(type(auth[k]) is type(v) and auth[k] == v for k,v in read.BINDING.items())
            and type(auth['account_login']) is str
            and bool(re.fullmatch('[A-Za-z0-9][A-Za-z0-9-]{0,38}',auth['account_login']))
            and type(auth['account_id']) is int and auth['account_id'] > 0
            and type(auth['authorization_id']) is str
            and bool(re.fullmatch('[A-Za-z0-9_.:-]{1,100}',auth['authorization_id']))
            and type(auth['issued_at']) is int and type(auth['expires_at']) is int
            and 0 < auth['issued_at'] < auth['expires_at'] <= auth['issued_at']+60)
    except Exception:
        return False


def clean_result(data):
    if (type(data) is not dict or set(data) != set(read.VERIFIED)
            or data['status'] not in ('verified','unverified')
            or any(type(data[k]) is not bool for k in read.FLAGS)
            or not (data['http_status'] is None or type(data['http_status']) is int
                    and 100 <= data['http_status'] <= 599)):
        return None
    if data['status'] == 'verified' and data != read.VERIFIED:
        return None
    return dict(data)


class RepositoryHTTPS(transport.IdentityHTTPS):
    child_module = 'analyst.operational.repository_client'
    deadline = 30
    valid_envelope = staticmethod(valid_envelope)
    clean_result = staticmethod(clean_result)


def _request(action, payload):
    if action == 'health':
        return transport._request(action,payload)
    if action != 'submit' or not valid_envelope(payload):
        return {'status':'request_rejected'}
    try:
        opener = urllib.request.build_opener(transport.NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        request = urllib.request.Request(transport.BASE+read.PATH,data=payload,method='POST',
            headers={'Content-Type':'application/json','Accept':'application/json',
                     'User-Agent':'nexus-morpheus-repository-client'})
        with opener.open(request,timeout=20) as response:
            code, raw = response.status, response.read(transport.LIMIT+1)
        if code != 200 or len(raw) > transport.LIMIT:
            return {'status':'invalid_response'}
        return clean_result(transport._json(raw)) or {'status':'invalid_response'}
    except urllib.error.HTTPError as error:
        return {'status':'http_rejected','http_status':error.code}
    except Exception:
        return {'status':'outcome_unknown'}


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--child' and sys.argv[2] in ('health','submit'):
        try:
            result = _request(sys.argv[2],sys.stdin.buffer.read(transport.LIMIT+1))
        except Exception:
            result = {'status':'outcome_unknown'}
        print(json.dumps(result,separators=(',',':')))
    else:
        print('{"status":"transport_disabled"}')
