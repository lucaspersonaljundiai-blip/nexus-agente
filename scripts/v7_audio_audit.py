"""Transcribe pinned original MP3s for review, never enable a recording/send.

Optional offline audit dependency: faster-whisper==1.2.1. Run separately from
the application. A transcript/lexical score is evidence, not listening approval.
"""
import argparse
from datetime import datetime, timezone
import difflib
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import subprocess
import unicodedata


def normalize(text):
    text = ''.join(c for c in unicodedata.normalize('NFKD', text.lower())
                   if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


def audit(*, manifest, audio_dir, output, model_name='small'):
    from faster_whisper import WhisperModel
    import numpy as np
    catalog = json.loads(Path(manifest).read_text())
    clips = catalog['clips']
    if len(clips) != 30 or len({c['number'] for c in clips}) != 30:
        raise ValueError('Exact thirty-clip catalog required')
    paths = []
    for clip in clips:
        path = Path(audio_dir)/Path(clip['file']).name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != clip['sha256']:
            raise ValueError('Original audio hash mismatch')
        paths.append(path)
    model = WhisperModel(model_name, device='cpu', compute_type='int8', cpu_threads=2)
    model_path = Path(model_name)
    model_revision = model_path.name if model_path.is_dir() else None
    report = {'created_at':datetime.now(timezone.utc).isoformat(),
              'method':'automatic_speech_recognition_not_human_listening',
              'model':'Systran/faster-whisper-small' if model_revision else model_name,
              'model_revision':model_revision, 'engine':'faster-whisper',
              'source_manifest_sha256':hashlib.sha256(Path(manifest).read_bytes()).hexdigest(),
              'engine_version':importlib.metadata.version('faster-whisper'),
              'language':'pt', 'transcription_complete':False,
              'send_authorized':False, 'clips':[]}
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    for clip, path in zip(clips, paths):
        # Decode explicitly to avoid depending on PyAV's changing file API.
        decoded = subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(path),
            '-f','f32le','-ac','1','-ar','16000','pipe:1'], capture_output=True,
            check=True, timeout=20).stdout
        waveform = np.frombuffer(decoded, dtype=np.float32)
        segments, info = model.transcribe(waveform, language='pt', beam_size=5,
            temperature=0, condition_on_previous_text=False, vad_filter=False)
        segments = list(segments)
        transcript = ' '.join(s.text.strip() for s in segments).strip()
        expected = clip['expected_script']
        ratio = (difflib.SequenceMatcher(None, normalize(expected), normalize(transcript)).ratio()
                 if expected else None)
        report['clips'].append({'number':clip['number'], 'clip_id':clip['clip_id'],
            'stage':clip['stage'], 'sha256':clip['sha256'], 'transcript':transcript,
            'expected_script':expected, 'lexical_similarity':ratio,
            'semantic_and_listening_review_complete':False,
            'send_authorized':False,
            'segments':[{'start':s.start,'end':s.end,'text':s.text.strip(),
                         'avg_logprob':s.avg_logprob,'no_speech_prob':s.no_speech_prob}
                        for s in segments]})
        # Checkpoint only; incomplete reports explicitly remain incomplete.
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print('TRANSCRIBED_'+str(clip['number']).zfill(2), flush=True)
    report['transcription_complete'] = True
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--audio-dir', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--model', default='small')
    args = parser.parse_args()
    audit(manifest=args.manifest, audio_dir=args.audio_dir, output=args.output, model_name=args.model)
