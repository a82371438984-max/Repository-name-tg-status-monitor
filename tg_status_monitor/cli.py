from __future__ import annotations

import argparse
import asyncio
import logging
import os
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path
from time import sleep, monotonic
from datetime import datetime, timezone

from .checker import (
    check_once,
    is_bot_username,
    is_query_failure_record,
    load_usernames,
    monitor,
)
from .concurrent_checker import run_concurrent_check
from .api_profiles import ApiProfileStore, authorized_profiles
from .config import DEFAULT_SESSION, ConfigError, load_dotenv, resolve_telegram_config
from .db import StatusDatabase, StatusRecord, now_utc
from .exporter import (
    DEFAULT_EXPORT_PATH,
    display_error,
    display_final_status,
    export_records,
    format_thai_time,
)
from .logging_config import configure_logging
from .pending_export import export_pending_usernames
from .resume import build_resume_plan
from .risk import calculate_task_risk, format_estimated_hours
from .stats import print_summary
from .stop_control import clear_stop_request, is_stop_requested, request_stop


DEFAULT_DB = "telegram_status.sqlite3"
DEFAULT_USERS_CSV = "users.csv"
DEFAULT_ENV_EXAMPLE = ".env.example"
logger = logging.getLogger(__name__)


def main() -> None:
    configure_logging()
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "init":
        init_project(args.db)
        return

    if args.command == "dashboard":
        run_dashboard()
        return

    if args.command == "stop":
        run_stop_command(args)
        return

    if args.command in {"check", "monitor"}:
        db = StatusDatabase(args.db)
        profile_store = ApiProfileStore(args.db)
        profile_store.import_env_profile_if_missing()
        available_profiles = asyncio.run(authorized_profiles(profile_store))
        try:
            usernames = load_usernames(args.csv)
            if not usernames:
                raise ConfigError(f"No usernames found in {args.csv}.")
            config = None if available_profiles else resolve_telegram_config(args)
        except (ConfigError, OSError, ValueError) as exc:
            raise SystemExit(f"Configuration error: {exc}") from exc

        if args.command == "check":
            resume_plan = build_resume_plan(db, usernames)
            data_file_name = (
                resume_plan.previous_job.data_file_name
                if resume_plan.previous_job and resume_plan.previous_job.data_file_name
                else Path(args.csv).name
            )
            if resume_plan.is_resume:
                print(
                    "发现可续检任务，"
                    f"已完成 {resume_plan.completed_count}/{resume_plan.total_count}，"
                    f"本次继续检查 {len(resume_plan.pending_usernames)} 个用户"
                )
            else:
                print(f"开始检查，共 {len(usernames)} 个用户")
            if not resume_plan.pending_usernames:
                print("没有未完成用户名，无需继续检查")
                return
            if available_profiles:
                logger.info("当前 API 分配模式：自动分配")
                logger.info("本次可用 API 数量：%s", len(available_profiles))
            print_task_risk(resume_plan.total_count, profile_store.list_profiles())
            job_id = resume_plan.job_id
            clear_stop_request(job_id)
            start_cli_heartbeat(args.db, job_id)
            if args.mode == "concurrent" and available_profiles:
                records = asyncio.run(
                    run_concurrent_check(
                        resume_plan.pending_usernames,
                        db,
                        available_profiles,
                        profile_store,
                        per_api_delay_seconds=3.0,
                        progress=concurrent_cli_progress,
                        job_id=job_id,
                        total_count=resume_plan.total_count,
                        completed_count=resume_plan.completed_count,
                        input_usernames=resume_plan.input_usernames,
                        stop_requested=lambda: is_stop_requested(args.db, job_id),
                        process_id=os.getpid(),
                        data_file_name=data_file_name,
                    )
                )
            else:
                db.create_check_job(
                    job_id,
                    resume_plan.total_count,
                    input_usernames=resume_plan.input_usernames,
                    process_id=os.getpid(),
                    data_file_name=data_file_name,
                )
                records = asyncio.run(
                    check_once(
                        resume_plan.pending_usernames,
                        db,
                        config.session_name if config else "",
                        config.api_id if config else 0,
                        config.api_hash if config else "",
                        config.phone if config else None,
                        args.delay,
                        check_progress,
                        available_profiles or None,
                        profile_store,
                        stop_requested=lambda: is_stop_requested(args.db, job_id),
                        job_id=job_id,
                    )
                )
                temp_job = db.get_check_job(job_id)
                completed_count = (
                    len(db.records_for_job_id(job_id))
                    if temp_job
                    else resume_plan.completed_count + len(records)
                )
                status = "completed"
                stop_reason = ""
                export_note = "正常完成"
                stop_requested_now = is_stop_requested(args.db, job_id)
                if stop_requested_now:
                    status = "stopped"
                    stop_reason = "检查已手动终止"
                    export_note = stop_reason
                elif completed_count < resume_plan.total_count:
                    status = "paused_no_api"
                    stop_reason = "当前无可用 API 账号，检查已暂停"
                    export_note = stop_reason
                db.update_check_job(
                    job_id,
                    status=status,
                    ended_at=now_utc(),
                    completed_count=completed_count,
                    total_count=resume_plan.total_count,
                    failed_count=sum(1 for record in records if is_query_failure_record(record)),
                    skipped_bot_count=sum(
                        1 for record in records if record.status == "bot_username"
                    ),
                    skipped_channel_count=sum(
                        1 for record in records if record.status == "channel_username"
                    ),
                    last_username=(
                        records[-1].username
                        if records
                        else (resume_plan.previous_job.last_username if resume_plan.previous_job else "")
                    ),
                    last_api_label=records[-1].api_label if records else "",
                    stop_requested=stop_requested_now,
                    stop_reason=stop_reason,
                    export_note=export_note,
                    data_file_name=data_file_name,
                )
            print(f"检查完成，保存 {len(records)} 条记录")
        else:
            try:
                if available_profiles:
                    async def run_profile_monitor() -> None:
                        round_number = 1
                        print(
                            f"监控已启动，interval={args.interval} 秒，按 Ctrl+C 停止",
                            flush=True,
                        )
                        while True:
                            profiles = await authorized_profiles(profile_store)
                            if not profiles and any(not is_bot_username(u) for u in usernames):
                                print("所有 API 账号不可用或处于冷却中", flush=True)
                                return
                            logger.info("当前 API 分配模式：自动分配")
                            logger.info("本次可用 API 数量：%s", len(profiles))
                            print(f"开始第 {round_number} 轮检查，共 {len(usernames)} 个用户", flush=True)
                            records = await check_once(
                                usernames,
                                db,
                                "",
                                0,
                                "",
                                None,
                                args.delay,
                                check_progress,
                                profiles or None,
                                profile_store,
                            )
                            print(f"第 {round_number} 轮完成，保存 {len(records)} 条记录", flush=True)
                            print_summary(records)
                            print(f"等待 {args.interval} 秒后继续...", flush=True)
                            round_number += 1
                            await asyncio.sleep(args.interval)

                    asyncio.run(run_profile_monitor())
                else:
                    asyncio.run(
                        monitor(
                            usernames,
                            db,
                            config.session_name,
                            config.api_id,
                            config.api_hash,
                            config.phone,
                            args.interval,
                            args.delay,
                        )
                    )
            except KeyboardInterrupt:
                print("已停止监控")
        return

    db = StatusDatabase(args.db)
    if args.command == "latest":
        records = db.latest_current_batch()
        print_table(records)
        print_summary(records)
        return

    if args.command == "export":
        records = db.history() if args.history else db.latest_current_batch()
        print("正在导出最新状态...")
        job = prepare_job_for_export(db, db.latest_data_job())
        if job and not args.history:
            records = db.records_for_job(job)
        result = export_records(records, args.output, job)
        print(f"导出完成：{result.timestamp_path}，共 {result.count} 条记录")
        if result.job_status:
            print(f"检查任务状态：{result.job_status}")
        print_summary(db.latest_current_batch())
        return

    if args.command == "export-pending":
        job = prepare_job_for_export(db, db.latest_check_job())
        if (job is None or not job.input_usernames) and Path(args.csv).exists():
            usernames = load_usernames(args.csv)
            plan = build_resume_plan(db, usernames)
            job = plan.previous_job
        if job is None or not job.input_usernames:
            raise SystemExit("没有可导出未完成用户名的检查任务")
        result = export_pending_usernames(db, job)
        print(f"已导出未完成用户名 {result.count} 个")
        print(f"最新文件：{result.latest_path}")
        print(f"历史文件：{result.timestamp_path}")
        return

    parser.print_help()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tg-status-monitor",
        description="Check and monitor Telegram user online status with Telethon.",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite database path")

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="Create users.csv, .env.example, and database")
    subparsers.add_parser("dashboard", help="Start local Streamlit dashboard")

    check_parser = subparsers.add_parser("check", help="Run one status check")
    add_telegram_args(check_parser)
    check_parser.add_argument("csv", help="CSV file with Telegram usernames")
    check_parser.add_argument(
        "--mode",
        choices=["serial", "concurrent"],
        default="serial",
        help="Check mode. CLI defaults to serial for compatibility.",
    )

    monitor_parser = subparsers.add_parser("monitor", help="Run repeated status checks")
    add_telegram_args(monitor_parser)
    monitor_parser.add_argument("csv", help="CSV file with Telegram usernames")
    monitor_parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="Seconds between checks",
    )

    subparsers.add_parser("latest", help="Print latest status from SQLite")

    export_parser = subparsers.add_parser("export", help="Export records to CSV")
    export_parser.add_argument(
        "output",
        nargs="?",
        default=DEFAULT_EXPORT_PATH,
        help="Output CSV path",
    )
    export_parser.add_argument(
        "--history",
        action="store_true",
        help="Export all historical records instead of latest status only",
    )

    stop_parser = subparsers.add_parser(
        "stop",
        help="Request the latest running check job to stop",
    )
    stop_parser.add_argument(
        "--export",
        action="store_true",
        help="Export latest_status.csv and latest_pending_users.csv after the job stops",
    )
    stop_parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Seconds to wait for the running job to stop before giving up",
    )

    pending_parser = subparsers.add_parser(
        "export-pending",
        help="Export usernames that have not been checked in the latest task",
    )
    pending_parser.add_argument(
        "csv",
        nargs="?",
        default=DEFAULT_USERS_CSV,
        help="Original CSV path, used to backfill older resumable jobs",
    )

    return parser


def run_stop_command(args: argparse.Namespace) -> None:
    db = StatusDatabase(args.db)
    job = db.latest_running_check_job() or db.latest_check_job()
    if job is None:
        raise SystemExit("没有可停止的检查任务")

    if job.status == "running":
        request_stop(args.db, job.id, "收到 CLI 紧急停止请求", "cli")
        print(f"已发送停止请求：任务 {job.id}")
        job = wait_for_stopped_job(db, job.id, args.timeout)
        print(
            f"任务已停止：状态={job.status}，已完成 {job.completed_count}/{job.total_count}，"
            f"最后用户名={job.last_username or '-'}"
        )
    else:
        print(f"当前没有运行中的任务，最新任务状态={job.status}")

    if args.export:
        export_latest_and_pending_for_job(db, job)


def wait_for_stopped_job(
    db: StatusDatabase,
    job_id: str,
    timeout_seconds: int,
) -> object:
    deadline = monotonic() + max(timeout_seconds, 1)
    terminal_statuses = {"completed", "stopped", "paused_no_api", "failed", "exception_paused"}
    while monotonic() < deadline:
        job = db.get_check_job(job_id)
        if job and job.status in terminal_statuses:
            return sync_job_counts_from_records(db, job)
        if job and job.status == "running" and is_stale_running_job(job):
            db.update_check_job(
                job.id,
                status="exception_paused",
                ended_at=now_utc(),
                stop_reason="上次任务异常中断，可继续检查或导出未完成用户名",
                export_note="上次任务异常中断，可继续检查或导出未完成用户名",
            )
            refreshed = db.get_check_job(job.id)
            return sync_job_counts_from_records(db, refreshed or job)
        sleep(1)
    raise SystemExit(
        "已发送停止请求，但任务仍未停止；为避免导出数量不一致，本次未执行导出。"
    )


def is_stale_running_job(job) -> bool:
    if not job.heartbeat_at:
        return False
    age = datetime.now(timezone.utc) - job.heartbeat_at.astimezone(timezone.utc)
    return age.total_seconds() > 15


def start_cli_heartbeat(db_path: str | Path, job_id: str) -> None:
    def loop() -> None:
        db = StatusDatabase(db_path)
        while True:
            job = db.get_check_job(job_id)
            if job and job.status != "running":
                return
            db.update_check_job(
                job_id,
                process_id=os.getpid(),
                heartbeat_at=now_utc(),
            )
            sleep(5)

    threading.Thread(target=loop, daemon=True).start()


def sync_job_counts_from_records(db: StatusDatabase, job) -> object:
    records = db.records_for_job(job)
    completed_count = len(records)
    if completed_count != job.completed_count:
        db.update_check_job(
            job.id,
            completed_count=completed_count,
            last_username=records[-1].username if records else job.last_username,
            last_api_label=records[-1].api_label if records else job.last_api_label,
        )
        refreshed = db.get_check_job(job.id)
        return refreshed or job
    return job


def prepare_job_for_export(db: StatusDatabase, job):
    if job is None:
        return None
    if job.status == "running" and is_stale_running_job(job):
        db.update_check_job(
            job.id,
            status="exception_paused",
            ended_at=now_utc(),
            stop_reason="上次任务异常中断，可继续检查或导出未完成用户名",
            export_note="上次任务异常中断，可继续检查或导出未完成用户名",
        )
        job = db.get_check_job(job.id) or job
    if job.status != "running":
        return sync_job_counts_from_records(db, job)
    return job


def export_latest_and_pending_for_job(db: StatusDatabase, job) -> None:
    job = sync_job_counts_from_records(db, job)
    records = db.records_for_job(job)
    latest_result = export_records(records, DEFAULT_EXPORT_PATH, job)
    pending_result = export_pending_usernames(db, job)
    print("已导出最新 CSV：")
    print(f"最新文件：{latest_result.latest_path}")
    print(f"历史文件：{latest_result.timestamp_path}")
    print(f"最新结果数量：{latest_result.count}")
    print("已导出未完成用户名：")
    print(f"最新文件：{pending_result.latest_path}")
    print(f"历史文件：{pending_result.timestamp_path}")
    print(f"未完成数量：{pending_result.count}")


def print_task_risk(total_usernames: int, profiles) -> None:
    risk = calculate_task_risk(total_usernames, list(profiles))
    print("任务预检：")
    print(f"本次用户名：{risk.total_usernames}")
    print(f"已登录 API：{risk.logged_in_api_count}")
    print(f"可用 API：{risk.available_api_count}")
    print(f"冷却中 API：{risk.cooldown_api_count}")
    print(f"理论速度：约 {risk.speed_per_minute:.0f} 条/分钟")
    print(f"预计耗时：{format_estimated_hours(risk.estimated_hours)}")
    print(f"单 API 平均任务量：约 {risk.average_per_api} 条")
    print(f"风险等级：{risk.risk_level}")
    if risk.requires_confirmation:
        print("警告：本次任务数据量较大，长时间连续查询可能触发 Telegram 限制。建议分批检查。")


def add_telegram_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--api-id", type=int, default=None, help="Telegram API ID")
    parser.add_argument("--api-hash", default=None, help="Telegram API hash")
    parser.add_argument("--phone", default=None, help="Telegram phone number")
    parser.add_argument("--session", default=None, help="Telethon session name")
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Delay between username lookups, in seconds",
    )

def init_project(db_path: str | Path) -> None:
    users_path = Path(DEFAULT_USERS_CSV)
    env_example_path = Path(DEFAULT_ENV_EXAMPLE)

    if not users_path.exists():
        users_path.write_text(
            "username\n@telegram\n@durov\n",
            encoding="utf-8",
        )
        print(f"Created {users_path}")
    else:
        print(f"Skipped {users_path}; already exists")

    if not env_example_path.exists():
        env_example_path.write_text(
            "\n".join(
                [
                    "TG_API_ID=your_api_id",
                    "TG_API_HASH=your_api_hash",
                    "TG_PHONE=your_phone_number",
                    f"TG_SESSION_NAME={DEFAULT_SESSION}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        print(f"Created {env_example_path}")
    else:
        print(f"Skipped {env_example_path}; already exists")

    StatusDatabase(db_path)
    print(f"Initialized database {Path(db_path)}")


def run_dashboard() -> None:
    dashboard_path = Path(__file__).with_name("dashboard.py")
    print("控制面板启动中...")
    print("访问地址：http://localhost:8501")
    env = os.environ.copy()
    env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    try:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                str(dashboard_path),
                "--server.address",
                "localhost",
                "--server.port",
                "8501",
                "--server.headless",
                "true",
                "--browser.gatherUsageStats",
                "false",
            ],
            check=False,
            env=env,
        )
    except KeyboardInterrupt:
        print("控制面板已停止")


def check_progress(
    event: str,
    index: int,
    total: int,
    username: str,
    record: StatusRecord | None,
) -> None:
    if event == "before":
        print(f"正在检查 {index}/{total}：{username}", flush=True)
    elif event == "after" and record:
        print(
            f"完成 {index}/{total}：{record.username} -> {display_final_status(record)}",
            flush=True,
        )


def concurrent_cli_progress(event: str, snapshot: dict[str, object]) -> None:
    if event != "worker_after":
        return
    print(
        "并发进度："
        f"{snapshot.get('done', 0)}/{snapshot.get('total', 0)}，"
        f"最后用户名：{snapshot.get('last_username', '-') or '-'}，"
        f"最后API：{snapshot.get('last_api_label', '-') or '-'}",
        flush=True,
    )


def print_table(records: list[StatusRecord]) -> None:
    headers = [
        "用户名",
        "昵称",
        "状态分类",
        "最后在线时间",
        "检查时间",
        "使用账号",
        "错误信息",
    ]
    rows = [
        [
            record.username,
            record.display_name,
            display_final_status(record),
            format_thai_time(record.last_seen_at),
            format_thai_time(record.checked_at),
            record.api_label,
            display_error(record),
        ]
        for record in records
    ]
    widths = [max(display_width(header), *(display_width(row[index]) for row in rows)) if rows else display_width(header) for index, header in enumerate(headers)]
    print("  ".join(pad_cell(header, widths[index]) for index, header in enumerate(headers)))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(pad_cell(value, widths[index]) for index, value in enumerate(row)))


def display_width(value: object) -> int:
    text = str(value)
    width = 0
    for char in text:
        width += 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
    return width


def pad_cell(value: object, width: int) -> str:
    text = str(value)
    return text + " " * (width - display_width(text))
