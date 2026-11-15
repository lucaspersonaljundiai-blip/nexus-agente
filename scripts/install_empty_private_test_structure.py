"""Separately owner-authorized empty test structure only; no approval or ACL grants."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import rehearse_connected_test_acl_rollback as boundary

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'tools/twohour_pg_validation/activation/CURRENT_TARGET_EMPTY_PRIVATE_STRUCTURE_INSTALL_PROPOSAL.sql'
SHA='ecca776129e33e5b2d414e8797488f8494f189ba1ddebb0fdb17e6f18aa4b728'
FLAG='--owner-authorized-empty-private-structure'
SUCCESS='CONNECTED_EMPTY_PRIVATE_STRUCTURE_COMMITTED_VERIFIED'

def main():
    stage='authorization_and_source'
    try:
        if sys.argv[1:]!=[FLAG] or os.environ.get('RENDER_SERVICE_ID')!=boundary.SERVICE:raise PermissionError()
        raw=SOURCE.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=SHA:raise PermissionError()
        client=shutil.which('psql')
        if client is None:raise PermissionError()
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(os.environ.pop('PILOT_DATABASE_ADMIN_DSN'))
        cfg.setdefault('port','5432')
        for key in list(os.environ):
            if key.startswith(('PILOT_','NEXUS_')):os.environ.pop(key,None)
        stage='one_commit_attempt_and_readonly_verification'
        verified=boundary.execute(cfg,client,raw.decode(),success_marker=SUCCESS)
        result={'status':'EMPTY_PRIVATE_STRUCTURE_COMMITTED_VERIFIED' if verified else 'STATE_UNCONFIRMED_DO_NOT_RETRY',
          'approval_rows_created':False,'acl_migration_applied':False,'pilot_started':False,
          'provider_called':False,'retry_allowed':False,'stage':stage}
    except Exception:
        result={'status':'NOT_ATTEMPTED' if stage=='authorization_and_source' else 'STATE_UNCONFIRMED_DO_NOT_RETRY','stage':stage,'retry_allowed':False,'provider_called':False,'pilot_started':False}
    print('CONNECTED_EMPTY_PRIVATE_INSTALL '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='EMPTY_PRIVATE_STRUCTURE_COMMITTED_VERIFIED' else 1

if __name__=='__main__':raise SystemExit(main())
