"""Private V6 welcome sidecar. No DDL, legacy registry, routes or auto-start.

Only after a current signed first click and accepted confirmation text. The
fresh per-run choice proves an inbound turn within the finite pilot window.
Image/audio preserve original bytes. Claims and actual I/O leases precede each
provider call; existing/uncertain attempts never authorize another call.
"""
from contextlib import closing
from datetime import timedelta
import hashlib
import hmac
import re

from .v6_welcome_assets import WelcomeAsset,SPECS,load_welcome_assets
from .v6_exclusive_meta_line import V6ExclusiveMetaLine,PHONE
from .v6_pg_offer_store import V6PgOfferStore
from .v6_pg_ledger import V6PgStore
from .v6_independent_booking import Request
from .v6_private_google_capability import V6CurrentWriteAuthority
from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult
from nexus_integrado.nexus_adaptacao.nia_welcome_image import MetaImageTransport

_MEDIA=re.compile(r'[0-9]{5,40}\Z')
_PROVIDER=re.compile(r'wamid\.[A-Za-z0-9_+/=.:-]{1,512}\Z')


class V6MediaStore:
    def __init__(self,*,offers,ledger,offer_ref,digest_key,current_authority,enabled=False):
        if (type(offers) is not V6PgOfferStore or type(ledger) is not V6PgStore
                or offers._binding[:2]!=ledger._binding[:2]
                or offers._connect!=ledger._connect
                or type(digest_key) is not bytes or len(digest_key)!=32
                or not callable(current_authority)):
            raise PermissionError('Private V6 media binding required')
        self.offers,self.ledger=offers,ledger
        self.ref,self.key,self.authority,self.enabled=offer_ref,digest_key,current_authority,enabled is True
        self.binding=(*offers._binding,offer_ref)

    def _current(self,cur):
        if not self.enabled or self.authority() is not True:return False
        run,clinic,sender,ref=self.binding
        # Narrow existing definer read-lock; runtime never updates runs.
        cur.execute("SELECT fence_state,relay_enabled,consent_current,opens_at,closes_at,clock_timestamp() "
            "FROM nexus_v6_test.locked_run_state(%s)",(run,))
        row=cur.fetchone()
        if (not row or row[:3]!=('RUNNING',True,True)
                or not row[3]<=row[5]<row[4]-timedelta(seconds=30)):return False
        cur.execute("SELECT state,selection_event_digest,expires_at>clock_timestamp()+interval '30 seconds' "
            "FROM nexus_v6_test.offers WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s FOR SHARE",
            (run,clinic,sender,ref))
        offer=cur.fetchone()
        if (not offer or offer[0] not in ('SELECTED','CONFIRMED') or offer[2] is not True
                or type(offer[1]) is not str or not re.fullmatch('[0-9a-f]{64}',offer[1])):return False
        cur.execute("SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s AND clinic_id=%s "
            "AND sender_digest=%s AND offer_ref=%s AND menu_kind='CONFIRM' AND state='ACCEPTED'",self.binding)
        return cur.fetchone()==(1,)

    def current(self):
        try:
            with self.ledger._tx() as cur:return self._current(cur)
        except Exception:return False

    def preflight(self):
        # Missing table, wrong owner/role or excessive ACL => no media effects.
        with self.ledger._tx() as cur:
            cur.execute("SELECT current_user='nexus_v6_runtime',pg_get_userbyid(relowner)<>current_user,"
                "has_table_privilege(current_user,oid,'SELECT'),has_table_privilege(current_user,oid,'INSERT'),"
                "has_table_privilege(current_user,oid,'UPDATE'),has_table_privilege(current_user,oid,'DELETE'),"
                "has_table_privilege(current_user,oid,'TRUNCATE'),has_table_privilege(current_user,oid,'TRIGGER'),"
                "has_table_privilege(current_user,oid,'REFERENCES') FROM pg_class "
                "WHERE oid=to_regclass('nexus_v6_test.media_attempts')")
            if cur.fetchone()!=(True,True,True,True,True,False,False,False,False):raise PermissionError()

    def claim(self,asset,phase):
        asset.validate()
        if phase not in ('UPLOAD','SEND'):return False
        with self.ledger._tx() as cur:
            if not self._current(cur):return False
            if phase=='SEND':
                cur.execute("SELECT 1 FROM nexus_v6_test.media_attempts WHERE run_id=%s AND clinic_id=%s "
                    "AND sender_digest=%s AND offer_ref=%s AND asset_kind=%s AND phase='UPLOAD' "
                    "AND state='ACCEPTED' AND asset_sha256=%s",(*self.binding,asset.kind,SPECS[asset.kind][2]))
                if cur.fetchone()!=(1,):return False
            cur.execute("INSERT INTO nexus_v6_test.media_attempts(run_id,clinic_id,sender_digest,offer_ref,asset_kind,phase,"
                "asset_sha256,state) VALUES(%s,%s,%s,%s,%s,%s,%s,'ATTEMPTED') ON CONFLICT DO NOTHING RETURNING 1",
                (*self.binding,asset.kind,phase,SPECS[asset.kind][2]))
            return cur.fetchone()==(1,)

    def complete(self,asset,phase,result):
        if type(result) is not GraphResult or result.state not in ('accepted','rejected','unknown'):raise ValueError()
        media=None;digest=None
        if result.state=='accepted':
            if type(result.reference) is not str:raise ValueError()
            if phase=='UPLOAD':
                if not _MEDIA.fullmatch(result.reference):raise ValueError()
                media=result.reference
            else:
                if not _PROVIDER.fullmatch(result.reference):raise ValueError()
                digest=hmac.new(self.key,b'v6-meta-receipt\0'+result.reference.encode(),hashlib.sha256).hexdigest()
        with self.ledger._tx() as cur:
            # Receipt persistence survives expiry/revocation; it grants no SEND.
            cur.execute("UPDATE nexus_v6_test.media_attempts SET state=%s,media_id=%s,provider_digest=%s,"
                "completed_at=clock_timestamp() WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s "
                "AND offer_ref=%s AND asset_kind=%s AND phase=%s AND asset_sha256=%s AND state='ATTEMPTED' RETURNING 1",
                (result.state.upper(),media,digest,*self.binding,asset.kind,phase,SPECS[asset.kind][2]))
            if cur.fetchone()!=(1,):raise PermissionError()


class V6WelcomeWire:
    def __init__(self,*,token,recipient,line,current_authority):
        if (type(line) is not V6ExclusiveMetaLine or line._token!=token or line._version!='v27.0'
                or line._enabled is not True or recipient!='5511995814886' or not callable(current_authority)):
            raise PermissionError()
        self.token,self.line,self.authority=token,line,current_authority
        self.wire=MetaImageTransport(dict(phone=PHONE,version='v27.0',meta_token=token,recipient=recipient),enabled=True)
        self.recipient=recipient

    def call(self,asset,phase,media_id,*,guard):
        asset.validate()
        if (not guard() or self.authority() is not True
                or not self.line.verify(access_token=self.token,graph_version='v27.0',phone_number_id=PHONE)
                or not guard() or self.authority() is not True):raise PermissionError()
        if phase=='UPLOAD':
            return self.wire.upload_png(asset.data) if asset.kind=='IMAGE' else self.wire.upload_mp3(asset.data)
        if phase!='SEND' or type(media_id) is not str or not _MEDIA.fullmatch(media_id):raise PermissionError()
        return (self.wire.send_image(self.recipient,media_id) if asset.kind=='IMAGE'
                else self.wire.send_audio(self.recipient,media_id))


def send_bundle_once(store,wire,assets,*,request):
    """One explicit invocation; any old/unknown phase blocks the remainder."""
    if type(store) is not V6MediaStore or type(wire) is not V6WelcomeWire:return 'V6_WELCOME_DISABLED'
    try:
        if not store.enabled or type(assets) is not tuple or tuple(a.kind for a in assets)!=('IMAGE','AUDIO'):
            return 'V6_WELCOME_DISABLED'
        for a in assets:
            if type(a) is not WelcomeAsset:raise ValueError()
            a.validate()
        store.preflight()
        for asset in assets:
            media=None
            for phase in ('UPLOAD','SEND'):
                if not store.claim(asset,phase):return 'V6_WELCOME_ALREADY_ATTEMPTED_OR_DENIED'
                with store.ledger.provider_lease(request) as lease:
                    def guard():return (store.current() and store.ledger.provider_lease_active_under_lock(request,lease))
                    result=wire.call(asset,phase,media,guard=guard)
                    store.complete(asset,phase,result)
                    if result.state!='accepted':return 'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED'
                    if phase=='UPLOAD':media=result.reference
        return 'V6_WELCOME_IMAGE_AUDIO_META_ACCEPTED'
    except Exception:
        # A claim/provider/COMMIT may already exist; never retry on exception.
        return 'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED'


def welcome_once(runtime,root):
    """Private host only; protected CLI approval is separate from click input."""
    if runtime.env.get('NEXUS_V6_WELCOME_MEDIA_APPROVED')!='YES':return 'V6_WELCOME_DISABLED'
    try:
        if type(runtime.authority) is not V6CurrentWriteAuthority:raise PermissionError()
        store=V6MediaStore(offers=runtime.offers,ledger=runtime.ledger,offer_ref=runtime.config.offer_ref,
            digest_key=runtime.digest_key,current_authority=runtime.authority.current,enabled=True)
        wire=V6WelcomeWire(token=runtime.env['NEXUS_V6_META_ACCESS_TOKEN'],recipient=runtime.config.recipient,
            line=runtime.line,current_authority=runtime.authority.current)
        request=Request(runtime.config.run_id,runtime.binding['clinic_id'],
            'v6-media-'+hashlib.sha256(runtime.config.offer_ref.encode()).hexdigest(),runtime.config.slot_id)
        return send_bundle_once(store,wire,load_welcome_assets(root),request=request)
    except Exception:return 'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED'
