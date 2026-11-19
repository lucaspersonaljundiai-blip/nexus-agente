"""Private finite V7 question transport. Must be called by the durable outbox.

Uses pinned assets for fixed prompts and synthesizes V8 reviews locally.
No upload, grant or provider request on construction.
"""
from contextlib import closing
import json
import re

from .v7_conversation import Message, prompt_labels
from .v7_question_payload import question_payload
from .v7_reviewed_media import ReviewedAsset, load_audio_release
from .v8_solo_medical_approval import is_v8_run
from .v8_review_audio import narrate_mp3
from .v8_live_voice import answer_choice, download_voice, transcribe


class V7PrivateQuestionSender:
    def __init__(self, *, runtime, root, model_path=None, enabled=False):
        from .v6_private_pilot_runtime import V6PrivateSoloRuntime
        from .v6_welcome_assets import load_welcome_assets
        from nexus_integrado.nexus_adaptacao.nia_welcome_image import MetaImageTransport
        if type(runtime) is not V6PrivateSoloRuntime or enabled is not True:
            raise PermissionError('Private V7 sender unavailable')
        self.runtime = runtime
        self.model_path = model_path
        self.audios = load_audio_release(root, v8=is_v8_run(runtime.config.run_id))
        image, _ = load_welcome_assets(root)
        self.image = ReviewedAsset('welcome','image',
            'b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1',image.data)
        self.wire = MetaImageTransport(dict(phone='1368227223044885',version='v27.0',
            meta_token=runtime.env['NEXUS_V6_META_ACCESS_TOKEN'],recipient=runtime.config.recipient),enabled=True)

    def _asset(self, message):
        if type(message) is not Message:
            raise PermissionError('Exact V7 message required')
        if message.recording is not None:
            if (not is_v8_run(self.runtime.config.run_id) or message.kind != 'audio' or message.text
                    or message.recording not in ('welcome', 'voice_retry')
                    or message.recording == 'welcome' and message.stage != 'welcome'
                    or message.recording == 'voice_retry' and not prompt_labels(message.stage)):
                raise PermissionError('Exact V8 recording required')
            return self.audios[message.recording]
        if message.kind == 'image' and message.stage == 'welcome':
            return self.image
        if message.kind == 'audio' and message.stage in self.audios:
            if message.stage == 'welcome' and message.text:
                raise PermissionError('Opening requires the exact reviewed recording')
            return self.audios[message.stage]
        raise PermissionError('No reviewed asset for this stage')

    def _media_id(self, asset):
        with closing(self.runtime.connect()) as conn, conn, conn.cursor() as cur:
            cur.execute('SELECT media_id FROM nexus_v7_test.media_assets '
                        "WHERE phone_id=%s AND asset_sha256=%s AND asset_size=%s AND state='READY' "
                        "AND updated_at>clock_timestamp()-interval '29 days'",
                        ('1368227223044885',asset.sha256,len(asset.data)))
            row = cur.fetchone()
        if not row or type(row[0]) is not str or not re.fullmatch(r'[0-9]{5,40}',row[0]):
            raise PermissionError('Reviewed upload not available')
        return row[0]

    def media_permitted(self, message):
        try:
            if self.runtime.authority.current() is not True:
                return False
            if self._synthetic_audio(message):
                return type(message.text) is str and bool(message.text.strip()) and len(message.text)<=900
            self._media_id(self._asset(message))
            return True
        except Exception:
            return False

    def _synthetic_audio(self, message):
        return (type(message) is Message and message.kind=='audio'
                and is_v8_run(self.runtime.config.run_id)
                and message.stage != 'welcome'
                and message.recording is None
                and bool(message.text))

    def recognize(self, reply, *, stage):
        if self.model_path is None or not self.runtime.authority.current():
            return None
        try:
            audio = download_voice(reply, token=self.runtime.env['NEXUS_V6_META_ACCESS_TOKEN'])
            return answer_choice(stage, transcribe(audio, model_path=self.model_path, stage=stage))
        except Exception:
            # Never log a participant's message ID, raw audio, or transcription.
            return None

    def send(self, message):
        from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult
        r = self.runtime
        try:
            if (r.authority.current() is not True
                    or not r.line.verify(access_token=r.env['NEXUS_V6_META_ACCESS_TOKEN'],
                        graph_version='v27.0',phone_number_id='1368227223044885')
                    or r.authority.current() is not True):
                return 'rejected', None
            if message.kind == 'text':
                payload = question_payload(message,recipient=r.config.recipient,
                    clinic_id=r.binding['clinic_id'],conversation_ref=r.config.run_id,
                    digest_key=r.digest_key)
                data = json.dumps(payload,ensure_ascii=True,separators=(',',':')).encode('ascii')
                if len(data)>8192:
                    return 'rejected',None
                result = self.wire._post('messages',data,'application/json',upload=False)
            elif self._synthetic_audio(message):
                upload = self.wire.upload_mp3(narrate_mp3(message.text))
                if type(upload) is not GraphResult or upload.state != 'accepted':
                    return (upload.state if type(upload) is GraphResult else 'unknown'), None
                if r.authority.current() is not True:
                    return 'rejected', None
                result = self.wire.send_audio(r.config.recipient, upload.reference)
            else:
                asset = self._asset(message)
                reference = self._media_id(asset)
                result = (self.wire.send_image(r.config.recipient,reference) if asset.kind=='image'
                          else self.wire.send_audio(r.config.recipient,reference))
            if type(result) is not GraphResult:
                return 'unknown',None
            return result.state, result.reference if result.state=='accepted' else None
        except Exception:
            return 'unknown',None
