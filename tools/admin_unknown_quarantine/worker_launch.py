"""Explicit future worker command. Uses existing runtime62 claim/run machinery.

Input contains deployment metadata only, not tokens/DSNs. Existing private
runtime environment supplies existing custody. Never resets a consumed claim.
"""
import hashlib,json,os,stat,sys
from pathlib import Path

def main(*,execute=False):
    if execute is not True:raise PermissionError('Worker execution explicitly disabled')
    root=Path(__file__).resolve().parents[2]
    sys.path[:0]=[str(root/'private_maintenance'),str(root/'private_maintenance/supplied'),str(root/'nexus_integrado')]
    import custodian_cli as cli
    import custodian_worker as worker
    from authenticated_bridge import unique_object
    from verify_runtime62 import verify
    verify(root)
    raw=os.environ['NEXUS_PRIVATE_CUSTODIAN_MANIFEST_JSON']
    if len(raw)>8192:raise PermissionError('Manifest too large')
    manifest=json.loads(raw,object_pairs_hook=unique_object)
    if type(manifest) is not dict or set(manifest)!=cli.FIELDS:raise PermissionError('Exact existing manifest required')
    if manifest['python_executable']!=str(Path(sys.executable).resolve()):raise PermissionError('Existing executable differs')
    tag=hashlib.sha256(manifest['run_id'].encode()).hexdigest()
    directory=Path('/tmp')/('nexus-approved-custodian-'+tag)
    try:directory.mkdir(mode=0o700)
    except FileExistsError:pass
    ds=directory.lstat()
    if not stat.S_ISDIR(ds.st_mode) or ds.st_uid!=os.geteuid() or stat.S_IMODE(ds.st_mode)!=0o700:raise PermissionError('Private launch directory required')
    # Local write-once launch marker complements (never replaces) DB claim.
    fd=os.open(directory/'launch.once',os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
    fd=os.open(directory/'manifest.json',os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as stream:json.dump(manifest,stream,sort_keys=True);stream.flush();os.fsync(stream.fileno())
    # load_manifest validates metadata/source digest; worker.run consumes the
    # NEW DB execution claim and uses real finite maintenance/heartbeat loop.
    return worker.main(['--manifest',str(directory/'manifest.json'),'--run','--include-changes'])

if __name__=='__main__':
    try:
        if sys.argv[1:]!=['--run-approved']:raise PermissionError('Explicit approved command required')
        main(execute=True)
    except BaseException:
        # Fixed status only. No automatic relaunch/reset/retry/provider cleanup.
        print('STOPPED_RECONCILIATION_REQUIRED_NO_RETRY',flush=True)
        import time
        while True:time.sleep(3600)
