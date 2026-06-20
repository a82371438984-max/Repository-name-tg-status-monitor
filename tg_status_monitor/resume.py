from __future__ import annotations

import uuid
from dataclasses import dataclass

from .db import CheckJobRecord, StatusDatabase


RESUMABLE_STATUSES = {"paused_no_api", "stopped", "failed", "exception_paused"}


@dataclass(frozen=True)
class ResumePlan:
    job_id: str
    input_usernames: list[str]
    pending_usernames: list[str]
    completed_usernames: set[str]
    previous_job: CheckJobRecord | None = None

    @property
    def is_resume(self) -> bool:
        return self.previous_job is not None

    @property
    def completed_count(self) -> int:
        return len(self.completed_usernames)

    @property
    def total_count(self) -> int:
        return len(self.input_usernames)


def build_resume_plan(db: StatusDatabase, usernames: list[str]) -> ResumePlan:
    input_usernames = list(usernames)
    previous = db.latest_resumable_job(input_usernames)
    if previous is None:
        return ResumePlan(
            job_id=uuid.uuid4().hex,
            input_usernames=input_usernames,
            pending_usernames=input_usernames,
            completed_usernames=set(),
        )
    completed = db.completed_usernames_for_job(previous.id)
    pending = [username for username in input_usernames if username not in completed]
    return ResumePlan(
        job_id=previous.id,
        input_usernames=input_usernames,
        pending_usernames=pending,
        completed_usernames=completed,
        previous_job=previous,
    )
