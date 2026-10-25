"""LINK task selection: isolated, read-only, no network or side effects."""
from dataclasses import dataclass
from typing import Iterable

PRIORITIES = {'P0': 0, 'P1': 1, 'P2': 2, 'P3': 3}

@dataclass(frozen=True)
class Task:
    issue: int
    title: str
    priority: str
    state: str = 'ready'
    dependencies: tuple[int, ...] = ()
    capabilities: tuple[str, ...] = ()


def eligible(tasks: Iterable[Task], completed: set[int], capabilities: set[str]) -> list[Task]:
    """Return executable tasks sorted by priority and stable issue ID.

    Unknown priorities are lowest; blocked or unfulfilled work is excluded.
    """
    result = [t for t in tasks if t.state == 'ready'
              and set(t.dependencies).issubset(completed)
              and set(t.capabilities).issubset(capabilities)]
    return sorted(result, key=lambda t: (PRIORITIES.get(t.priority.upper(), 99), t.issue))


def dry_run(tasks: Iterable[Task], completed: set[int], capabilities: set[str]) -> list[dict]:
    """Produce suggestions only; never claim or execute an issue."""
    return [{'issue': t.issue, 'priority': t.priority, 'title': t.title}
            for t in eligible(tasks, completed, capabilities)]
