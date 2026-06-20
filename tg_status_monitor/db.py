from __future__ import annotations

import sqlite3
import time
import logging
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from .api_profiles import init_api_profiles

SQLITE_BUSY_TIMEOUT_MS = 30000
SQLITE_LOCK_RETRIES = 5
SQLITE_LOCK_RETRY_DELAY = 0.5
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StatusRecord:
    username: str
    display_name: str
    status: str
    checked_at: datetime
    last_seen_at: Optional[datetime]
    detail: str
    error: str = ""
    api_profile_id: Optional[int] = None
    api_label: str = ""
    job_id: str = ""


@dataclass(frozen=True)
class CheckJobRecord:
    id: str
    started_at: datetime
    ended_at: Optional[datetime]
    status: str
    total_count: int
    completed_count: int
    failed_count: int
    skipped_bot_count: int
    skipped_channel_count: int
    last_username: str
    last_api_label: str
    stop_requested: bool
    stop_reason: str
    export_note: str
    input_usernames: list[str]
    process_id: int
    heartbeat_at: Optional[datetime]
    data_file_name: str = ""


class StatusDatabase:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS status_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    last_seen_at TEXT,
                    detail TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    api_profile_id INTEGER,
                    api_label TEXT NOT NULL DEFAULT '',
                    job_id TEXT NOT NULL DEFAULT ''
                )
                """
            )
            init_api_profiles(conn)
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(status_history)").fetchall()
            }
            if "display_name" not in columns:
                conn.execute(
                    "ALTER TABLE status_history "
                    "ADD COLUMN display_name TEXT NOT NULL DEFAULT ''"
                )
            if "error" not in columns:
                conn.execute(
                    "ALTER TABLE status_history ADD COLUMN error TEXT NOT NULL DEFAULT ''"
                )
            if "api_profile_id" not in columns:
                conn.execute("ALTER TABLE status_history ADD COLUMN api_profile_id INTEGER")
            if "api_label" not in columns:
                conn.execute(
                    "ALTER TABLE status_history ADD COLUMN api_label TEXT NOT NULL DEFAULT ''"
                )
            if "job_id" not in columns:
                conn.execute(
                    "ALTER TABLE status_history ADD COLUMN job_id TEXT NOT NULL DEFAULT ''"
                )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_status_history_username_checked
                ON status_history(username, checked_at DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_status_history_job_id
                ON status_history(job_id)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS check_jobs (
                    id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    status TEXT NOT NULL,
                    total_count INTEGER NOT NULL DEFAULT 0,
                    completed_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    skipped_bot_count INTEGER NOT NULL DEFAULT 0,
                    skipped_channel_count INTEGER NOT NULL DEFAULT 0,
                    last_username TEXT NOT NULL DEFAULT '',
                    last_api_label TEXT NOT NULL DEFAULT '',
                    stop_requested INTEGER NOT NULL DEFAULT 0,
                    stop_reason TEXT NOT NULL DEFAULT '',
                    export_note TEXT NOT NULL DEFAULT '',
                    input_usernames TEXT NOT NULL DEFAULT '[]',
                    data_file_name TEXT NOT NULL DEFAULT ''
                )
                """
            )
            job_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(check_jobs)").fetchall()
            }
            if "input_usernames" not in job_columns:
                conn.execute(
                    "ALTER TABLE check_jobs ADD COLUMN input_usernames TEXT NOT NULL DEFAULT '[]'"
                )
            if "process_id" not in job_columns:
                conn.execute(
                    "ALTER TABLE check_jobs ADD COLUMN process_id INTEGER NOT NULL DEFAULT 0"
                )
            if "heartbeat_at" not in job_columns:
                conn.execute("ALTER TABLE check_jobs ADD COLUMN heartbeat_at TEXT")
            if "data_file_name" not in job_columns:
                conn.execute(
                    "ALTER TABLE check_jobs ADD COLUMN data_file_name TEXT NOT NULL DEFAULT ''"
                )

    def insert_many(self, records: list[StatusRecord], job_id: str | None = None) -> None:
        if not records:
            return
        def write() -> None:
            with self.connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO status_history
                        (username, display_name, status, checked_at, last_seen_at,
                         detail, error, api_profile_id, api_label, job_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            record.username,
                            record.display_name,
                            record.status,
                            _to_iso(record.checked_at),
                            _to_iso(record.last_seen_at),
                            record.detail,
                            record.error,
                            record.api_profile_id,
                            record.api_label,
                            job_id if job_id is not None else record.job_id,
                        )
                        for record in records
                    ],
                )

        retry_sqlite_locked(write)

    def latest(self) -> list[StatusRecord]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT h.username, h.display_name, h.status, h.checked_at,
                       h.last_seen_at, h.detail, h.error, h.api_profile_id,
                       h.api_label, h.job_id
                FROM status_history h
                JOIN (
                    SELECT username, MAX(checked_at) AS checked_at
                    FROM status_history
                    GROUP BY username
                ) latest
                  ON latest.username = h.username
                 AND latest.checked_at = h.checked_at
                ORDER BY h.username
                """
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def history(self) -> list[StatusRecord]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT username, display_name, status, checked_at, last_seen_at,
                       detail, error, api_profile_id, api_label, job_id
                FROM status_history
                ORDER BY checked_at DESC, username
                """
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def latest_current_batch(self) -> list[StatusRecord]:
        job = self.latest_data_job()
        if job is not None:
            records = self.records_for_job(job)
            if records:
                return records
        return self.latest()

    def latest_data_job(self) -> CheckJobRecord | None:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM check_jobs
                ORDER BY started_at DESC
                """
            ).fetchall()
        for row in rows:
            job = _row_to_job(row)
            if self.records_for_job(job):
                return job
        return None

    def records_for_job(self, job: CheckJobRecord) -> list[StatusRecord]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT username, display_name, status, checked_at, last_seen_at,
                       detail, error, api_profile_id, api_label, job_id
                FROM status_history
                WHERE job_id = ?
                ORDER BY checked_at, username
                """,
                (job.id,),
            ).fetchall()
            if rows:
                return [_row_to_record(row) for row in rows]
            rows = conn.execute(
                """
                SELECT username, display_name, status, checked_at, last_seen_at,
                       detail, error, api_profile_id, api_label, job_id
                FROM status_history
                WHERE checked_at >= ?
                  AND (? IS NULL OR checked_at <= ?)
                ORDER BY checked_at, username
                """,
                (_to_iso(job.started_at), _to_iso(job.ended_at), _to_iso(job.ended_at)),
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def records_for_job_id(self, job_id: str) -> list[StatusRecord]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT username, display_name, status, checked_at, last_seen_at,
                       detail, error, api_profile_id, api_label, job_id
                FROM status_history
                WHERE job_id = ?
                ORDER BY checked_at, username
                """,
                (job_id,),
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def create_check_job(
        self,
        job_id: str,
        total_count: int,
        status: str = "running",
        started_at: datetime | None = None,
        input_usernames: list[str] | None = None,
        process_id: int = 0,
        data_file_name: str = "",
    ) -> None:
        started = started_at or now_utc()
        usernames_json = json.dumps(input_usernames or [], ensure_ascii=False)
        def write() -> None:
            with self.connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO check_jobs
                        (id, started_at, status, total_count, input_usernames,
                         process_id, heartbeat_at, data_file_name)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        _to_iso(started),
                        status,
                        total_count,
                        usernames_json,
                        process_id,
                        _to_iso(now_utc()),
                        data_file_name,
                    ),
                )

        retry_sqlite_locked(write)

    def update_check_job(self, job_id: str, **fields: object) -> None:
        if not fields:
            return
        allowed = {
            "ended_at",
            "status",
            "total_count",
            "completed_count",
            "failed_count",
            "skipped_bot_count",
            "skipped_channel_count",
            "last_username",
            "last_api_label",
            "stop_requested",
            "stop_reason",
            "export_note",
            "input_usernames",
            "process_id",
            "heartbeat_at",
            "data_file_name",
        }
        values: dict[str, object] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "ended_at" and isinstance(value, datetime):
                value = _to_iso(value)
            if key == "stop_requested":
                value = 1 if value else 0
            if key == "input_usernames" and isinstance(value, list):
                value = json.dumps(value, ensure_ascii=False)
            if key == "heartbeat_at" and isinstance(value, datetime):
                value = _to_iso(value)
            values[key] = value
        if not values:
            return
        assignments = ", ".join(f"{key} = ?" for key in values)
        def write() -> None:
            with self.connect() as conn:
                conn.execute(
                    f"UPDATE check_jobs SET {assignments} WHERE id = ?",
                    list(values.values()) + [job_id],
                )

        retry_sqlite_locked(write)

    def latest_check_job(self) -> CheckJobRecord | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM check_jobs
                ORDER BY started_at DESC
                LIMIT 1
                """
            ).fetchone()
        return _row_to_job(row) if row else None

    def get_check_job(self, job_id: str) -> CheckJobRecord | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM check_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        return _row_to_job(row) if row else None

    def latest_running_check_job(self) -> CheckJobRecord | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM check_jobs
                WHERE status = 'running'
                ORDER BY started_at DESC
                LIMIT 1
                """
            ).fetchone()
        return _row_to_job(row) if row else None

    def check_job_stop_requested(self, job_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT stop_requested FROM check_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        return bool(row and row["stop_requested"])

    def completed_usernames_for_job(self, job_id: str) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT username FROM status_history WHERE job_id = ?",
                (job_id,),
            ).fetchall()
        return {str(row["username"]) for row in rows}

    def latest_resumable_job(self, input_usernames: list[str]) -> CheckJobRecord | None:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM check_jobs
                WHERE status IN ('paused_no_api', 'stopped', 'failed', 'exception_paused')
                ORDER BY started_at DESC
                """
            ).fetchall()
        for row in rows:
            job = _row_to_job(row)
            if job.input_usernames == input_usernames:
                completed = self.completed_usernames_for_job(job.id)
                if len(completed) < len(input_usernames):
                    return job
            if not job.input_usernames and job.total_count == len(input_usernames):
                completed = self.completed_usernames_for_job(job.id)
                if completed.issubset(set(input_usernames)) and len(completed) < len(input_usernames):
                    self.update_check_job(job.id, input_usernames=input_usernames)
                    return CheckJobRecord(
                        id=job.id,
                        started_at=job.started_at,
                        ended_at=job.ended_at,
                        status=job.status,
                        total_count=job.total_count,
                        completed_count=job.completed_count,
                        failed_count=job.failed_count,
                        skipped_bot_count=job.skipped_bot_count,
                        skipped_channel_count=job.skipped_channel_count,
                        last_username=job.last_username,
                        last_api_label=job.last_api_label,
                        stop_requested=job.stop_requested,
                        stop_reason=job.stop_reason,
                        export_note=job.export_note,
                        input_usernames=input_usernames,
                        process_id=job.process_id,
                        heartbeat_at=job.heartbeat_at,
                        data_file_name=job.data_file_name,
                    )
        return None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def retry_sqlite_locked(action) -> object:
    for attempt in range(1, SQLITE_LOCK_RETRIES + 1):
        try:
            return action()
        except sqlite3.OperationalError as exc:
            if "database is locked" not in str(exc).lower() or attempt >= SQLITE_LOCK_RETRIES:
                raise
            logger.warning("SQLite 被占用，正在重试 %s/%s", attempt, SQLITE_LOCK_RETRIES)
            time.sleep(SQLITE_LOCK_RETRY_DELAY)
    return None


def _to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def _from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _row_to_record(row: sqlite3.Row) -> StatusRecord:
    return StatusRecord(
        username=row["username"],
        display_name=row["display_name"],
        status=row["status"],
        checked_at=_from_iso(row["checked_at"]) or now_utc(),
        last_seen_at=_from_iso(row["last_seen_at"]),
        detail=row["detail"],
        error=row["error"],
        api_profile_id=row["api_profile_id"],
        api_label=row["api_label"],
        job_id=row["job_id"] if "job_id" in row.keys() else "",
    )


def _row_to_job(row: sqlite3.Row) -> CheckJobRecord:
    input_usernames: list[str] = []
    if "input_usernames" in row.keys():
        try:
            parsed = json.loads(row["input_usernames"] or "[]")
            if isinstance(parsed, list):
                input_usernames = [str(item) for item in parsed]
        except json.JSONDecodeError:
            input_usernames = []
    return CheckJobRecord(
        id=row["id"],
        started_at=_from_iso(row["started_at"]) or now_utc(),
        ended_at=_from_iso(row["ended_at"]),
        status=row["status"],
        total_count=row["total_count"],
        completed_count=row["completed_count"],
        failed_count=row["failed_count"],
        skipped_bot_count=row["skipped_bot_count"],
        skipped_channel_count=row["skipped_channel_count"],
        last_username=row["last_username"],
        last_api_label=row["last_api_label"],
        stop_requested=bool(row["stop_requested"]),
        stop_reason=row["stop_reason"],
        export_note=row["export_note"],
        input_usernames=input_usernames,
        process_id=row["process_id"] if "process_id" in row.keys() else 0,
        heartbeat_at=_from_iso(row["heartbeat_at"]) if "heartbeat_at" in row.keys() else None,
        data_file_name=row["data_file_name"] if "data_file_name" in row.keys() else "",
    )
