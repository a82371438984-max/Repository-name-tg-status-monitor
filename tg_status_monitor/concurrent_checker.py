from __future__ import annotations

import asyncio
import logging
import os
import random
from dataclasses import dataclass, field
from typing import Callable, TypeVar

from telethon.errors import FloodWaitError

from .api_profiles import ApiProfile, ApiProfileStore, session_base_path
from .checker import (
    MAX_QUERY_RETRIES,
    is_bot_username,
    is_query_failure_record,
    make_bot_record,
    normalize_username,
    with_retry_error,
)
from .db import StatusDatabase, StatusRecord, now_utc
from .exporter import display_category, format_thai_time
from .telegram_client import TelegramStatusClient

logger = logging.getLogger(__name__)

ConcurrentProgress = Callable[[str, dict[str, object]], None]
T = TypeVar("T")


@dataclass
class WorkerState:
    api_label: str
    status: str = "等待中"
    current_username: str = ""
    done: int = 0
    failed: int = 0
    last_query_at: str = ""
    cooldown_until: str = ""
    error: str = ""


@dataclass
class ConcurrentState:
    job_id: str
    total: int
    done: int = 0
    failed: int = 0
    skipped_bots: int = 0
    skipped_channels: int = 0
    last_username: str = ""
    last_api_label: str = ""
    active_workers: int = 0
    cooldown_workers: int = 0
    paused_workers: int = 0
    records: list[StatusRecord] = field(default_factory=list)
    worker_states: dict[int, WorkerState] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkItem:
    username: str
    retry_count: int = 0
    failed_profile_ids: tuple[int, ...] = ()
    last_failed_label: str = ""
    last_failed_reason: str = ""


class AsyncDbWriter:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[str, Callable[[], object], asyncio.Future] | None] = (
            asyncio.Queue()
        )
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        logger.info("db_writer 已启动")
        self.task = asyncio.create_task(self._run())

    async def submit(self, description: str, action: Callable[[], T]) -> T:
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        await self.queue.put((description, action, future))
        return await future

    async def close(self) -> None:
        await self.queue.put(None)
        if self.task:
            await self.task
        logger.info("检查结束，writer_queue 已清空")

    async def _run(self) -> None:
        while True:
            item = await self.queue.get()
            try:
                if item is None:
                    logger.info("db_writer 已完成写入")
                    return
                description, action, future = item
                try:
                    result = await asyncio.to_thread(action)
                    logger.info("db_writer 写入结果：%s", description)
                    future.set_result(result)
                except Exception as exc:
                    logger.warning("db_writer 写入失败：%s，原因=%s", description, exc)
                    future.set_exception(exc)
            finally:
                self.queue.task_done()


async def run_concurrent_check(
    usernames: list[str],
    db: StatusDatabase,
    api_profiles: list[ApiProfile],
    profile_store: ApiProfileStore,
    per_api_delay_seconds: float | tuple[float, float] = 3.0,
    stop_requested: Callable[[], bool] | None = None,
    progress: ConcurrentProgress | None = None,
    job_id: str = "",
    total_count: int | None = None,
    completed_count: int = 0,
    input_usernames: list[str] | None = None,
    process_id: int | None = None,
    data_file_name: str = "",
) -> list[StatusRecord]:
    normalized = [normalize_username(username) for username in usernames]
    normalized = [username for username in normalized if username]
    total = total_count if total_count is not None else len(normalized)
    job_id = job_id or f"concurrent-{int(now_utc().timestamp())}"
    api_profiles = unique_profiles_by_session(api_profiles)
    state = ConcurrentState(job_id=job_id, total=total)
    state.done = completed_count
    writer = AsyncDbWriter()
    await writer.start()
    await writer.submit(
        "创建检查任务",
        lambda: db.create_check_job(
            job_id,
            total,
            input_usernames=input_usernames or normalized,
            process_id=process_id or os.getpid(),
            data_file_name=data_file_name,
        ),
    )
    logger.info("检查模式：并发轮询")
    logger.info("本次可用 API 数量：%s", len(api_profiles))

    queue: asyncio.Queue[WorkItem] = asyncio.Queue()
    state_lock = asyncio.Lock()

    for profile in api_profiles:
        state.worker_states[profile.id] = WorkerState(api_label=profile.label)

    for username in normalized:
        if is_bot_username(username):
            record = make_bot_record(username)
            await writer.submit(record.username, lambda record=record: db.insert_many([record], job_id))
            await record_completed(
                state,
                db,
                writer,
                state_lock,
                record,
                "",
                progress,
            )
            logger.info(
                "用户名=%s 状态分类=无效用户名 原始状态=机器人账号 备注=机器人用户名",
                record.username,
            )
            continue
        await queue.put(WorkItem(username))

    if queue.qsize() > 0 and not api_profiles:
        await writer.submit(
            "更新检查任务",
            lambda: db.update_check_job(
                job_id,
                status="paused_no_api",
                ended_at=now_utc(),
                stop_reason="当前无可用 API 账号，检查已暂停",
                export_note="当前无可用 API 账号，检查已暂停",
            ),
        )
        await writer.close()
        raise RuntimeError("当前无可用 API 账号，检查已暂停")

    async def worker(profile: ApiProfile) -> None:
        worker_state = state.worker_states[profile.id]
        logger.info("API账号=%s worker 已启动", profile.label)
        async with state_lock:
            state.active_workers += 1
            worker_state.status = "运行中"
            emit_progress(progress, "worker_start", state)
        try:
            try:
                async with TelegramStatusClient(
                    profile.session_name,
                    profile.api_id,
                    profile.api_hash,
                    profile.phone,
                    profile.account_type,
                    profile.string_session,
                ) as client:
                    await run_worker_loop(profile, client, worker_state)
            except Exception as exc:
                reason = str(exc)
                await writer.submit(
                    f"异常暂停 {profile.label}",
                    lambda profile_id=profile.id, reason=reason: profile_store.mark_exception_paused(
                        profile_id,
                        reason,
                    ),
                )
                async with state_lock:
                    state.paused_workers += 1
                    worker_state.status = "异常暂停"
                    worker_state.error = reason
                    emit_progress(progress, "worker_paused", state)
                logger.exception("API账号=%s 异常暂停：%s", profile.label, reason)
        finally:
            async with state_lock:
                state.active_workers = max(0, state.active_workers - 1)
                if worker_state.status not in {"冷却中", "异常暂停"}:
                    worker_state.status = "已结束"
                emit_progress(progress, "worker_done", state)

    async def run_worker_loop(
        profile: ApiProfile,
        client: TelegramStatusClient,
        worker_state: WorkerState,
    ) -> None:
                while not should_stop(stop_requested):
                    try:
                        item = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    if should_retry_on_other_worker(item, profile.id, api_profiles):
                        await queue.put(item)
                        queue.task_done()
                        await wait_with_stop(0.2, stop_requested)
                        continue
                    username = item.username
                    try:
                        async with state_lock:
                            worker_state.status = "查询中"
                            worker_state.current_username = username
                            state.last_username = username
                            state.last_api_label = profile.label
                            emit_progress(progress, "worker_before", state)
                        logger.info("API账号=%s 正在检查 %s", profile.label, username)
                        result = await client.lookup_status(
                            username,
                            sleep_on_flood_wait=False,
                        )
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
                        if is_query_failure_record(record):
                            if item.retry_count < MAX_QUERY_RETRIES and has_retry_profile(
                                item,
                                profile.id,
                                api_profiles,
                            ):
                                retry_item = WorkItem(
                                    username=username,
                                    retry_count=item.retry_count + 1,
                                    failed_profile_ids=tuple(
                                        set(item.failed_profile_ids + (profile.id,))
                                    ),
                                    last_failed_label=profile.label,
                                    last_failed_reason=record.error,
                                )
                                await queue.put(retry_item)
                                logger.warning(
                                    "用户名=%s 查询失败，换账号重试 %s/%s，失败账号=%s，原因=%s",
                                    username,
                                    retry_item.retry_count,
                                    MAX_QUERY_RETRIES,
                                    profile.label,
                                    record.error,
                                )
                                continue
                            record = with_retry_error(
                                record,
                                item.retry_count,
                                profile.label,
                                record.error,
                            )
                        await writer.submit(
                            record.username,
                            lambda record=record: db.insert_many([record], job_id),
                        )
                        await writer.submit(
                            f"使用账号={profile.label}",
                            lambda profile_id=profile.id: profile_store.mark_used(profile_id),
                        )
                        await record_completed(
                            state,
                            db,
                            writer,
                            state_lock,
                            record,
                            profile.label,
                            progress,
                        )
                        worker_state.done += 1
                        worker_state.failed += 1 if is_query_failure_record(record) else 0
                        worker_state.last_query_at = format_thai_time(record.checked_at)
                        worker_state.current_username = ""
                        worker_state.status = "等待中"
                        logger.info(
                            "API账号=%s 完成 %s 状态分类=%s",
                            profile.label,
                            record.username,
                            display_category(record),
                        )
                        if record.status == "channel_username":
                            logger.info(
                                "用户名=%s 状态分类=频道用户名 说明=频道用户名，已经跳过",
                                record.username,
                            )
                        if should_stop(stop_requested):
                            logger.info(
                                "API账号=%s 收到终止请求，当前 username 已完成，停止领取新任务",
                                profile.label,
                            )
                            break
                    except FloodWaitError as exc:
                        await queue.put(item)
                        cooldown_until = await writer.submit(
                            f"FloodWait {profile.label}",
                            lambda profile_id=profile.id, seconds=exc.seconds: profile_store.mark_flood_wait(
                                profile_id,
                                seconds,
                            ),
                        )
                        async with state_lock:
                            state.cooldown_workers += 1
                            worker_state.status = "冷却中"
                            worker_state.cooldown_until = format_thai_time(cooldown_until)
                            worker_state.error = f"FloodWait {exc.seconds} 秒"
                            emit_progress(progress, "worker_paused", state)
                        logger.warning(
                            "API账号=%s 触发 FloodWait，冷却到 %s，username 已放回队列",
                            profile.label,
                            format_thai_time(cooldown_until),
                        )
                        break
                    except Exception as exc:
                        await queue.put(item)
                        reason = str(exc)
                        await writer.submit(
                            f"异常暂停 {profile.label}",
                            lambda profile_id=profile.id, reason=reason: profile_store.mark_exception_paused(
                                profile_id,
                                reason,
                            ),
                        )
                        async with state_lock:
                            state.paused_workers += 1
                            worker_state.status = "异常暂停"
                            worker_state.error = reason
                            emit_progress(progress, "worker_paused", state)
                        logger.exception("API账号=%s 异常暂停：%s", profile.label, reason)
                        break
                    finally:
                        queue.task_done()

                    if not should_stop(stop_requested) and not queue.empty():
                        delay_seconds = next_query_delay_seconds(per_api_delay_seconds)
                        logger.info(
                            "API账号=%s 等待 %.1f 秒后继续",
                            profile.label,
                            delay_seconds,
                        )
                        emit_progress(progress, "worker_wait", state)
                        await wait_with_stop(delay_seconds, stop_requested)

    try:
        tasks = [asyncio.create_task(worker(profile)) for profile in api_profiles]
        if tasks:
            await asyncio.gather(*tasks)

        status = "completed"
        stop_reason = ""
        if should_stop(stop_requested):
            status = "stopped"
            stop_reason = "检查已手动终止"
            logger.info(
                "检查已终止，已完成 %s/%s，最后用户名=%s，最后API=%s",
                state.done,
                state.total,
                state.last_username or "-",
                state.last_api_label or "-",
            )
        elif not queue.empty():
            status = "paused_no_api"
            stop_reason = "当前无可用 API 账号，检查已暂停"
            logger.warning(stop_reason)

        await writer.submit(
            "更新检查任务",
            lambda: db.update_check_job(
                job_id,
                status=status,
                ended_at=now_utc(),
                completed_count=state.done,
                failed_count=state.failed,
                skipped_bot_count=state.skipped_bots,
                skipped_channel_count=state.skipped_channels,
                last_username=state.last_username,
                last_api_label=state.last_api_label,
                stop_requested=status == "stopped",
                stop_reason=stop_reason,
                export_note=stop_reason or "正常完成",
            ),
        )
        return state.records
    finally:
        await writer.close()


async def record_completed(
    state: ConcurrentState,
    db: StatusDatabase,
    writer: AsyncDbWriter,
    state_lock: asyncio.Lock,
    record: StatusRecord,
    api_label: str,
    progress: ConcurrentProgress | None,
) -> None:
    async with state_lock:
        state.done += 1
        state.failed += 1 if is_query_failure_record(record) else 0
        state.skipped_bots += 1 if record.status == "bot_username" else 0
        state.skipped_channels += 1 if record.status == "channel_username" else 0
        state.last_username = record.username
        state.last_api_label = api_label
        state.records.append(record)
        job_fields = {
            "completed_count": state.done,
            "failed_count": state.failed,
            "skipped_bot_count": state.skipped_bots,
            "skipped_channel_count": state.skipped_channels,
            "last_username": state.last_username,
            "last_api_label": state.last_api_label,
        }
        emit_progress(progress, "worker_after", state)
    await writer.submit(
        f"更新任务进度 {record.username}",
        lambda job_fields=job_fields: db.update_check_job(state.job_id, **job_fields),
    )


def unique_profiles_by_session(profiles: list[ApiProfile]) -> list[ApiProfile]:
    unique: list[ApiProfile] = []
    seen_sessions: set[str] = set()
    for profile in profiles:
        if profile.account_type == "string_session":
            session_key = f"string_session:{profile.id}"
        else:
            session_key = str(session_base_path(profile.session_name))
        if session_key in seen_sessions:
            logger.warning(
                "API账号=%s 与其他账号使用相同 session_name=%s，并发模式下已跳过，避免 session SQLite 锁冲突",
                profile.label,
                profile.session_name,
            )
            continue
        seen_sessions.add(session_key)
        unique.append(profile)
    return unique


def should_stop(stop_requested: Callable[[], bool] | None) -> bool:
    return bool(stop_requested and stop_requested())


def has_retry_profile(
    item: WorkItem,
    current_profile_id: int,
    profiles: list[ApiProfile],
) -> bool:
    failed_ids = set(item.failed_profile_ids)
    failed_ids.add(current_profile_id)
    return any(profile.id not in failed_ids for profile in profiles)


def should_retry_on_other_worker(
    item: WorkItem,
    current_profile_id: int,
    profiles: list[ApiProfile],
) -> bool:
    if current_profile_id not in item.failed_profile_ids:
        return False
    return any(profile.id not in item.failed_profile_ids for profile in profiles)


def next_query_delay_seconds(delay: float | tuple[float, float]) -> float:
    if isinstance(delay, tuple):
        low, high = delay
        if high < low:
            low, high = high, low
        return random.uniform(low, high)
    return delay


async def wait_with_stop(
    delay_seconds: float,
    stop_requested: Callable[[], bool] | None,
    step_seconds: float = 0.2,
) -> None:
    remaining = max(delay_seconds, 0.0)
    while remaining > 0 and not should_stop(stop_requested):
        interval = min(step_seconds, remaining)
        await asyncio.sleep(interval)
        remaining -= interval


def emit_progress(
    progress: ConcurrentProgress | None,
    event: str,
    state: ConcurrentState,
) -> None:
    if not progress:
        return
    progress(event, snapshot_state(state))


def snapshot_state(state: ConcurrentState) -> dict[str, object]:
    return {
        "mode": "并发轮询",
        "total": state.total,
        "done": state.done,
        "failed": state.failed,
        "skipped_bots": state.skipped_bots,
        "skipped_channels": state.skipped_channels,
        "active_workers": state.active_workers,
        "cooldown_workers": state.cooldown_workers,
        "paused_workers": state.paused_workers,
        "last_username": state.last_username,
        "last_api_label": state.last_api_label,
        "worker_states": [
            {
                "API账号": worker.api_label,
                "状态": worker.status,
                "当前用户名": worker.current_username,
                "完成数量": worker.done,
                "查询失败数量": worker.failed,
                "上次查询时间": worker.last_query_at,
                "冷却到期时间": worker.cooldown_until,
                "错误信息": worker.error,
            }
            for worker in state.worker_states.values()
        ],
    }
