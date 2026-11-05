"""Explicitly isolate test subprocesses from an operator's LINK installation.

This helper is for synthetic smoke tests only. Never use it to configure a real
executor or identify a ChatGPT conversation.
"""
import os
from pathlib import Path
from typing import Mapping


def isolated_environment(data_dir: Path, source_root: Path, port: int, *,
                         inherited: Mapping[str, str] | None = None) -> dict[str, str]:
    """Keep essential OS environment, but replace all LINK/Python test inputs.

    LINK_DB and LINK_KEYS_FILE override LINK_DATA_DIR in the broker. Overriding
    DATA_DIR alone therefore does not isolate an inherited production database.
    Case-insensitive filtering also covers Windows environment names.
    """
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('A valid test port is required')
    data_dir, source_root = Path(data_dir).resolve(), Path(source_root).resolve()
    if not data_dir.is_dir() or not source_root.is_dir() or data_dir == source_root:
        raise ValueError('Separate existing test-data and source directories are required')
    parent = os.environ if inherited is None else inherited
    env = {key: value for key, value in parent.items()
           if isinstance(key, str) and isinstance(value, str)
           and not key.upper().startswith(('LINK_', 'PYTHON'))
           and key.upper() != 'TEST_TOKENS'}
    env.update(LINK_DATA_DIR=str(data_dir),
               LINK_DB=str(data_dir / 'messages.sqlite3'),
               LINK_KEYS_FILE=str(data_dir / 'agent_keys.json'),
               LINK_PORT=str(port), PYTHONPATH=str(source_root),
               PYTHONNOUSERSITE='1', PYTHONIOENCODING='utf-8', PYTHONUTF8='1',
               PYTHONUNBUFFERED='1')
    return env
