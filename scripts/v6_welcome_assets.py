"""Pinned original welcome assets. Local reads only; no extraction or uploads."""
import base64
from dataclasses import dataclass,field
import hashlib
import io
from pathlib import Path
import zipfile

SPECS={
    'IMAGE':('image/png',1921134,'b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1'),
    'AUDIO':('audio/mpeg',220020,'03ece5c6fc158abd2a23d14d5eff83fc654a8880ee6486f6a1facea0c7032bcd'),
}
ZIP_SHA='d425a60f0341145636dc5a0b4ad4b3895b78b5bfc00203d8b37bc8dfd082157f'

@dataclass(frozen=True,repr=False)
class WelcomeAsset:
    kind:str
    data:bytes=field(repr=False)
    def __repr__(self):return 'WelcomeAsset(<pinned private bytes>)'
    def validate(self):
        if self.kind not in SPECS or type(self.data) is not bytes:raise ValueError('Welcome asset unavailable')
        _,size,digest=SPECS[self.kind]
        if len(self.data)!=size or hashlib.sha256(self.data).hexdigest()!=digest:raise ValueError('Welcome asset mismatch')
        return self

def _parts(root,prefix,count):
    folder=Path(root).resolve(strict=True)/'private_assets'
    if folder.is_symlink() or not folder.is_dir():raise ValueError('Private assets unavailable')
    chunks=[]
    for index in range(1,count+1):
        p=folder/(prefix+f'.part{index:02d}')
        if p.is_symlink() or p.resolve(strict=True).parent!=folder:raise ValueError('Private asset path denied')
        with p.open('rb') as stream:raw=stream.read(900001)
        if len(raw)>900000:raise ValueError('Private asset part too large')
        chunks.append(b''.join(raw.split()))
    return base64.b64decode(b''.join(chunks),validate=True)

def load_welcome_assets(root):
    image=WelcomeAsset('IMAGE',_parts(root,'nia_welcome_image_20261114.b64',32)).validate()
    raw=_parts(root,'nia_30_audios_20261114.zip.b64',6)
    if len(raw)>4000000 or hashlib.sha256(raw).hexdigest()!=ZIP_SHA:raise ValueError('Private audio archive mismatch')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members=[m for m in archive.infolist() if m.filename=='NIA_30_audios/audios/01_boas_vindas.mp3']
        if len(members)!=1 or members[0].file_size!=SPECS['AUDIO'][1]:raise ValueError('Welcome clip unavailable')
        with archive.open(members[0]) as stream:data=stream.read(SPECS['AUDIO'][1]+1)
    return image,WelcomeAsset('AUDIO',data).validate()
