"""Read-only bridge from LINK issue discovery to worker task identities.

Does not grant leases, authenticate workers, or execute tasks.
"""
from dataclasses import dataclass
import re
from task_queue import Task, eligible

_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MAX_TASK_ID_LENGTH = 160  # Matches the WorkerEvent/Lease identifier contract.

@dataclass(frozen=True)
class TaskOffer:
    task_id: str
    issue_number: int
    priority: str
    title: str

def scoped_task_id(repository: str, issue_number: int) -> str:
    if not isinstance(repository, str) or not _REPO.fullmatch(repository):
        raise ValueError("invalid_repository")
    if type(issue_number) is not int or issue_number <= 0:
        raise ValueError("invalid_issue_number")
    task_id = f"github:{repository}:{issue_number}"
    if len(task_id) > _MAX_TASK_ID_LENGTH:
        raise ValueError("task_id_too_long")
    return task_id

def select_offers(repository: str, tasks: list[Task],
                  completed: set[int], capabilities: set[str]) -> list[TaskOffer]:
    """Offers are proposals only; never imply a task was claimed."""
    selected = eligible(tasks, completed, capabilities)
    return [TaskOffer(scoped_task_id(repository, task.issue), task.issue,
                      task.priority, task.title) for task in selected]
