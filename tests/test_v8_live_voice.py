import base64
import hashlib
from io import BytesIO
import json
import unittest

from scripts.v6_exclusive_meta_line import PHONE
from scripts.v7_conversation import VoiceReply
from scripts.v8_live_voice import answer_choice, download_voice


class LocalVoiceTransportTests(unittest.TestCase):
    def test_negative_and_uncertain_exams_are_distinct(self):
        self.assertEqual(answer_choice('exams','Eu não vou levar exames.'),'2')
        self.assertEqual(answer_choice('exams','Vou levar exames.'),'1')
        self.assertEqual(answer_choice('exams','Ainda não sei.'),'3')
        self.assertIsNone(answer_choice('exams','Não ouvi se vou levar exames.'))
        self.assertEqual(answer_choice('review_exams','Quero corrigir.'),'2')

    def test_only_signed_media_from_the_test_line_is_downloaded_and_checksummed(self):
        data = b'OggS OpusHead mock'
        digest = hashlib.sha256(data)
        voice = VoiceReply('a'*64,'112233',base64.b64encode(digest.digest()).decode(),1)
        base = 'https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=112233'
        metadata = {'url':base,'id':voice.media_id,'file_size':len(data),'sha256':digest.hexdigest(),
                    'messaging_product':'whatsapp','mime_type':'audio/ogg'}
        requested = []

        class Response(BytesIO):
            status = 200

        def open_mock(request, *, timeout):
            requested.append(request.full_url)
            if request.full_url.startswith('https://graph.facebook.com/'):
                return Response(json.dumps(metadata).encode())
            return Response(data)

        self.assertEqual(download_voice(voice,token='synthetic',opener=open_mock),data)
        self.assertEqual(requested,
            [f'https://graph.facebook.com/v27.0/112233?phone_number_id={PHONE}',base])
        metadata['url'] = base.replace('112233','998877')
        with self.assertRaises(ValueError):
            download_voice(voice,token='synthetic',opener=open_mock)
        self.assertEqual(len(requested),3)
        metadata['url'] = base
        metadata['sha256'] = 'b'*64
        with self.assertRaises(ValueError):
            download_voice(voice,token='synthetic',opener=open_mock)
        requested.clear()
        metadata['sha256'] = digest.hexdigest()
        self.assertEqual(download_voice(voice,token='synthetic',phone_id='10000000002',
                                        graph_version='v26.0',opener=open_mock),data)
        self.assertEqual(requested, [
            'https://graph.facebook.com/v26.0/112233?phone_number_id=10000000002',base])
