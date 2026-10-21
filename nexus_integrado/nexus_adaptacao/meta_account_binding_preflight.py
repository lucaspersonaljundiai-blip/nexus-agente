"""Pure WhatsApp Cloud API account binding plan — NO NETWORK OR SECRETS.

This model prevents a provider phone-number ID from being assigned to multiple
clinics and creates the official read/subscription/send endpoint *references*
for operator review. It does not call those URLs, register a phone, verify
ownership/permissions, install a webhook or claim the WABA is connected.

Existing Meta accounts can be used. Keep App Secret, verification token and
Bearer token in an external secret manager, NEVER in this object or GitHub.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from urllib.parse import urlsplit

_ID = re.compile(r'[0-9]{5,40}\Z')
_CLINIC = re.compile(r'[a-z0-9][a-z0-9_-]{1,63}\Z')
_VERSION = re.compile(r'v[1-9][0-9]?\.0\Z')
_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')
_WEBHOOK_PATH='/integrations/meta/webhook'


def _public_https_webhook(value: str) -> str:
    """Structural HTTPS check, NOT a network/TLS certificate attestation."""
    if type(value) is not str or not 1<len(value)<=2048 or not value.isascii():
        raise ValueError('Public HTTPS callback URL required')
    try:
        parsed=urlsplit(value)
        port=parsed.port
    except ValueError:
        raise ValueError('Invalid HTTPS callback URL') from None
    host=parsed.hostname
    if (parsed.scheme!='https' or
        parsed.username is not None or parsed.password is not None or
        parsed.query or parsed.fragment or
        parsed.path!=_WEBHOOK_PATH or
        port not in (None,443) or
        type(host) is not str):
        raise ValueError('Invalid HTTPS webhook callback')
    # Strict DNS-shaped name; rejects local/loopback/IPv4/IPv6, weird escaping,
    # unicode homoglyphs and credentials in URL. Actual public DNS, TLS and
    # reverse-proxy configuration must still be verified independently.
    labels=host.split('.')
    if (len(labels)<2 or
        any(not _LABEL.fullmatch(label) for label in labels) or
        host.startswith('localhost') or
        labels[-1] in {'local','localhost','internal','invalid','test'} or
        (len(labels[-1])<2 or labels[-1].isdigit()) or
        parsed.netloc.lower() not in {host,host+':443'}):
        raise ValueError('Public DNS hostname required')
    return value


@dataclass(frozen=True)
class MetaPhoneBinding:
    clinic_id: str
    app_id: str
    waba_id: str
    phone_number_id: str
    graph_version: str
    https_callback_url: str = field(repr=False)

    def __post_init__(self):
        if type(self.clinic_id) is not str or not _CLINIC.fullmatch(self.clinic_id):
            raise ValueError('Invalid clinic identity')
        for attribute in ('app_id','waba_id','phone_number_id'):
            value=getattr(self,attribute)
            if type(value) is not str or not _ID.fullmatch(value):
                raise ValueError('Invalid numeric Meta ID')
        if type(self.graph_version) is not str or not _VERSION.fullmatch(self.graph_version):
            raise ValueError('Graph API version not accepted')
        _public_https_webhook(self.https_callback_url)

    def endpoints(self) -> dict:
        """References only: no access token, request, signature or sending."""
        base='https://graph.facebook.com/'+self.graph_version+'/'
        return {
            'list_waba_phones':'GET '+base+self.waba_id+'/phone_numbers',
            'subscribe_waba':'POST '+base+self.waba_id+'/subscribed_apps',
            'send_message':'POST '+base+self.phone_number_id+'/messages',
            'callback_path':_WEBHOOK_PATH,
            'call_performed':False,
            'subscription_verified':False,
            'registered_phone_verified':False,
            'authorization_verified':False,
            'automatic_send_allowed':False,
            'preproduction_only':True,
        }


def prepare_clinic_bindings(bindings: tuple[MetaPhoneBinding, ...]) -> dict:
    """Check an explicit tenant inventory; no implicit provisioning or billing.

    Multiple clinics may use the same Meta app/WABA, but one provider phone ID
    must never route into two clinics. One clinic should not silently acquire
    multiple phone IDs through this initial single-number pilot.
    """
    if type(bindings) is not tuple or not 1<=len(bindings)<=100:
        raise ValueError('Explicit clinic bindings required')
    if any(type(b) is not MetaPhoneBinding for b in bindings):
        raise TypeError('MetaPhoneBinding objects required')
    clinics=[b.clinic_id for b in bindings]
    phones=[b.phone_number_id for b in bindings]
    if len(set(clinics))!=len(clinics) or len(set(phones))!=len(phones):
        raise ValueError('Ambiguous clinic-to-provider phone routing')
    # A single Meta app's webhook is global across its WABAs. The initial
    # pilot supports only one explicit HTTPS callback per Meta App ID.
    callbacks={}
    for b in bindings:
        previous=callbacks.setdefault(b.app_id,b.https_callback_url)
        if previous!=b.https_callback_url:
            raise ValueError('Conflicting webhook callbacks for one Meta app')
    return {
        'clinics_configured_structurally':len(bindings),
        'meta_apps':len(callbacks),
        'provider_phone_ids_unique':True,
        'all_callbacks_structurally_https':True,
        'ids_owned_or_authenticated_with_meta':False,
        'app_subscription_verified':False,
        'webhook_delivery_verified':False,
        'live_whatsapp_connected':False,
        'send_permissions_verified':False,
        'network_calls':0,
        'messages_sent':0,
        'preproduction_only':True,
    }
