"""Fixed harmless child for pipe/deadline tests. NO networking or application imports."""
import json
import os
import sys
import time

raw = sys.stdin.buffer.read(32769)
data = json.loads(raw)
mode = data['calendar_id'].split('@')[0]
if mode == 'hang':
    time.sleep(60)
elif mode == 'partial':
    sys.stdout.write('{"status":')
    sys.stdout.flush()
    time.sleep(60)
elif mode == 'oversize':
    sys.stdout.buffer.write(b'x' * 262145)
elif mode == 'malformed':
    sys.stdout.write('not-json')
elif mode == 'failure':
    sys.stdout.write('{"status":200,"body":{}}')
    sys.exit(7)
elif mode == 'empty':
    pass
elif mode == 'duplicate':
    sys.stdout.write('{"status":200,"status":201,"body":{}}')
elif mode == 'invalid-status':
    sys.stdout.write('{"status":true,"body":{}}')
elif mode == 'valid-then-hang':
    sys.stdout.write('{"status":200,"body":{}}')
    sys.stdout.flush()
    time.sleep(60)
elif mode == 'stderr':
    sys.stderr.write(data['request']['headers']['Authorization'])
    sys.stdout.write('{"status":200,"body":{}}')
elif mode == 'fd':
    fd = int(data['request']['url'].rsplit('/', 1)[1], 16)
    try:
        os.fstat(fd)
        inherited = True
    except OSError:
        inherited = False
    print(json.dumps({'status': 200, 'body': {'inherited_fd': inherited}}))
else:
    print(json.dumps({'status': 200, 'body': {
        'isolated': sys.flags.isolated, 'no_site': sys.flags.no_site,
        'no_bytecode': sys.dont_write_bytecode,
        'secret': os.environ.get('NEXUS_SYNTHETIC_SECRET'),
        'pythonpath': os.environ.get('PYTHONPATH'),
        'app_loaded': 'nexus_adaptacao' in sys.modules,
        'cwd': os.getcwd()}}))
