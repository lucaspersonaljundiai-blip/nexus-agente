"""Read-only psql transport/catalog probe. Never invokes the migration bundle."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import rehearse_connected_test_acl_rollback as boundary

def main():
    result={'status':'NOT_VERIFIED','read_only':True,'rehearsal_retried':False,'provider_called':False}
    try:
        if sys.argv[1:]!=['--inspect-client-transport-only'] or os.environ.get('RENDER_SERVICE_ID')!=boundary.SERVICE:raise PermissionError()
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(os.environ.pop('PILOT_DATABASE_ADMIN_DSN'))
        cfg.setdefault('port','5432')
        for key in list(os.environ):
            if key.startswith(('PILOT_','NEXUS_')):os.environ.pop(key,None)
        source=boundary.load_bundle()
        fingerprint=re.search(r'WITH tables AS \(.*?AS before_catalog_hash FROM summary \\gset',source,re.S).group(0)
        probe="\\set ON_ERROR_STOP on\nBEGIN READ ONLY;\nSELECT 1 WHERE current_setting('transaction_read_only')='on';\n\\echo READONLY_PSQL_CONNECTED\n"+fingerprint+"\n\\echo READONLY_PSQL_CATALOG_FINGERPRINTED\nROLLBACK;\n\\echo READONLY_PSQL_FINISHED\n"
        report=boundary.execute(cfg,shutil.which('psql'),probe,read_only_diagnostics=True)
        result.update(report,status='READONLY_CLIENT_PROBE_FINISHED')
    except Exception as error:
        result.update(error_type=type(error).__name__)
    print('CONNECTED_READONLY_CLIENT_PROBE '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='READONLY_CLIENT_PROBE_FINISHED' else 1

if __name__=='__main__':raise SystemExit(main())
