"""Internal, default-off native menu for the already authorized owner/operator.

No endpoint, enrollment, migration, credential discovery or family-role change.
The private caller must hold its real finite owner-test authority through I/O;
the supplied check is a revalidation hook, not an authority or approval issuer.
"""
import hmac
import json

from . import nia_audio as audio
from . import nia_home_menu as home
from . import operator_whatsapp_send as operator

FLAG = 'NEXUS_OPERATOR_HOME_MENU_ENABLED'


def _authorized(check):
    try:
        return check() is True
    except Exception:
        return False


def send_home_menu_once(env, *, request_id, current_authority,
                        private_receipt_sink=None, transport_factory=None):
    """Existing operator ledger: claim/commit -> one approved list -> result.

    Only the fixed #236 menu can be sent. No destination, copy, media URL,
    transcript or flag from HTTP request data is accepted. The authenticated
    private host supplies protected configuration and current_authority.
    """
    audio.require(env.get(FLAG) == '1' and callable(current_authority))
    audio.require(private_receipt_sink is None or callable(private_receipt_sink))
    audio.require(transport_factory is None or callable(transport_factory))
    config = operator._config(env)
    owner = env.get('NEXUS_META_ALLOWED_TEST_SENDER')
    audio.require(type(owner) is str and operator._PHONE.fullmatch(owner) is not None
        and hmac.compare_digest(owner,config['recipient']))
    audio.require(type(request_id) is str and operator._ID.fullmatch(request_id) is not None)
    payload = home.build_home_menu()
    home.validate_home_menu(payload)
    outbound = dict(messaging_product='whatsapp',recipient_type='individual',
        to=config['recipient'],**payload)
    body = json.dumps(outbound,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
    recipient = operator._digest(config,'operator-recipient',config['clinic'],config['recipient'])
    digest = operator._digest(config,'operator-home-menu-v1',config['clinic'],config['phone'],
        config['recipient'],body.decode('ascii'))
    audio.require(_authorized(current_authority))
    if not operator._claim(config,request_id,recipient,digest):
        result = operator.status(config,request_id)
        result['external_attempts_this_call'] = 0
        return result
    # The durable claim remains consumed if authority is lost here.
    if not _authorized(current_authority):
        return dict(request_id=request_id,state='authority_lost',provider_accepted=False,
            external_attempts_this_call=0,retry_allowed=False)
    wire = (audio.MetaAudioTransport(config,enabled=True) if transport_factory is None
        else transport_factory(config))
    audio.require(isinstance(wire,audio.MetaAudioTransport))
    if not _authorized(current_authority):
        return dict(request_id=request_id,state='authority_lost',provider_accepted=False,
            external_attempts_this_call=0,retry_allowed=False)
    try:
        result = wire._post('messages',body,'application/json',upload=False)
        audio.require(type(result) is audio.GraphResult
            and result.state in ('accepted','rejected','unknown'))
    except Exception:
        result = audio.GraphResult('unknown')
    if result.state == 'accepted':
        audio.require(type(result.reference) is str
            and operator._PROVIDER.fullmatch(result.reference) is not None)
        if private_receipt_sink is not None:
            try:
                private_receipt_sink(request_id,result.reference)
            except Exception:
                # Provider may already have sent it. Retain the consumed claim.
                return dict(request_id=request_id,state='reconciliation_required',
                    provider_accepted=True,result_persisted=False,
                    external_attempts_this_call=1,retry_allowed=False)
    return operator._complete_attempt(config,request_id,recipient,result.state,
        result.reference,result.error_code)
