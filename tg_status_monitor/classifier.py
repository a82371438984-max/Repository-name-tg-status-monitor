from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from telethon.tl.types import (
    UserStatusEmpty,
    UserStatusLastMonth,
    UserStatusLastWeek,
    UserStatusOffline,
    UserStatusOnline,
    UserStatusRecently,
)


@dataclass(frozen=True)
class ClassifiedStatus:
    status: str
    last_seen_at: Optional[datetime]
    detail: str


def classify_status(status: object) -> ClassifiedStatus:
    if isinstance(status, UserStatusOnline):
        return ClassifiedStatus("online", None, "currently online")

    if isinstance(status, UserStatusOffline):
        return ClassifiedStatus("offline", _as_utc(status.was_online), "offline")

    if isinstance(status, UserStatusRecently):
        return ClassifiedStatus("recently", None, "last seen recently")

    if isinstance(status, UserStatusLastWeek):
        return ClassifiedStatus("last_week", None, "last seen within a week")

    if isinstance(status, UserStatusLastMonth):
        return ClassifiedStatus("last_month", None, "long time ago")

    if isinstance(status, UserStatusEmpty):
        return ClassifiedStatus("hidden", None, "status hidden")

    if status is None:
        return ClassifiedStatus("last_month", None, "status unavailable")

    return ClassifiedStatus("unknown", None, type(status).__name__)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
