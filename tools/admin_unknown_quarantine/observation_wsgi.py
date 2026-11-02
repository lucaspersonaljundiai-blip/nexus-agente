"""LOCAL future deployment entrypoint. Import constructs only; no network/DB.

Use the original singleton, not a second apparently-stopped supervisor.
Requires explicit future deployment approval; no operational actions on import.
"""
from pathlib import Path
from nexus_adaptacao import operator_supervisor_wsgi as original
from host_observation import compose_existing_host_observer

application=compose_existing_host_observer(application=original.application,
    env=original.application._env,source_root=Path(original.__file__).resolve().parents[2])
