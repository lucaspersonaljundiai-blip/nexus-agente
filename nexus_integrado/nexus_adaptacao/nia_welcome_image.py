"""Pinned owner-approved welcome image; default OFF, exact solo TEST only.

No public asset URL, import-time I/O, migration, enrollment or speech input.
Every upload and send is durably claimed before one provider request.
"""
import hashlib
import json
import secrets
from . import nia_audio as audio
from . import operator_whatsapp_send as operator

FLAG='NEXUS_NIA_WELCOME_IMAGE_ENABLED'
SHA256='b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1'
SIZE=1921134
TABLE='public.nexus_nia_image_assets_v1'
SCHEMA_SQL=audio.ASSET_SCHEMA_SQL.replace('nexus_nia_audio_assets_v1','nexus_nia_image_assets_v1')
IMAGE_ID='nia_welcome_image_v1'


class MetaImageTransport(audio.MetaAudioTransport):
    def upload_png(self,data):
        audio.require(type(data) is bytes and len(data)==SIZE
            and hashlib.sha256(data).hexdigest()==SHA256)
        boundary='nia'+secrets.token_hex(24)
        audio.require(boundary.encode() not in data)
        prefix=(f'--{boundary}\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\nimage/png\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="nia.png"\r\nContent-Type: image/png\r\n\r\n').encode('ascii')
        return self._post('media',prefix+data+f'\r\n--{boundary}--\r\n'.encode(),
            'multipart/form-data; boundary='+boundary,upload=True)

    def send_image(self,recipient,media_id):
        audio.require(recipient==self._config.get('recipient')
            and type(recipient) is str and operator._PHONE.fullmatch(recipient) is not None
            and type(media_id) is str and audio._MEDIA.fullmatch(media_id) is not None)
        payload=dict(messaging_product='whatsapp',recipient_type='individual',
            to=recipient,type='image',image=dict(id=media_id))
        return self._post('messages',json.dumps(payload,separators=(',',':')).encode(),
            'application/json',upload=False)


class ImageRegistry:
    def __init__(self,connect):self.connect=connect

    def lookup(self):
        with self.connect() as con,con.cursor() as cur:
            cur.execute('SELECT asset_sha256,asset_size,state,media_id,'
                "updated_at>CURRENT_TIMESTAMP-INTERVAL '24 hours' FROM "+TABLE+
                ' WHERE phone_id=%s AND clip_id=%s',(audio.PHONE,IMAGE_ID))
            row=cur.fetchone()
        audio.require(row is not None and row[:3]==(SHA256,SIZE,'ready') and row[4] is True
            and type(row[3]) is str and audio._MEDIA.fullmatch(row[3]) is not None)
        return row[3]

    def upload_once(self,data,wire,*,guard):
        audio.require(type(data) is bytes and len(data)==SIZE and hashlib.sha256(data).hexdigest()==SHA256)
        audio.require(guard() is True)
        with self.connect() as con,con.cursor() as cur:
            cur.execute('INSERT INTO '+TABLE+' (phone_id,clip_id,asset_sha256,asset_size,state,attempted_at,updated_at) '
                "VALUES(%s,%s,%s,%s,'attempted',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) ON CONFLICT DO NOTHING RETURNING clip_id",
                (audio.PHONE,IMAGE_ID,SHA256,SIZE))
            claimed=cur.fetchone()==(IMAGE_ID,)
        if not claimed:
            self.lookup()
            return dict(state='existing',external_attempts=0,retry_allowed=False)
        audio.require(guard() is True)
        result=wire.upload_png(data)
        audio.require(type(result) is audio.GraphResult and result.state in ('accepted','rejected','unknown'))
        if result.state=='accepted':audio.require(type(result.reference) is str and audio._MEDIA.fullmatch(result.reference) is not None)
        with self.connect() as con,con.cursor() as cur:
            cur.execute('UPDATE '+TABLE+' SET state=%s,media_id=%s,error_code=%s,updated_at=CURRENT_TIMESTAMP '
                "WHERE phone_id=%s AND clip_id=%s AND asset_sha256=%s AND state='attempted' RETURNING clip_id",
                ('ready' if result.state=='accepted' else result.state,result.reference,result.error_code,audio.PHONE,IMAGE_ID,SHA256))
            audio.require(cur.fetchone()==(IMAGE_ID,))
        return dict(state='ready' if result.state=='accepted' else result.state,external_attempts=1,retry_allowed=False)


def send_image_once(config,*,media_id,event,guard,wire):
    audio.require(type(event) is str and audio._SHA.fullmatch(event) is not None)
    audio.require(type(media_id) is str and audio._MEDIA.fullmatch(media_id) is not None)
    audio.require(guard() is True)
    request_id='nia-image-'+event
    recipient=operator._digest(config,'operator-recipient',config['clinic'],config['recipient'])
    payload=operator._digest(config,'nia-image-payload-v1',config['recipient'],media_id,SHA256,event)
    if not operator._claim(config,request_id,recipient,payload):
        result=operator.status(config,request_id);result['external_attempts_this_call']=0
        return result
    audio.require(guard() is True)
    result=wire.send_image(config['recipient'],media_id)
    audio.require(type(result) is audio.GraphResult and result.state in ('accepted','rejected','unknown'))
    if result.state=='accepted':
        audio.require(type(result.reference) is str and operator._PROVIDER.fullmatch(result.reference) is not None)
    return operator._complete_attempt(config,request_id,recipient,result.state,result.reference,result.error_code)


def send_after_text_once(env,*,clinic_id,sender,event_digest):
    if env.get(FLAG)!='1':return dict(state='disabled',external_attempts_this_call=0)
    try:
        from . import family_recorded_audio as recorded
        from .google_service_scram_pg import connect_service
        config,roles=recorded._config(env,clinic_id,sender)
        contact=operator._digest(config,'family_contact',clinic_id,sender)
        def connect():return connect_service(config['dsn'],connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000')
        with connect() as con,con.cursor() as cur:
            recorded._preflight(cur)
            def guard():
                choice,_,_=recorded._current(cur,config,contact,event_digest,roles)
                audio.require(choice==(1,'new_conversation'))
                return True
            guard()
            media=ImageRegistry(connect).lookup()
            return send_image_once(config,media_id=media,event=event_digest,guard=guard,
                wire=MetaImageTransport(config,enabled=True))
    except Exception:
        return dict(state='image_unconfirmed_text_preserved',retry_allowed=False)
