"""Opt-in post-spawn deadline for CREATE HTTP; not an end-to-end hardwall.

A fixed isolated Python worker receives secrets only through private stdin.
After Popen returns, bounded nonblocking pipes are supervised until deadline;
timeout/invalid output kills and reaps the worker, returning unknown, no retry.
Process creation, OS scheduling and kill/reap latency remain outside a hard
wall-clock guarantee. No Render/gthread acceptance or runtime wiring is implied.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

from .google_calendar_write_transport import (
    CalendarTransportUnavailable, GoogleCalendarCreateTransport, _request,
    _unique, _reject_constant,
)

_HELPER = Path(__file__).resolve().with_name('_google_calendar_create_worker.py')
_HELPER_SHA256 = '245d92d555354dfccb552593e0e0909085b09c094474735ba38cc3f66e02f23c'
_MAX_INPUT = 32768
_MAX_OUTPUT = 262144


class GoogleCalendarProcessTransport:
    def __init__(self, *, allowed_calendar_id, enabled=False,
                 host_process_execution_accepted=False, deadline_seconds=5.0):
        GoogleCalendarCreateTransport(allowed_calendar_id=allowed_calendar_id,
                                      enabled=enabled)
        if (type(host_process_execution_accepted) is not bool
                or type(deadline_seconds) not in (int, float)
                or not math.isfinite(deadline_seconds)
                or not 0.05 <= deadline_seconds <= 10):
            raise ValueError('Explicit process transport configuration required')
        self._calendar = allowed_calendar_id
        self._enabled = enabled and host_process_execution_accepted
        self._deadline = deadline_seconds

    def __call__(self, request):
        try:
            from .calendar_write_candidate import HttpRequest, HttpResponse
        except ImportError:
            raise CalendarTransportUnavailable('Calendar transport unavailable') from None
        if not self._enabled:
            return HttpResponse(0)
        process = None
        selector = None
        try:
            path, headers, body = _request(request, HttpRequest, self._calendar)
            payload = json.dumps({'calendar_id': self._calendar, 'request': {
                'method': request.method, 'url': 'https://www.googleapis.com' + path,
                'headers': headers, 'body': None if body is None else json.loads(body),
                'timeout_seconds': request.timeout_seconds}},
                separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')
            if len(payload) > _MAX_INPUT:
                return HttpResponse(0)
            with _HELPER.open('rb') as source:
                helper = source.read(65537)
            if len(helper) > 65536 or hashlib.sha256(helper).hexdigest() != _HELPER_SHA256:
                return HttpResponse(0)
            interpreter = str(Path(sys.executable).resolve(strict=True))
            # Standard supported fork/exec with no Python preexec callback.
            # close_fds closes inherited host FDs, even those marked inheritable.
            # No shell, PATH lookup, ambient environment, app or site imports.
            process = subprocess.Popen(
                [interpreter, '-I', '-S', '-B', str(_HELPER)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, close_fds=True, shell=False,
                env={'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'}, cwd='/', bufsize=0)
            deadline = time.monotonic() + min(self._deadline, request.timeout_seconds)
            selector = selectors.DefaultSelector()
            os.set_blocking(process.stdin.fileno(), False)
            os.set_blocking(process.stdout.fileno(), False)
            selector.register(process.stdin, selectors.EVENT_WRITE, 'input')
            selector.register(process.stdout, selectors.EVENT_READ, 'output')
            sent = 0
            output = bytearray()
            eof = False
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return HttpResponse(0)
                exited = process.poll()
                if eof and exited is not None:
                    if exited != 0:
                        return HttpResponse(0)
                    break
                for key, _ in selector.select(min(remaining, 0.05)):
                    if key.data == 'input':
                        try:
                            sent += os.write(key.fd, payload[sent:sent + 8192])
                        except BlockingIOError:
                            continue
                        if sent == len(payload):
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                    else:
                        try:
                            chunk = os.read(key.fd, min(8192, _MAX_OUTPUT + 1 - len(output)))
                        except BlockingIOError:
                            continue
                        if not chunk:
                            eof = True
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                        else:
                            output.extend(chunk)
                            if len(output) > _MAX_OUTPUT:
                                return HttpResponse(0)
            # Recheck after wait/poll and before accepting an outcome.
            if time.monotonic() >= deadline:
                return HttpResponse(0)
            result = json.loads(output.decode('utf-8'), object_pairs_hook=_unique,
                                parse_constant=_reject_constant)
            if (type(result) is not dict or set(result) != {'status', 'body'}
                    or type(result['status']) is not int
                    or (result['status'] != 0 and not 100 <= result['status'] <= 599)
                    or (result['body'] is not None and type(result['body']) is not dict)):
                return HttpResponse(0)
            if time.monotonic() >= deadline or result['status'] == 0:
                return HttpResponse(0)
            return HttpResponse(result['status'], result['body'])
        except Exception:
            return HttpResponse(0)
        finally:
            cleanup_failed = False
            try:
                if selector is not None:
                    selector.close()
            except Exception:
                cleanup_failed = True
            finally:
                # Selector cleanup must never bypass terminating/reaping a child.
                if process is not None:
                    # OS kill/reap latency is NOT an absolute-time promise.
                    try:
                        if process.poll() is None:
                            try:
                                process.kill()
                            except ProcessLookupError:
                                pass
                        process.wait()
                    except Exception:
                        cleanup_failed = True
                    finally:
                        for stream in (process.stdin, process.stdout):
                            if stream is not None:
                                try:
                                    stream.close()
                                except Exception:
                                    cleanup_failed = True
            if cleanup_failed:
                # Candidate turns this sanitized failure into unknown, not applied.
                raise CalendarTransportUnavailable('Calendar process cleanup unavailable') from None
