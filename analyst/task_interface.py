"""Offline identity and pure event preparation for #113; no active runtime.

Base contract: PR111 e7987e2dc16cf9b8d263be44bf40ee474d703587.
The local checkout is partial. This module neither claims tasks nor authenticates
senders, delivers messages, acknowledges processing, or schedules contact.
Prepared events still require LINK's authenticated transport and apply_event
with a real transactional ledger. The identity file is instructions, not a grant.
"""
from dataclasses import dataclass
import json
from pathlib import Path

from link.worker_contract import ContractError, Lease, WorkerEvent


SUPPORTED_ACTIVITIES = frozenset({"prepare_specification", "review_evidence",
                                  "diagnose_offline", "propose_priorities"})


@dataclass(frozen=True)
class AnalystProfile:
    agent_id: str
    instruction_version: str
    allowed_activities: tuple[str, ...]
    automation_active: bool = False

    def __post_init__(self):
        if self.automation_active is not False:
            raise ContractError("analyst_activation_not_supported")
        if (self.agent_id != "analyst-operational" or
                self.instruction_version != "1.0.0" or
                type(self.allowed_activities) is not tuple or
                not self.allowed_activities or
                any(type(item) is not str or item not in SUPPORTED_ACTIVITIES
                    for item in self.allowed_activities)):
            raise ContractError("invalid_analyst_profile")


def load_profile() -> AnalystProfile:
    """Read bundled versioned instructions, rejecting activation or drift."""
    data = json.loads(Path(__file__).with_name("identity.v1.json").read_text("utf-8"))
    if (type(data.get("schema_version")) is not int or
            data["schema_version"] != 1 or
            data.get("instruction_version") != "1.0.0" or
            data.get("agent_id") != "analyst-operational" or
            data.get("automation_active") is not False):
        raise ContractError("invalid_analyst_profile")
    return AnalystProfile(data["agent_id"], data["instruction_version"],
                          tuple(data["allowed_activities"]))


@dataclass(frozen=True)
class AnalystTask:
    """Delegated activity description; no queue row and no claim authority."""
    task_id: str
    activity: str
    instruction_version: str


def prepare_event(profile: AnalystProfile, task: AnalystTask, lease: Lease, *,
                  verified_agent_id: str, authorized_task_ids: frozenset[str],
                  event_id: str, timestamp: int, status: str) -> WorkerEvent:
    """Prepare an envelope only; caller supplies an EXISTING coordinator lease.

    verified_agent_id and scope come from an independently verified boundary,
    never a request body. These comparisons do not authenticate that boundary.
    Receiver retains expiry/transition checks and durable deduplication. Preserve
    event_id when retrying this same event; this helper does not allocate IDs.
    Heartbeat preparation preserves lease_until; renewal remains LINK-owned.
    """
    if profile.automation_active is not False:
        raise ContractError("analyst_activation_not_supported")
    if (profile.agent_id != "analyst-operational" or
            verified_agent_id != profile.agent_id or lease.agent_id != profile.agent_id):
        raise ContractError("analyst_identity_mismatch")
    if (task.task_id != lease.task_id or task.task_id not in authorized_task_ids or
            task.activity not in profile.allowed_activities):
        raise ContractError("analyst_scope_denied")
    if task.instruction_version != profile.instruction_version:
        raise ContractError("analyst_version_mismatch")
    return WorkerEvent(task.task_id, profile.agent_id, event_id, lease.lease_until,
                       lease.attempt, timestamp, status)
