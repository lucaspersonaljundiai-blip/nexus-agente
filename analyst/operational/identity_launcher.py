"""Host-designated Secret File -> private pipe -> existing identity server.

No discovery, token creation, environment credential lookup, or network calls.
The host must authorize provisioning/reading the file separately from this code.
"""
import errno
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys

from analyst.operational.github_cli import Parser, public_json
from analyst.operational.identity_admin import IdentityAdmin, Trust


def read_designated(path):
    if not Path(path).is_absolute():
        raise ValueError()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    return read_fd_and_close(fd)


def read_fd_and_close(fd):
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            raise ValueError()
        raw = os.read(fd, 4097)
        if len(raw) > 4096:
            raise ValueError()
        # Secret File contract: complete Bearer header, optional one final LF.
        value = raw[:-1] if raw.endswith(b'\n') else raw
        if not re.fullmatch(rb'Bearer [A-Za-z0-9_.~-]{1,4000}',value):
            raise ValueError()
        return value
    finally:
        os.close(fd)


def _read_beneath(directory, name):
    """Resolve a host-projected file only inside an already designated directory.

    Each opened component uses O_NOFOLLOW; symlinks are read as metadata and
    resolved under the pinned directory descriptor. No outside path is opened.
    This trusts the host to provision this directory, not an untrusted caller.
    """
    if not name or name in ('.','..') or '/' in name:
        raise ValueError()
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    current = root
    remaining = [name]
    walked = []
    links = 0
    try:
        while remaining:
            part, rest = remaining[0], remaining[1:]
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if rest:
                flags |= os.O_DIRECTORY
            try:
                fd = os.open(part, flags, dir_fd=current)
            except OSError as error:
                if error.errno not in (errno.ELOOP, errno.ENOTDIR) or links >= 8:
                    raise
                target = os.readlink(part, dir_fd=current)
                links += 1
                if os.path.isabs(target):
                    # Absolute links are acceptable only within this exact root.
                    target = str(Path(target).relative_to(directory))
                    path = []
                else:
                    path = walked.copy()
                for component in target.split('/') + rest:
                    if component in ('', '.'):
                        continue
                    if component == '..':
                        if not path:
                            raise ValueError()
                        path.pop()
                    else:
                        path.append(component)
                if not path or path[-1] != name:
                    raise ValueError()
                if current != root:
                    os.close(current)
                current, walked, remaining = root, [], path
                continue
            if not rest:
                return read_fd_and_close(fd)
            if current != root:
                os.close(current)
            current = fd
            walked.append(part)
            remaining = rest
        raise ValueError()
    finally:
        if current != root:
            os.close(current)
        os.close(root)


def read_render_designated(path):
    path = Path(path)
    if path.parent != Path('/etc/secrets') or not path.is_absolute():
        raise ValueError()
    return _read_beneath('/etc/secrets', path.name)


def launch(*, enabled=False, policy_path=None, secret_file=None, port='8000', diagnostic=None,
           render_projected_secret=False, repository_read=False):
    """Returns a sanitized exit code; never passes parent environment to child."""
    read_fd = write_fd = None
    child = None
    previous_signals = {}
    stopping = False
    phase = 'port_invalid'
    success = False
    try:
        if type(port) is not str or not re.fullmatch(r'[0-9]{1,5}',port) or not 1 <= int(port) <= 65535:
            return 1
        command = [sys.executable,'-B','-m','analyst.operational.identity_server']
        app_type = IdentityAdmin
        if repository_read is True:
            from analyst.operational.repository_read import RepositoryReadAdmin
            app_type = RepositoryReadAdmin
            command += ['--repository-read']
        if enabled is True:
            # Fail before secret access/spawn if host's public configuration is bad.
            phase = 'public_policy_invalid'
            policy = public_json(policy_path)
            if type(policy) is not dict or policy.keys() != {
                    'audience','account_login','account_id','public_key_hex','capability_kind'}:
                return 1
            key = policy['public_key_hex']
            if type(key) is not str or not re.fullmatch('[0-9a-f]{64}',key):
                return 1
            check = app_type(enabled=True,trust=Trust(policy['audience'],
                policy['account_login'],policy['account_id'],bytes.fromhex(key)),
                capability_kind=policy['capability_kind'],authorization_header=lambda:None)
            if not check.active:
                return 1
            phase = 'secret_file_invalid'
            value = (read_render_designated(secret_file) if render_projected_secret is True
                     else read_designated(secret_file))
            phase = 'private_pipe_failed'
            read_fd, write_fd = os.pipe()
            # <=4007 bytes, fits POSIX PIPE_BUF on this Linux host before spawn.
            if len(value) > os.fpathconf(write_fd,'PC_PIPE_BUF'):
                return 1
            if os.write(write_fd,value) != len(value):
                return 1
            os.close(write_fd)
            write_fd = None
            command += ['--enable','--host-policy',str(Path(policy_path).absolute()),
                        '--auth-fd',str(read_fd)]
        # Only PORT and a nonsecret Python switch; no inherited tokens, proxy,
        # PYTHONPATH, arbitrary loader settings or other parent env values.
        def stop(signum, frame):
            # Do not interrupt Popen before its handle is assigned, or cleanup.
            nonlocal stopping
            stopping = True
        phase = 'signal_setup_failed'
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_signals[signum] = signal.signal(signum, stop)
        phase = 'child_spawn_failed'
        child = subprocess.Popen(command,cwd=Path(__file__).resolve().parents[2],
            env={'PORT':port,'PYTHONDONTWRITEBYTECODE':'1'},close_fds=True,
            pass_fds=() if read_fd is None else (read_fd,),
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if read_fd is not None:
            os.close(read_fd)
            read_fd = None
        phase = 'child_exited'
        while not stopping:
            try:
                code = child.wait(timeout=0.25)
                success = code == 0 and not stopping
                return 0 if success else 1
            except subprocess.TimeoutExpired:
                continue
        phase = 'host_stopped'
        return 1
    except OSError as error:
        if phase == 'secret_file_invalid':
            phase = {errno.ELOOP:'secret_file_symlink',errno.ENOENT:'secret_file_missing',
                     errno.EACCES:'secret_file_denied'}.get(error.errno,'secret_file_unavailable')
        return 1
    except Exception:
        return 1
    finally:
        if child is not None:
            try:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)
            except Exception:
                pass  # Never emit process/exception data.
        for signum, handler in previous_signals.items():
            signal.signal(signum, handler)
        for fd in (read_fd,write_fd):
            if fd is not None:
                os.close(fd)
        if not success and diagnostic is not None:
            # Only fixed local labels: no exception, credential, policy or path.
            diagnostic(phase)


def main(argv=None):
    parser = Parser(description=__doc__)
    parser.add_argument('--enable',action='store_true')
    parser.add_argument('--host-policy')
    parser.add_argument('--secret-file')
    parser.add_argument('--repository-read',action='store_true')
    parser.add_argument('--render-projected-secret',action='store_true',
                        help='Explicit host opt-in to confined /etc/secrets projection links')
    reasons = []
    try:
        args = parser.parse_args(argv)
        code = launch(enabled=args.enable,policy_path=args.host_policy,
                      secret_file=args.secret_file,port=os.environ.get('PORT','8000'),
                      diagnostic=reasons.append,render_projected_secret=args.render_projected_secret,
                      repository_read=args.repository_read)
    except Exception:
        code = 1
    if code:
        print(json.dumps({'status':'launcher_failed','reason':reasons[-1] if reasons else 'invalid_arguments'}))
    return code


if __name__ == '__main__':
    raise SystemExit(main())

