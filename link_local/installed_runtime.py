"""Fixed-profile entry point for the reviewed Windows scheduled installation.

This pins local configuration; it is not an OS sandbox or real-agent identity
proof. Use -E -s at interpreter startup so inherited Python variables and user
site-packages cannot redirect module discovery before this code is loaded.
"""
import argparse
import os
from pathlib import Path
import runpy
import sys
from collections.abc import MutableMapping

COMPONENTS = {
    'server': 'link_local.server',
    'health': 'link_local.heartbeat',
    'probe': 'link_local.probe',
}


def configure(root: Path, environment: MutableMapping[str, str] | None = None) -> None:
    """Pin this process to one installation; never print or copy inherited keys.

    This helper is also tested on Linux using only temporary directories.
    Calling it does not create files, open a database or contact a service.
    """
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Installation root must be a directory')
    env = os.environ if environment is None else environment
    for name in list(env):
        if name.upper().startswith(('LINK_', 'PYTHON')):
            del env[name]
    env.update(LINK_DATA_DIR=str(root), LINK_DB=str(root / 'messages.sqlite3'),
               LINK_KEYS_FILE=str(root / 'agent_keys.json'), LINK_PORT='8765')


def installation_root() -> Path:
    """Refuse to run an installed profile from an extracted or unrelated copy."""
    if sys.platform != 'win32':
        raise RuntimeError('Installed LINK runtime requires Windows')
    local = os.environ.get('LOCALAPPDATA')
    if not local or not Path(local).is_absolute():
        raise RuntimeError('Windows installation location unavailable')
    expected = (Path(local) / 'NEXUS' / 'Link').resolve(strict=True)
    actual = Path(__file__).resolve().parents[1]
    if actual != expected:
        raise RuntimeError('Runtime is not in the expected Windows installation')
    if (not sys.flags.ignore_environment or not sys.flags.no_user_site
            or Path(sys.executable).resolve() !=
            (expected / '.venv' / 'Scripts' / 'python.exe').resolve(strict=True)):
        raise RuntimeError('Expected isolated virtual-environment interpreter required')
    return expected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Run one fixed local LINK component')
    parser.add_argument('component', choices=tuple(COMPONENTS))
    args = parser.parse_args(argv)
    try:
        root = installation_root()
        configure(root)
    except (OSError, ValueError, RuntimeError):
        # Avoid spilling user paths, key contents or inherited environment values.
        print('LINK installed runtime refused: installation/interpreter not verified', file=sys.stderr)
        return 2
    sys.argv = [COMPONENTS[args.component]]
    runpy.run_module(COMPONENTS[args.component], run_name='__main__')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
