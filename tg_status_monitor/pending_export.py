from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .db import CheckJobRecord, StatusDatabase
from .exporter import EXPORT_DIR, THAI_TZ

DEFAULT_PENDING_EXPORT_PATH = Path("exports/latest_pending_users.csv")


@dataclass(frozen=True)
class PendingExportResult:
    latest_path: Path
    timestamp_path: Path
    count: int


def pending_usernames_for_job(db: StatusDatabase, job: CheckJobRecord) -> list[str]:
    completed = db.completed_usernames_for_job(job.id)
    return [username for username in job.input_usernames if username not in completed]


def export_pending_usernames(
    db: StatusDatabase,
    job: CheckJobRecord,
    latest_path: str | Path = DEFAULT_PENDING_EXPORT_PATH,
) -> PendingExportResult:
    pending = pending_usernames_for_job(db, job)
    latest = Path(latest_path)
    timestamp_path = timestamped_pending_export_path(len(pending), EXPORT_DIR)
    for target in [latest, timestamp_path]:
        write_pending_csv(pending, target)
    return PendingExportResult(
        latest_path=latest,
        timestamp_path=timestamp_path,
        count=len(pending),
    )


def write_pending_csv(usernames: list[str], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["序号", "用户名"])
        writer.writeheader()
        for index, username in enumerate(usernames, start=1):
            writer.writerow({"序号": index, "用户名": username})


def timestamped_pending_export_path(count: int, directory: str | Path = EXPORT_DIR) -> Path:
    now = datetime.now(THAI_TZ)
    period = "上午" if now.hour < 12 else "下午"
    hour = now.hour % 12 or 12
    filename = (
        f"{now.year}年{now.month}月{now.day}日"
        f"{period}{hour}点{now.minute}分-未完成用户名-{count}.csv"
    )
    return Path(directory) / filename
