"""Exact source-byte boundary, not control-plane authentication or run approval.

The parent must independently verify the remote manifest and deployment commit.
This module never connects, provisions approval, refreshes tokens or starts work.
"""
import hashlib
import re
from pathlib import Path


def verify_source_binding(root,manifest,*,deployment_commit):
    root=Path(root).resolve(strict=True)
    if (type(manifest) is not dict or manifest.get('state')!='REMOTE_BYTES_VERIFIED_NOT_DEPLOYMENT_APPROVAL'
        or type(deployment_commit) is not str or not re.fullmatch('[0-9a-f]{40}',deployment_commit)
        or manifest.get('source_commit')!=deployment_commit):raise PermissionError('Exact deployment source binding required')
    files=manifest.get('files')
    if type(files) is not dict or not files or type(manifest.get('verified_python_files')) is not int or manifest['verified_python_files']!=len(files):raise PermissionError('Exact source inventory required')
    actual=set()
    for prefix in ('private_maintenance','nexus_integrado/nexus_adaptacao'):
        base=root/prefix
        if not base.is_dir() or base.is_symlink():raise PermissionError('Source roots unavailable')
        for path in base.rglob('*.py'):
            if '__pycache__' in path.parts or (prefix=='private_maintenance' and path.name.startswith('test_')):continue
            actual.add(path.relative_to(root).as_posix())
    if actual!=set(files):raise PermissionError('Source inventory changed')
    for relative,metadata in files.items():
        p=Path(relative)
        if (type(relative) is not str or p.is_absolute() or p.as_posix()!=relative or '..' in p.parts
            or type(metadata) is not dict or set(metadata)!={'git_blob','sha256'}
            or not re.fullmatch('[0-9a-f]{64}',metadata.get('sha256',''))
            or not re.fullmatch('[0-9a-f]{40}',metadata.get('git_blob',''))):raise PermissionError('Invalid source entry')
        path=root/p
        if any((root/Path(*p.parts[:i])).is_symlink() for i in range(1,len(p.parts)+1)) or not path.resolve(strict=True).is_relative_to(root):raise PermissionError('Symlink source refused')
        data=path.read_bytes()
        if (hashlib.sha256(data).hexdigest()!=metadata['sha256'] or hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()!=metadata['git_blob']):raise PermissionError('Source bytes changed')
    return {'source_commit':deployment_commit,'verified_files':len(files),'run_authorized':False}
