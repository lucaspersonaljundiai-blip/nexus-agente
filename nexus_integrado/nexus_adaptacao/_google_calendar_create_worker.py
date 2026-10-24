"""Fixed isolated CREATE worker. Invoked only by the private-pipe wrapper.

Never import the application/package initializer. No credentials in argv/env,
no diagnostics on stdout/stderr, no retry. Dependencies are byte-pinned.
"""
import hashlib
import json
from pathlib import Path
import sys
import types

_MAX_INPUT = 32768
_MAX_OUTPUT = 262144
_TRANSPORT_SHA256 = '629484f80f64b274e42a9f56fcdac3f86270bb7543baeed449722b49c99114be'
_CANDIDATE_BLOB = 'b8aada1366ac8c8455ebba80a1aad531a7d770cc'


def _load(name, filename, *, sha256=None, git_blob=None):
    path = Path(__file__).resolve().parent / filename
    raw = path.read_bytes()
    if sha256 is not None and hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError()
    if git_blob is not None and hashlib.sha1(
            b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest() != git_blob:
        raise ValueError()
    # Compile the verified bytes, not a second file read subject to replacement.
    module = types.ModuleType(name)
    module.__file__ = str(path)
    module.__package__ = name.rpartition('.')[0]
    sys.modules[name] = module
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module


def main():
    output = b'{"status":0,"body":null}'
    try:
        if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
            raise ValueError()
        raw = sys.stdin.buffer.read(_MAX_INPUT + 1)
        if len(raw) > _MAX_INPUT:
            raise ValueError()
        # Synthetic package permits only the two explicit relative imports;
        # it never executes nexus_adaptacao/__init__.py or imports host hooks.
        package = types.ModuleType('_nexus_create_worker')
        package.__path__ = []
        sys.modules[package.__name__] = package
        candidate = _load(package.__name__ + '.calendar_write_candidate',
            'calendar_write_candidate.py', git_blob=_CANDIDATE_BLOB)
        transport = _load(package.__name__ + '.google_calendar_write_transport',
            'google_calendar_write_transport.py', sha256=_TRANSPORT_SHA256)
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=transport._unique,
                          parse_constant=transport._reject_constant)
        if type(data) is not dict or set(data) != {'calendar_id', 'request'}:
            raise ValueError()
        fields = data['request']
        if type(fields) is not dict or set(fields) != {'method', 'url', 'headers', 'body', 'timeout_seconds'}:
            raise ValueError()
        request = candidate.HttpRequest(**fields)
        result = transport.GoogleCalendarCreateTransport(
            allowed_calendar_id=data['calendar_id'], enabled=True)(request)
        encoded = json.dumps({'status': result.status, 'body': result.body},
            separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')
        if len(encoded) <= _MAX_OUTPUT:
            output = encoded
    except Exception:
        pass
    try:
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
    except Exception:
        pass


if __name__ == '__main__':
    main()
