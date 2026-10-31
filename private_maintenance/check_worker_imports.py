"""Build-only import probe. No env/secret access, DB connection or provider call."""
import argparse
import inspect
from pathlib import Path
import signal
import sys
import threading
p=argparse.ArgumentParser();p.add_argument('--source',required=True);a=p.parse_args()
root=Path(a.source).resolve();private=root/'private_maintenance';runtime=root/'nexus_integrado'
if not (private/'custodian_cli.py').is_file():raise SystemExit('Reviewed source missing')
sys.path[:0]=[str(private),str(private/'supplied'),str(runtime)]
from google.oauth2 import _client
import google.auth
import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import custodian_cli
from concrete_wiring import implementation_digest
assert threading.current_thread() is threading.main_thread()
assert hasattr(signal,'SIGALRM') and hasattr(signal,'setitimer')
assert 'can_retry' in inspect.signature(_client.refresh_grant).parameters
print('IMPORT_ONLY_PASS',sys.version.split()[0],google.auth.__version__,psycopg.__version__)
print('SOURCE_DIGEST',implementation_digest())
