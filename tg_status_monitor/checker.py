from __future__ import annotations

import asyncio
import csv
import logging
from pathlib import Path
from time import monotonic
from typing import Callable

from telethon.errors import FloodWaitError

from .api_profiles import ApiProfile, ApiProfileStore
from .db import StatusDatabase, StatusRecord, now_utc
from .exporter import (
    BOT_USERNAME_DESCRIPTION,
    BOT_USERNAME_ERROR,
    display_category,
    format_thai_time,
)
from .stats import print_summary

logger = logging.getLogger(__name__)
MAX_QUERY_RETRIES = 2


def load_usernames(csv_path: str | Path) -> list[str]:
    path = Path(csv_path)
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        if "username" not in fieldnames:
            raise ValueError(
                f"{path} must contain a 'username' column. "
                "Run 'python -m tg_status_monitor init' to create an example."
            )
        raw_names = [row.get("username", "") for row in reader]

    usernames: list[str] = []
    seen: set[str] = set()
    for raw_name in raw_names:
        username = normalize_username(raw_name)
        if username and username not in seen:
            usernames.append(username)
            seen.add(username)
    return usernames


def normalize_username(raw_name: str) -> str:
    username = raw_name.strip()
    if not username:
        return ""
    return username if username.startswith("@") else f"@{username}"


def is_bot_username(username: str) -> bool:
    clean = username.strip().lstrip("@").lower()
    if not clean:
        return False
    return clean.endswith("_bot") or clean.endswith("bot")


def make_bot_record(username: str) -> StatusRecord:
    return StatusRecord(
        username=normalize_username(username),
        display_name="",
        status="bot_username",
        checked_at=now_utc(),
        last_seen_at=None,
        detail=BOT_USERNAME_DESCRIPTION,
        error=BOT_USERNAME_ERROR,
    )


async def check_once(
    usernames: list[str],
    db: StatusDatabase,
    session: str,
    api_id: int,
    api_hash: str,
    phone: str | None = None,
    delay: float = 0.5,
    progress: Callable[[str, int, int, str, StatusRecord | None], None] | None = None,
    api_profiles: list[ApiProfile] | None = None,
    profile_store: ApiProfileStore | None = None,
    stop_requested: Callable[[], bool] | None = None,
    api_min_interval: float = 3.0,
    job_id: str = "",
) -> list[StatusRecord]:
    from .telegram_client import TelegramStatusClient

    records: list[StatusRecord] = []
    inserted_immediately = False
    logger.info("单次检查开始，共 %s 个用户名", len(usernames))
    logger.info("starting check count=%s session=%s", len(usernames), session)
    if api_profiles:
        records = await check_once_with_profiles(
            usernames,
            db,
            api_profiles,
            profile_store or ApiProfileStore(db.path),
            delay,
            progress,
            stop_requested,
            api_min_interval,
            job_id,
        )
        if stop_requested and stop_requested():
            logger.info("单次检查已终止，已完成 %s/%s", len(records), len(usernames))
        else:
            logger.info("检查正常完成，共保存 %s 条记录", len(records))
        logger.info("finished check saved=%s", len(records))
        return records

    total = len(usernames)
    client_context: TelegramStatusClient | None = None
    try:
        for index, username in enumerate(usernames, start=1):
            if stop_requested and stop_requested():
                logger.info("单次检查已终止，已完成 %s/%s", len(records), total)
                break
            if progress:
                progress("before", index, total, username, None)
            if is_bot_username(username):
                record = make_bot_record(username)
                records.append(record)
                if job_id:
                    db.insert_many([record], job_id)
                    inserted_immediately = True
                    update_job_progress(db, job_id)
                logger.info(
                    "用户名=%s 状态分类=无效用户名 原始状态=机器人账号 备注=机器人用户名",
                    record.username,
                )
                if progress:
                    progress("after", index, total, record.username, record)
                continue
            if client_context is None:
                client_context = TelegramStatusClient(session, api_id, api_hash, phone)
                await client_context.__aenter__()
            client = client_context
            if progress:
                progress("api", index, total, ".env 默认账号", None)
            logger.info("正在检查：%s，使用账号=.env 默认账号", username)
            result = await client.lookup_status(username)
            checked_at = now_utc()
            record = StatusRecord(
                username=result.username,
                display_name=result.display_name,
                status=result.classified.status,
                checked_at=checked_at,
                last_seen_at=result.classified.last_seen_at,
                detail=result.classified.detail,
                error=result.error,
            )
            records.append(record)
            if job_id:
                db.insert_many([record], job_id)
                inserted_immediately = True
                update_job_progress(db, job_id)
            if record.status == "channel_username":
                logger.info(
                    "用户名=%s 状态分类=频道用户名 说明=频道用户名，已经跳过",
                    record.username,
                )
            if progress:
                progress("after", index, total, result.username, record)
            if delay > 0:
                await sleep_with_stop(delay, stop_requested)
    finally:
        if client_context is not None:
            await client_context.__aexit__(None, None, None)
    if not inserted_immediately:
        db.insert_many(records, job_id)
    if stop_requested and stop_requested():
        logger.info("单次检查已终止，已完成 %s/%s", len(records), total)
    else:
        logger.info("检查正常完成，共保存 %s 条记录", len(records))
    logger.info("finished check saved=%s", len(records))
    return records


async def check_once_with_profiles(
    usernames: list[str],
    db: StatusDatabase,
    profiles: list[ApiProfile],
    profile_store: ApiProfileStore,
    delay: float = 0.5,
    progress: Callable[[str, int, int, str, StatusRecord | None], None] | None = None,
    stop_requested: Callable[[], bool] | None = None,
    api_min_interval: float = 3.0,
    job_id: str = "",
) -> list[StatusRecord]:
    from .telegram_client import TelegramStatusClient

    records: list[StatusRecord] = []
    inserted_immediately = False
    total = len(usernames)
    pool = ApiRoundRobinPool(list(profiles), min_interval=api_min_interval)
    logger.info("本次可用 API 数量：%s", pool.count)
    if pool.count == 0 and any(not is_bot_username(username) for username in usernames):
        raise RuntimeError("所有 API 账号不可用或处于冷却中")

    for index, username in enumerate(usernames, start=1):
        if stop_requested and stop_requested():
            logger.info("单次检查已终止，已完成 %s/%s", len(records), total)
            break
        if progress:
            progress("before", index, total, username, None)
        if is_bot_username(username):
            record = make_bot_record(username)
            records.append(record)
            if job_id:
                db.insert_many([record], job_id)
                inserted_immediately = True
                update_job_progress(db, job_id)
            logger.info(
                "用户名=%s 状态分类=无效用户名 原始状态=机器人账号 备注=机器人用户名",
                record.username,
            )
            if progress:
                progress("after", index, total, record.username, record)
            continue

        if pool.count == 0:
            logger.error("当前无可用 API 账号，停止本次检查")
            break
        record = await lookup_with_profile_pool(
            username,
            pool,
            profile_store,
            progress,
            index,
            total,
            stop_requested,
        )
        if record is None:
            logger.info("单次检查已终止，已完成 %s/%s", len(records), total)
            break
        if record.error == "当前无可用 API 账号":
            logger.error("当前无可用 API 账号，停止本次检查")
            break
        records.append(record)
        if job_id:
            db.insert_many([record], job_id)
            inserted_immediately = True
            update_job_progress(db, job_id)
        if progress:
            progress("after", index, total, record.username, record)
        if delay > 0:
            await sleep_with_stop(delay, stop_requested)

    if not inserted_immediately:
        db.insert_many(records, job_id)
    return records


def update_job_progress(db: StatusDatabase, job_id: str) -> None:
    records = db.records_for_job_id(job_id)
    if not records:
        return
    db.update_check_job(
        job_id,
        completed_count=len(records),
        failed_count=sum(1 for record in records if is_query_failure_record(record)),
        skipped_bot_count=sum(1 for record in records if record.status == "bot_username"),
        skipped_channel_count=sum(1 for record in records if record.status == "channel_username"),
        last_username=records[-1].username,
        last_api_label=records[-1].api_label,
    )


async def lookup_with_profile_pool(
    username: str,
    pool: "ApiRoundRobinPool",
    profile_store: ApiProfileStore,
    progress: Callable[[str, int, int, str, StatusRecord | None], None] | None = None,
    index: int = 0,
    total: int = 0,
    stop_requested: Callable[[], bool] | None = None,
) -> StatusRecord | None:
    from .telegram_client import TelegramStatusClient

    retries = 0
    last_failed_profile_id: int | None = None
    last_failed_label = ""
    last_failed_reason = ""
    last_failed_record: StatusRecord | None = None
    while pool.count > 0:
        if stop_requested and stop_requested():
            return None
        profile = pool.next_profile()
        if profile is None:
            break
        if last_failed_profile_id is not None and profile.id == last_failed_profile_id and pool.has_other_profile(profile.id):
            alternate = pool.next_profile()
            if alternate is not None and alternate.id != last_failed_profile_id:
                profile = alternate
        logger.info("正在检查 %s/%s：%s，使用账号=%s", index, total, username, profile.label)
        if progress:
            progress("api", index, total, profile.label, None)
        try:
            await pool.wait_for_rate_limit(profile, stop_requested)
            if stop_requested and stop_requested():
                return None
            async with TelegramStatusClient(
                profile.session_name,
                profile.api_id,
                profile.api_hash,
                profile.phone,
                profile.account_type,
                profile.string_session,
            ) as client:
                result = await client.lookup_status(username, sleep_on_flood_wait=False)
            pool.mark_query(profile)
            profile_store.mark_used(profile.id)
            record = StatusRecord(
                username=result.username,
                display_name=result.display_name,
                status=result.classified.status,
                checked_at=now_utc(),
                last_seen_at=result.classified.last_seen_at,
                detail=result.classified.detail,
                error=result.error,
                api_profile_id=profile.id,
                api_label=profile.label,
            )
            logger.info(
                "用户名=%s 状态分类=%s 使用账号=%s",
                record.username,
                display_category(record),
                profile.label,
            )
            if record.status == "channel_username":
                logger.info(
                    "用户名=%s 状态分类=频道用户名 说明=频道用户名，已经跳过",
                    record.username,
                )
            if is_query_failure_record(record):
                last_failed_profile_id = profile.id
                last_failed_label = profile.label
                last_failed_reason = record.error
                last_failed_record = record
                if retries < MAX_QUERY_RETRIES and pool.has_other_profile(profile.id):
                    retries += 1
                    logger.warning(
                        "用户名=%s 查询失败，换账号重试 %s/%s，失败账号=%s，原因=%s",
                        normalize_username(username),
                        retries,
                        MAX_QUERY_RETRIES,
                        profile.label,
                        record.error,
                    )
                    continue
                return with_retry_error(record, retries, last_failed_label, last_failed_reason)
            return record
        except FloodWaitError as exc:
            cooldown_until = profile_store.mark_flood_wait(profile.id, exc.seconds)
            pool.remove(profile)
            if progress:
                progress("api_cooldown", index, total, profile.label, None)
            logger.warning(
                "API账号=%s 触发 FloodWait，冷却到 %s",
                profile.label,
                format_thai_time(cooldown_until),
            )
            continue

    if last_failed_record is not None:
        return with_retry_error(
            last_failed_record,
            retries,
            last_failed_label,
            last_failed_reason,
        )
    return StatusRecord(
        username=normalize_username(username),
        display_name="",
        status="unknown",
        checked_at=now_utc(),
        last_seen_at=None,
        detail="当前无可用 API 账号",
        error="当前无可用 API 账号",
    )


def is_query_failure_record(record: StatusRecord) -> bool:
    return bool(record.error) and record.status == "unknown"


def with_retry_error(
    record: StatusRecord,
    retry_count: int,
    last_api_label: str,
    last_reason: str,
) -> StatusRecord:
    if not is_query_failure_record(record):
        return record
    error = (
        f"{record.error}；已重试次数={retry_count}；"
        f"最后失败账号={last_api_label or record.api_label or '-'}；"
        f"最后失败原因={last_reason or record.error}"
    )
    return StatusRecord(
        username=record.username,
        display_name=record.display_name,
        status=record.status,
        checked_at=record.checked_at,
        last_seen_at=record.last_seen_at,
        detail=record.detail,
        error=error,
        api_profile_id=record.api_profile_id,
        api_label=record.api_label,
    )


class ApiRoundRobinPool:
    def __init__(self, profiles: list[ApiProfile], min_interval: float = 3.0) -> None:
        self.profiles = list(profiles)
        self.min_interval = min_interval
        self.cursor = 0
        self.last_query_at: dict[int, float] = {}

    @property
    def count(self) -> int:
        return len(self.profiles)

    def next_profile(self) -> ApiProfile | None:
        if not self.profiles:
            return None
        if self.cursor >= len(self.profiles):
            self.cursor = 0
        profile = self.profiles[self.cursor]
        self.cursor = (self.cursor + 1) % len(self.profiles)
        return profile

    def remove(self, profile: ApiProfile) -> None:
        self.profiles = [item for item in self.profiles if item.id != profile.id]
        if self.cursor >= len(self.profiles):
            self.cursor = 0

    def has_other_profile(self, profile_id: int) -> bool:
        return any(profile.id != profile_id for profile in self.profiles)

    async def wait_for_rate_limit(
        self,
        profile: ApiProfile,
        stop_requested: Callable[[], bool] | None = None,
    ) -> None:
        last_query_at = self.last_query_at.get(profile.id)
        if last_query_at is None:
            return
        elapsed = monotonic() - last_query_at
        wait_seconds = self.min_interval - elapsed
        if wait_seconds <= 0:
            return
        logger.info(
            "API账号=%s 距离上次查询不足 %.0f 秒，等待 %.1f 秒",
            profile.label,
            self.min_interval,
            wait_seconds,
        )
        await sleep_with_stop(wait_seconds, stop_requested)

    def mark_query(self, profile: ApiProfile) -> None:
        self.last_query_at[profile.id] = monotonic()


async def sleep_with_stop(
    delay_seconds: float,
    stop_requested: Callable[[], bool] | None,
    step_seconds: float = 0.2,
) -> None:
    remaining = max(delay_seconds, 0.0)
    while remaining > 0:
        if stop_requested and stop_requested():
            return
        interval = min(step_seconds, remaining)
        await asyncio.sleep(interval)
        remaining -= interval


async def monitor(
    usernames: list[str],
    db: StatusDatabase,
    session: str,
    api_id: int,
    api_hash: str,
    phone: str | None,
    interval: int,
    delay: float = 0.5,
) -> None:
    print(f"监控已启动，interval={interval} 秒，按 Ctrl+C 停止", flush=True)
    round_number = 1
    while True:
        total = len(usernames)
        print(f"开始第 {round_number} 轮检查，共 {total} 个用户", flush=True)
        records = await check_once(
            usernames,
            db,
            session,
            api_id,
            api_hash,
            phone,
            delay,
            monitor_progress,
        )
        print(f"第 {round_number} 轮完成，保存 {len(records)} 条记录", flush=True)
        print_summary(records)
        print(f"等待 {interval} 秒后继续...", flush=True)
        round_number += 1
        await asyncio.sleep(interval)


def format_record(record: StatusRecord) -> str:
    last_seen = record.last_seen_at.isoformat() if record.last_seen_at else "-"
    return (
        f"{record.username:>24}  {record.status:<10}  "
        f"checked={record.checked_at.isoformat()}  last_seen={last_seen}"
    )


def format_monitor_record(record: StatusRecord) -> str:
    return (
        f"username={record.username}  "
        f"display_name={record.display_name or '-'}  "
        f"category={display_category(record)}  "
        f"checked_at={record.checked_at.isoformat()}"
    )


def monitor_progress(
    event: str,
    index: int,
    total: int,
    username: str,
    record: StatusRecord | None,
) -> None:
    if event == "before":
        print(f"正在检查 {index}/{total}：{username}", flush=True)
