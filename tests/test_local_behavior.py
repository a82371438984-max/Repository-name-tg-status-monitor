from __future__ import annotations

import csv
import io
import asyncio
import os
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from telethon.tl.types import Channel, User, UserStatusRecently

from tg_status_monitor.api_profiles import (
    LOGIN_COOLDOWN,
    LOGIN_FAILED,
    LOGIN_OK,
    LOGIN_UNKNOWN,
    ApiProfile,
    ApiProfileStore,
)
from tg_status_monitor.config import ConfigError
import tg_status_monitor.dashboard as dashboard
from tg_status_monitor.dashboard import (
    api_profile_rows,
    check_job_record_to_dashboard_state,
    dashboard_monitor_status,
    format_chinese_datetime,
    format_refresh_counts,
    normalize_query_wait_settings,
    overview_job_status,
    parse_string_session_zip,
    parse_session_import_zip,
    preview_result_records,
    query_wait_description,
    select_active_running_job_row,
    save_imported_session_file,
    stop_message,
    validate_selected_profiles_for_check,
    zip_import_requires_manual_api_fields,
    zip_import_should_block_without_api,
)
import tg_status_monitor.concurrent_checker as concurrent_checker
import tg_status_monitor.telegram_client as telegram_client
from tg_status_monitor.checker import (
    ApiRoundRobinPool,
    check_once,
    format_monitor_record,
    is_bot_username,
    is_query_failure_record,
    load_usernames,
)
from tg_status_monitor.concurrent_checker import next_query_delay_seconds
from tg_status_monitor.db import CheckJobRecord, StatusDatabase, StatusRecord
from tg_status_monitor.classifier import ClassifiedStatus
from tg_status_monitor.exporter import (
    BOT_USERNAME_DESCRIPTION,
    BOT_USERNAME_ERROR,
    CHANNEL_USERNAME_CATEGORY,
    CHANNEL_USERNAME_DESCRIPTION,
    HISTORY_EXACT_CATEGORY,
    HIDDEN_DESCRIPTION,
    INVALID_USERNAME_DESCRIPTION,
    INVALID_USERNAME_ERROR,
    LONG_AGO_CATEGORY,
    LONG_AGO_DESCRIPTION,
    RECENT_EXACT_CATEGORY,
    display_category,
    display_description,
    display_final_status,
    display_remark,
    export_records,
    format_thai_time,
    recent_7_days_count,
    valid_username_count,
)
from tg_status_monitor.importer import import_usernames, save_usernames_csv
from tg_status_monitor.pending_export import export_pending_usernames
from tg_status_monitor.resume import build_resume_plan
from tg_status_monitor.risk import (
    CONCURRENT_AVERAGE_DELAY_SECONDS,
    calculate_task_risk,
    risk_level_for_average,
)
from tg_status_monitor.stats import summarize_records
from tg_status_monitor.stop_control import clear_stop_request, is_stop_requested, request_stop
from tg_status_monitor.telegram_client import is_channel_username_entity
from tg_status_monitor.cli import prepare_job_for_export, sync_job_counts_from_records


class LocalBehaviorTests(unittest.TestCase):
    def test_load_usernames_from_header_csv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "users.csv"
            path.write_text("username\n@telegram\ntelegram\n durov \n\n", encoding="utf-8")

            self.assertEqual(load_usernames(path), ["@telegram", "@durov"])

    def test_load_usernames_requires_username_column(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "users.csv"
            path.write_text("name\ntelegram\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "username"):
                load_usernames(path)

    def test_database_latest_uses_most_recent_record_per_user(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            db.insert_many(
                [
                    StatusRecord(
                        "telegram",
                        "Telegram",
                        "online",
                        datetime(2026, 6, 15, 1, tzinfo=timezone.utc),
                        None,
                        "currently online",
                    ),
                    StatusRecord(
                        "telegram",
                        "Telegram",
                        "recently",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "last seen recently",
                    ),
                ]
            )

            latest = db.latest()

            self.assertEqual(len(latest), 1)
            self.assertEqual(latest[0].username, "telegram")
            self.assertEqual(latest[0].status, "recently")

    def test_latest_current_batch_prefers_latest_job_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            old_job = "old-job"
            new_job = "new-job"
            db.create_check_job(old_job, 2, started_at=datetime(2026, 6, 15, 1, tzinfo=timezone.utc))
            db.insert_many(
                [
                    StatusRecord(
                        "@old",
                        "",
                        "recently",
                        datetime(2026, 6, 15, 1, 1, tzinfo=timezone.utc),
                        None,
                        "",
                    )
                ],
                old_job,
            )
            db.create_check_job(new_job, 1, started_at=datetime(2026, 6, 15, 2, tzinfo=timezone.utc))
            db.insert_many(
                [
                    StatusRecord(
                        "@new",
                        "",
                        "online",
                        datetime(2026, 6, 15, 2, 1, tzinfo=timezone.utc),
                        None,
                        "",
                    )
                ],
                new_job,
            )

            records = db.latest_current_batch()

            self.assertEqual([record.username for record in records], ["@new"])

    def test_export_records_writes_csv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.csv"
            export_records(
                [
                    StatusRecord(
                        "durov",
                        "Pavel Durov",
                        "offline",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        datetime(2026, 6, 14, 3, tzinfo=timezone.utc),
                        "offline",
                    ),
                    StatusRecord(
                        "old_user",
                        "",
                        "last_month",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "",
                    ),
                ],
                path,
            )

            with path.open(encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            self.assertEqual(
                reader.fieldnames,
                [
                    "用户名",
                    "昵称",
                    "状态分类",
                    "最近7天在线",
                    "最后在线时间",
                    "检查时间",
                    "使用账号",
                    "说明",
                    "错误信息",
                ],
            )
            self.assertEqual(rows[0]["用户名"], "durov")
            self.assertEqual(rows[0]["昵称"], "Pavel Durov")
            self.assertEqual(rows[0]["状态分类"], "昨天")
            self.assertEqual(rows[0]["最近7天在线"], "是")
            self.assertNotIn("原始状态", rows[0])
            self.assertEqual(rows[0]["最后在线时间"], "2026-06-14 10:00:00")
            self.assertEqual(rows[0]["检查时间"], "2026-06-15 09:00:00")
            self.assertEqual(rows[1]["用户名"], "old_user")
            self.assertEqual(rows[1]["最近7天在线"], "")

    def test_export_records_displays_account_phone_when_available(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.csv"
            export_records(
                [
                    StatusRecord(
                        "@durov",
                        "",
                        "recently",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "",
                        api_profile_id=7,
                        api_label="土豆8",
                    )
                ],
                path,
                account_display_map={7: "+66950277598"},
            )

            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))

            self.assertEqual(rows[0]["使用账号"], "+66950277598")

    def test_export_records_displays_hidden_status_friendly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.csv"
            export_records(
                [
                    StatusRecord(
                        "@hidden_user",
                        "",
                        "hidden",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "status hidden",
                    )
                ],
                path,
            )

            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))

            self.assertEqual(rows[0]["状态分类"], "隐私隐藏")
            self.assertNotIn("原始状态", rows[0])
            self.assertEqual(rows[0]["说明"], HIDDEN_DESCRIPTION)

    def test_monitor_record_displays_hidden_status_friendly(self) -> None:
        record = StatusRecord(
            "@hidden_user",
            "",
            "hidden",
            datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
            None,
            "status hidden",
        )

        line = format_monitor_record(record)

        self.assertIn("category=隐私隐藏", line)
        self.assertNotIn("category=hidden", line)

    def test_export_records_displays_invalid_username(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.csv"
            error = 'lookup failed: No user has "missing_user" as username'
            export_records(
                [
                    StatusRecord(
                        "@missing_user",
                        "",
                        "invalid_username",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        error,
                        error,
                    )
                ],
                path,
            )

            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))

            self.assertEqual(rows[0]["状态分类"], "无效用户名")
            self.assertNotIn("原始状态", rows[0])
            self.assertEqual(rows[0]["最后在线时间"], "")
            self.assertEqual(rows[0]["说明"], INVALID_USERNAME_DESCRIPTION)
            self.assertEqual(rows[0]["错误信息"], INVALID_USERNAME_ERROR)

    def test_export_records_displays_bot_username(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.csv"
            result = export_records(
                [
                    StatusRecord(
                        "@zbzhushou_bot",
                        "",
                        "bot_username",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        BOT_USERNAME_DESCRIPTION,
                        BOT_USERNAME_ERROR,
                    )
                ],
                path,
            )

            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))

            self.assertTrue(result.timestamp_path.exists())
            self.assertEqual(rows[0]["状态分类"], "机器人账号")
            self.assertNotIn("原始状态", rows[0])
            self.assertEqual(rows[0]["最后在线时间"], "")
            self.assertEqual(rows[0]["说明"], BOT_USERNAME_DESCRIPTION)
            self.assertEqual(rows[0]["错误信息"], BOT_USERNAME_ERROR)

    def test_display_remark_marks_bot_username(self) -> None:
        record = StatusRecord(
            "@Test_Bot",
            "",
            "bot_username",
            datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
            None,
            BOT_USERNAME_DESCRIPTION,
            BOT_USERNAME_ERROR,
        )

        self.assertEqual(display_remark(record), "机器人用户名")

    def test_summarize_records_counts_status_buckets(self) -> None:
        checked_at = datetime(2026, 6, 15, 2, tzinfo=timezone.utc)
        records = [
            StatusRecord("@a", "", "online", checked_at, None, ""),
            StatusRecord("@b", "", "recently", checked_at, None, ""),
            StatusRecord("@c", "", "last_week", checked_at, None, ""),
            StatusRecord("@d", "", "last_month", checked_at, None, ""),
            StatusRecord("@e", "", "offline", checked_at, None, ""),
            StatusRecord(
                "@e2",
                "",
                "offline",
                checked_at,
                datetime(2026, 6, 15, 1, tzinfo=timezone.utc),
                "",
            ),
            StatusRecord(
                "@e3",
                "",
                "offline",
                checked_at,
                datetime(2026, 5, 15, 1, tzinfo=timezone.utc),
                "",
            ),
            StatusRecord("@f", "", "hidden", checked_at, None, ""),
            StatusRecord("@g", "", "invalid_username", checked_at, None, ""),
            StatusRecord("@h", "", "bot_username", checked_at, None, ""),
            StatusRecord("@channel", "", "channel_username", checked_at, None, ""),
            StatusRecord("@long", "", "last_month", checked_at, None, ""),
            StatusRecord("@i", "", "unknown", checked_at, None, ""),
            StatusRecord(
                "@recent7",
                "",
                "offline",
                checked_at,
                datetime(2026, 6, 10, 2, tzinfo=timezone.utc),
                "",
            ),
            StatusRecord(
                "@old7",
                "",
                "offline",
                checked_at,
                datetime(2026, 6, 1, 1, tzinfo=timezone.utc),
                "",
            ),
        ]

        summary = summarize_records(records)

        self.assertEqual(summary.total, 15)
        self.assertEqual(summary.online, 1)
        self.assertEqual(summary.recently, 2)
        self.assertEqual(summary.today, 1)
        self.assertEqual(summary.yesterday, 0)
        self.assertEqual(summary.recent_exact, 0)
        self.assertEqual(summary.history_exact, 3)
        self.assertEqual(summary.long_ago, 2)
        self.assertEqual(summary.offline, 1)
        self.assertEqual(summary.hidden, 1)
        self.assertEqual(summary.invalid_username, 1)
        self.assertEqual(summary.bot_username, 1)
        self.assertEqual(summary.channel_username, 1)
        self.assertEqual(summary.valid_username, 10)
        self.assertEqual(valid_username_count(records), 10)
        self.assertEqual(summary.recent_7_days, 4)
        self.assertEqual(recent_7_days_count(records), 4)
        self.assertEqual(summary.unknown, 1)

    def test_recent_7_days_uses_checked_at_as_baseline(self) -> None:
        checked_at = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)
        records = [
            StatusRecord("@online", "", "online", checked_at, None, ""),
            StatusRecord("@recent", "", "recently", checked_at, None, ""),
            StatusRecord("@today", "", "offline", checked_at, datetime(2026, 6, 15, 1, tzinfo=timezone.utc), ""),
            StatusRecord("@within", "", "offline", checked_at, datetime(2026, 6, 8, 12, tzinfo=timezone.utc), ""),
            StatusRecord("@outside", "", "offline", checked_at, datetime(2026, 6, 8, 11, tzinfo=timezone.utc), ""),
            StatusRecord("@detail", "", "custom", checked_at, None, "最近在线于 2026-06-14 12:00"),
        ]

        self.assertEqual(recent_7_days_count(records), 5)

    def test_export_records_displays_channel_username(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.csv"
            export_records(
                [
                    StatusRecord(
                        "@telegram",
                        "Telegram News",
                        "channel_username",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        CHANNEL_USERNAME_DESCRIPTION,
                    )
                ],
                path,
            )

            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))

            self.assertEqual(rows[0]["状态分类"], CHANNEL_USERNAME_CATEGORY)
            self.assertEqual(rows[0]["最后在线时间"], "")
            self.assertEqual(rows[0]["说明"], CHANNEL_USERNAME_DESCRIPTION)
            self.assertEqual(rows[0]["错误信息"], "")

    def test_export_records_appends_check_job_note(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            job_id = "job-1"
            db.create_check_job(job_id, 2, data_file_name="02.txt")
            db.update_check_job(
                job_id,
                status="stopped",
                ended_at=datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                completed_count=1,
                total_count=2,
                last_username="@durov",
                last_api_label="api_01",
                stop_requested=True,
                stop_reason="检查已手动终止",
            )
            path = Path(td) / "out.csv"
            export_records(
                [
                    StatusRecord(
                        "@durov",
                        "",
                        "recently",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "",
                    )
                ],
                path,
                db.latest_check_job(),
            )

            content = path.read_text(encoding="utf-8-sig")

            self.assertIn("检查任务状态,已终止", content)
            self.assertIn("数据文件,02.txt", content)
            self.assertIn("最后检查用户名,@durov", content)
            self.assertIn("最后使用API,api_01", content)
            self.assertIn("剩余数量,1", content)
            self.assertIn("有效用户名,1", content)
            self.assertIn("最近7天在线,1", content)

    def test_check_job_persists_data_file_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            db.create_check_job("job-data-file", 1, data_file_name="02.txt")

            job = db.get_check_job("job-data-file")

            self.assertIsNotNone(job)
            self.assertEqual(job.data_file_name, "02.txt")

    def test_export_records_defaults_data_file_to_users_csv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            db.create_check_job("job-default-data-file", 1)
            path = Path(td) / "out.csv"

            export_records([], path, db.get_check_job("job-default-data-file"))

            content = path.read_text(encoding="utf-8-sig")
            self.assertIn("数据文件,users.csv", content)

    def test_stop_message_includes_remaining_count(self) -> None:
        message = stop_message("单次检查已终止", 4035, 100000, "@makizha6")

        self.assertIn("已完成 4035/100000", message)
        self.assertIn("剩余 95965 条用户名未完成检查", message)
        self.assertIn("最后检查用户名：@makizha6", message)

    def test_resume_plan_skips_completed_usernames_in_original_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            usernames = ["@first", "@skip_bot", "@second"]
            db.create_check_job("job-1", len(usernames), input_usernames=usernames)
            db.insert_many(
                [
                    StatusRecord(
                        "@first",
                        "First",
                        "recently",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "last seen recently",
                    ),
                    StatusRecord(
                        "@skip_bot",
                        "",
                        "bot_username",
                        datetime(2026, 6, 15, 2, 1, tzinfo=timezone.utc),
                        None,
                        "机器人用户名，已经跳过",
                    ),
                ],
                "job-1",
            )
            db.update_check_job(
                "job-1",
                status="paused_no_api",
                completed_count=2,
                total_count=3,
                last_username="@skip_bot",
                stop_reason="当前无可用 API 账号，检查已暂停",
            )

            plan = build_resume_plan(db, usernames)

            self.assertTrue(plan.is_resume)
            self.assertEqual(plan.job_id, "job-1")
            self.assertEqual(plan.completed_usernames, {"@first", "@skip_bot"})
            self.assertEqual(plan.pending_usernames, ["@second"])

    def test_resume_plan_backfills_input_usernames_for_old_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            usernames = ["@first", "@second"]
            db.create_check_job("old-job", len(usernames))
            db.insert_many(
                [
                    StatusRecord(
                        "@first",
                        "First",
                        "recently",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "last seen recently",
                    )
                ],
                "old-job",
            )
            db.update_check_job(
                "old-job",
                status="paused_no_api",
                completed_count=1,
                total_count=2,
                last_username="@first",
            )

            plan = build_resume_plan(db, usernames)

            self.assertTrue(plan.is_resume)
            self.assertEqual(plan.pending_usernames, ["@second"])
            self.assertEqual(db.latest_check_job().input_usernames, usernames)

    def test_export_pending_usernames_keeps_original_order_and_skips_completed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            usernames = ["@first", "@skip_bot", "@second", "@third"]
            db.create_check_job("job-pending", len(usernames), input_usernames=usernames)
            db.insert_many(
                [
                    StatusRecord(
                        "@first",
                        "First",
                        "recently",
                        datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
                        None,
                        "last seen recently",
                    ),
                    StatusRecord(
                        "@skip_bot",
                        "",
                        "bot_username",
                        datetime(2026, 6, 15, 2, 1, tzinfo=timezone.utc),
                        None,
                        "机器人用户名，已经跳过",
                    ),
                ],
                "job-pending",
            )
            job = db.latest_check_job()

            result = export_pending_usernames(
                db,
                job,
                Path(td) / "latest_pending_users.csv",
            )

            self.assertEqual(result.count, 2)
            with result.latest_path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([row["用户名"] for row in rows], ["@second", "@third"])
            self.assertEqual([row["序号"] for row in rows], ["1", "2"])

    def test_task_risk_thresholds_and_estimates(self) -> None:
        self.assertEqual(risk_level_for_average(2000), "正常")
        self.assertEqual(risk_level_for_average(5000), "偏大")
        self.assertEqual(risk_level_for_average(10000), "高风险")
        self.assertEqual(risk_level_for_average(10001), "建议分批")

        profiles = [make_profile(index, f"api_{index}") for index in range(1, 12)]
        risk = calculate_task_risk(100000, profiles)

        self.assertEqual(risk.available_api_count, 11)
        self.assertEqual(risk.speed_per_minute, 220)
        self.assertEqual(risk.average_per_api, 9091)
        self.assertEqual(risk.risk_level, "高风险")

        serial_risk = calculate_task_risk(100000, profiles, parallel_account_limit=1)
        self.assertEqual(serial_risk.speed_per_minute, 20)
        self.assertEqual(serial_risk.average_per_api, 100000)

        concurrent_risk = calculate_task_risk(
            100000,
            profiles,
            rate_limit_seconds=CONCURRENT_AVERAGE_DELAY_SECONDS,
        )
        self.assertEqual(concurrent_risk.speed_per_minute, 88)

        custom_serial_risk = calculate_task_risk(
            100000,
            profiles,
            rate_limit_seconds=6,
            parallel_account_limit=1,
        )
        self.assertEqual(custom_serial_risk.speed_per_minute, 10)
        fastest_serial_risk = calculate_task_risk(
            100000,
            profiles,
            rate_limit_seconds=2,
            parallel_account_limit=1,
        )
        self.assertEqual(fastest_serial_risk.speed_per_minute, 30)
        custom_concurrent_risk = calculate_task_risk(
            100000,
            profiles,
            rate_limit_seconds=10,
        )
        self.assertEqual(custom_concurrent_risk.speed_per_minute, 66)
        fastest_concurrent_risk = calculate_task_risk(
            100000,
            profiles,
            rate_limit_seconds=2,
        )
        self.assertEqual(fastest_concurrent_risk.speed_per_minute, 330)

    def test_query_wait_settings_are_clamped_and_ordered(self) -> None:
        self.assertEqual(normalize_query_wait_settings(1, 1), (2, 2))
        self.assertEqual(normalize_query_wait_settings(11, 99), (10, 10))

    def test_query_wait_description_uses_fixed_seconds(self) -> None:
        self.assertEqual(
            query_wait_description("串行轮询", 2, 7),
            "当前轮询间隔：串行轮询，每次查询后等待 2 秒",
        )
        self.assertEqual(
            query_wait_description("并发轮询", 3, 10),
            "当前轮询间隔：并发轮询，每个账号每次查询后等待 10 秒",
        )

    def test_format_refresh_counts_includes_chinese_update_time(self) -> None:
        self.assertEqual(
            format_chinese_datetime(datetime(2026, 6, 17, 10, 25, 17)),
            "2026年6月17日 10:25:17",
        )
        counts = {
            "total": 170,
            LOGIN_OK: 170,
            LOGIN_UNKNOWN: 0,
            LOGIN_FAILED: 0,
            LOGIN_COOLDOWN: 50,
            "available": 120,
        }

        text = format_refresh_counts(counts, datetime(2026, 6, 17, 10, 25, 17))
        rerender_text = format_refresh_counts(counts, datetime(2026, 6, 17, 10, 25, 17))

        self.assertIn("账号登录状态刷新完成：", text)
        self.assertNotIn("API 账号登录状态刷新完成", text)
        self.assertIn("可用于检查：120。更新时间：2026年6月17日 10:25:17", text)
        self.assertEqual(text, rerender_text)

    def test_dashboard_status_helpers_share_task_state(self) -> None:
        running_job = {"status": "running"}
        stopping_job = {"status": "running", "stop_requested": True}
        paused_job = {"status": "paused_no_api"}

        self.assertEqual(overview_job_status(running_job), "运行中")
        self.assertEqual(dashboard_monitor_status(running_job), "运行中")
        self.assertEqual(overview_job_status(stopping_job), "正在终止")
        self.assertEqual(dashboard_monitor_status(stopping_job), "正在终止")
        self.assertEqual(overview_job_status(paused_job), "已暂停")
        self.assertEqual(dashboard_monitor_status(paused_job), "已暂停")

    def test_running_db_job_state_overrides_stale_state_hint_status(self) -> None:
        started_at = datetime(2026, 6, 17, 10, 25, 17, tzinfo=timezone.utc)
        job = CheckJobRecord(
            id="job-running",
            started_at=started_at,
            ended_at=None,
            status="running",
            total_count=100,
            completed_count=12,
            failed_count=1,
            skipped_bot_count=2,
            skipped_channel_count=3,
            last_username="@current",
            last_api_label="api_01",
            stop_requested=False,
            stop_reason="",
            export_note="",
            input_usernames=["@a", "@b"],
            process_id=123,
            heartbeat_at=started_at,
        )

        state = check_job_record_to_dashboard_state(
            job,
            {
                "id": "job-running",
                "status": "exception_paused",
                "execution_mode": "并发轮询",
                "active_workers": 5,
            },
        )

        self.assertEqual(state["status"], "running")
        self.assertEqual(overview_job_status(state), "运行中")
        self.assertEqual(dashboard_monitor_status(state), "运行中")
        self.assertEqual(state["current_username"], "@current")
        self.assertEqual(state["active_workers"], 5)

    def test_active_running_job_selection_ignores_stale_small_jobs(self) -> None:
        now = datetime(2026, 6, 17, 12, 0, 0, tzinfo=timezone.utc)
        rows = [
            {
                "id": "old-small",
                "started_at": "2026-06-15T17:48:18+00:00",
                "heartbeat_at": None,
                "latest_record_at": "2026-06-15T17:48:18+00:00",
                "total_count": 16,
            },
            {
                "id": "fresh-large",
                "started_at": "2026-06-17T11:00:00+00:00",
                "heartbeat_at": "2026-06-17T11:59:50+00:00",
                "latest_record_at": "2026-06-17T11:59:40+00:00",
                "total_count": 100000,
            },
        ]

        selected = select_active_running_job_row(rows, now)

        self.assertIsNotNone(selected)
        self.assertEqual(selected["id"], "fresh-large")

    def test_active_running_job_selection_ignores_only_stale_jobs(self) -> None:
        now = datetime(2026, 6, 17, 12, 0, 0, tzinfo=timezone.utc)
        rows = [
            {
                "id": "old-small",
                "started_at": "2026-06-15T17:48:18+00:00",
                "heartbeat_at": None,
                "latest_record_at": "2026-06-15T17:48:18+00:00",
                "total_count": 16,
            }
        ]

        self.assertIsNone(select_active_running_job_row(rows, now))

    def test_channel_entity_is_skipped_before_status_lookup(self) -> None:
        entity = Channel(id=1, title="Telegram News", photo=None, date=None, broadcast=True)

        self.assertTrue(is_channel_username_entity(entity))

    def test_public_profile_user_without_status_is_channel_username(self) -> None:
        entity = User(id=1, first_name="Public", verified=True, status=None)

        self.assertTrue(is_channel_username_entity(entity))

    def test_regular_user_with_status_is_not_channel_username(self) -> None:
        entity = User(id=1, first_name="Normal", status=UserStatusRecently())

        self.assertFalse(is_channel_username_entity(entity))

    def test_regular_hidden_user_without_public_markers_is_not_channel_username(self) -> None:
        entity = User(id=1, first_name="Hidden", status=None)

        self.assertFalse(is_channel_username_entity(entity))

    def test_is_bot_username_detects_common_bot_patterns(self) -> None:
        self.assertTrue(is_bot_username("@zbzhushou_bot"))
        self.assertTrue(is_bot_username("@xxx_bot"))
        self.assertTrue(is_bot_username("@xxxbot"))
        self.assertTrue(is_bot_username("@Test_Bot"))
        self.assertTrue(is_bot_username("@abcBOT"))
        self.assertFalse(is_bot_username("@robotics_user"))
        self.assertFalse(is_bot_username("@foo_bot_user"))

    def test_check_once_can_stop_after_current_username(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            stop = {"requested": False}

            def progress(event, index, total, username, record):
                if event == "after":
                    stop["requested"] = True

            records = asyncio.run(
                check_once(
                    ["@first_bot", "@second_bot"],
                    db,
                    "unused",
                    0,
                    "",
                    progress=progress,
                    stop_requested=lambda: stop["requested"],
                )
            )

            self.assertEqual([record.username for record in records], ["@first_bot"])
            self.assertEqual(len(db.latest()), 1)

    def test_shared_stop_request_is_read_from_file_and_db(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cwd = os.getcwd()
            os.chdir(td)
            try:
                db_path = Path("status.sqlite3")
                db = StatusDatabase(db_path)
                db.create_check_job("job-stop", 2)

                request_stop(db_path, "job-stop", "测试停止", "test")

                self.assertTrue(is_stop_requested(db_path, "job-stop"))
                self.assertTrue(db.get_check_job("job-stop").stop_requested)

                clear_stop_request("job-stop")
                self.assertTrue(is_stop_requested(db_path, "job-stop"))
            finally:
                os.chdir(cwd)

    def test_sync_job_counts_from_records_keeps_export_counts_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            usernames = ["@first", "@second", "@third"]
            db.create_check_job("job-counts", len(usernames), input_usernames=usernames)
            db.insert_many(
                [
                    StatusRecord("@first", "", "recently", datetime.now(timezone.utc), None, ""),
                    StatusRecord("@second", "", "recently", datetime.now(timezone.utc), None, ""),
                ],
                "job-counts",
            )
            db.update_check_job("job-counts", status="stopped", completed_count=1)

            synced = sync_job_counts_from_records(db, db.get_check_job("job-counts"))

            self.assertEqual(synced.completed_count, 2)
            pending = export_pending_usernames(
                db,
                synced,
                latest_path=Path(td) / "latest_pending_users.csv",
            )
            self.assertEqual(pending.count, 1)

    def test_auto_export_job_writes_latest_and_pending_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cwd = os.getcwd()
            os.chdir(td)
            try:
                db = StatusDatabase("status.sqlite3")
                db.create_check_job(
                    "job-auto-export",
                    2,
                    input_usernames=["@first", "@second"],
                )
                db.insert_many(
                    [
                        StatusRecord(
                            "@first",
                            "",
                            "recently",
                            datetime.now(timezone.utc),
                            None,
                            "",
                        )
                    ],
                    "job-auto-export",
                )
                db.update_check_job("job-auto-export", status="completed")

                message = dashboard.auto_export_job(db, "job-auto-export", "检查正常完成")

                self.assertIn("已自动导出最新 CSV", message)
                self.assertTrue(Path("exports/latest_status.csv").exists())
                self.assertTrue(Path("exports/latest_pending_users.csv").exists())
                with Path("exports/latest_pending_users.csv").open(encoding="utf-8-sig") as f:
                    rows = list(csv.DictReader(f))
                self.assertEqual([row["用户名"] for row in rows], ["@second"])
            finally:
                os.chdir(cwd)

    def test_result_preview_limits_large_detail_table(self) -> None:
        records = [
            StatusRecord(
                f"@user{index}",
                "",
                "recently",
                datetime.now(timezone.utc),
                None,
                "",
            )
            for index in range(100_000)
        ]

        preview = preview_result_records(records)

        self.assertEqual(len(preview), dashboard.RESULT_TABLE_PREVIEW_LIMIT)
        self.assertEqual(preview[0].username, "@user0")
        self.assertEqual(preview[-1].username, "@user999")

    def test_prepare_job_for_export_marks_stale_running_job_interrupted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = StatusDatabase(Path(td) / "status.sqlite3")
            db.create_check_job("job-stale", 2, input_usernames=["@first", "@second"])
            db.insert_many(
                [StatusRecord("@first", "", "recently", datetime.now(timezone.utc), None, "")],
                "job-stale",
            )
            db.update_check_job(
                "job-stale",
                heartbeat_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )

            job = prepare_job_for_export(db, db.get_check_job("job-stale"))

            self.assertEqual(job.status, "exception_paused")
            self.assertEqual(job.completed_count, 1)

    def test_concurrent_check_writes_records_and_job_state(self) -> None:
        class FakeClient:
            def __init__(self, session, api_id, api_hash, phone=None, *args, **kwargs):
                self.label = session

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def lookup_status(self, username, sleep_on_flood_wait=False):
                return type(
                    "Lookup",
                    (),
                    {
                        "username": username,
                        "display_name": username.strip("@"),
                        "classified": ClassifiedStatus("recently", None, "last seen recently"),
                        "error": "",
                    },
                )()

        original_client = concurrent_checker.TelegramStatusClient
        concurrent_checker.TelegramStatusClient = FakeClient
        try:
            with tempfile.TemporaryDirectory() as td:
                db = StatusDatabase(Path(td) / "status.sqlite3")
                store = ApiProfileStore(Path(td) / "status.sqlite3")
                records = asyncio.run(
                    concurrent_checker.run_concurrent_check(
                        ["@first", "@skip_bot", "@second"],
                        db,
                        [make_profile(1, "api_01"), make_profile(2, "api_02")],
                        store,
                        per_api_delay_seconds=0,
                        job_id="job-concurrent",
                    )
                )
                latest_job = db.latest_check_job()

                self.assertEqual(len(records), 3)
                self.assertEqual(len(db.latest()), 3)
                self.assertIsNotNone(latest_job)
                self.assertEqual(latest_job.status, "completed")
                self.assertEqual(latest_job.completed_count, 3)
                self.assertEqual(latest_job.skipped_bot_count, 1)
        finally:
            concurrent_checker.TelegramStatusClient = original_client

    def test_serial_profile_pool_retries_query_failure_with_other_account(self) -> None:
        calls: list[str] = []

        class FakeClient:
            def __init__(self, session, api_id, api_hash, phone=None, *args, **kwargs):
                self.session = session

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def lookup_status(self, username, sleep_on_flood_wait=False):
                calls.append(self.session)
                if self.session == "session_1":
                    return type(
                        "Lookup",
                        (),
                        {
                            "username": username,
                            "display_name": "",
                            "classified": ClassifiedStatus("unknown", None, "unstable"),
                            "error": "unexpected lookup error: temporary network",
                        },
                    )()
                return type(
                    "Lookup",
                    (),
                    {
                        "username": username,
                        "display_name": username.strip("@"),
                        "classified": ClassifiedStatus("recently", None, "last seen recently"),
                        "error": "",
                    },
                )()

        original_client = telegram_client.TelegramStatusClient
        telegram_client.TelegramStatusClient = FakeClient
        try:
            with tempfile.TemporaryDirectory() as td:
                db = StatusDatabase(Path(td) / "status.sqlite3")
                store = ApiProfileStore(Path(td) / "status.sqlite3")
                records = asyncio.run(
                    check_once(
                        ["@retry"],
                        db,
                        "",
                        0,
                        "",
                        api_profiles=[make_profile(1, "api_01"), make_profile(2, "api_02")],
                        profile_store=store,
                        delay=0,
                        api_min_interval=0,
                    )
                )

            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].error, "")
            self.assertEqual(records[0].api_label, "api_02")
            self.assertEqual(calls, ["session_1", "session_2"])
        finally:
            telegram_client.TelegramStatusClient = original_client

    def test_concurrent_resume_keeps_original_total_and_completed_count(self) -> None:
        class FakeClient:
            def __init__(self, session, api_id, api_hash, phone=None, *args, **kwargs):
                self.label = session

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def lookup_status(self, username, sleep_on_flood_wait=False):
                return type(
                    "Lookup",
                    (),
                    {
                        "username": username,
                        "display_name": username.strip("@"),
                        "classified": ClassifiedStatus("recently", None, "last seen recently"),
                        "error": "",
                    },
                )()

        original_client = concurrent_checker.TelegramStatusClient
        concurrent_checker.TelegramStatusClient = FakeClient
        try:
            with tempfile.TemporaryDirectory() as td:
                db = StatusDatabase(Path(td) / "status.sqlite3")
                store = ApiProfileStore(Path(td) / "status.sqlite3")

                records = asyncio.run(
                    concurrent_checker.run_concurrent_check(
                        ["@second"],
                        db,
                        [make_profile(1, "api_01")],
                        store,
                        per_api_delay_seconds=0,
                        job_id="job-resume",
                        total_count=2,
                        completed_count=1,
                        input_usernames=["@first", "@second"],
                    )
                )
                latest_job = db.latest_check_job()

                self.assertEqual([record.username for record in records], ["@second"])
                self.assertIsNotNone(latest_job)
                self.assertEqual(latest_job.total_count, 2)
                self.assertEqual(latest_job.completed_count, 2)
                self.assertEqual(latest_job.input_usernames, ["@first", "@second"])
        finally:
            concurrent_checker.TelegramStatusClient = original_client

    def test_concurrent_check_retries_query_failure_with_other_account(self) -> None:
        calls: list[str] = []

        class FakeClient:
            failed_once = False

            def __init__(self, session, api_id, api_hash, phone=None, *args, **kwargs):
                self.session = session

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def lookup_status(self, username, sleep_on_flood_wait=False):
                calls.append(self.session)
                if not type(self).failed_once:
                    type(self).failed_once = True
                    return type(
                        "Lookup",
                        (),
                        {
                            "username": username,
                            "display_name": "",
                            "classified": ClassifiedStatus("unknown", None, "unstable"),
                            "error": "unexpected lookup error: temporary network",
                        },
                    )()
                return type(
                    "Lookup",
                    (),
                    {
                        "username": username,
                        "display_name": username.strip("@"),
                        "classified": ClassifiedStatus("recently", None, "last seen recently"),
                        "error": "",
                    },
                )()

        original_client = concurrent_checker.TelegramStatusClient
        concurrent_checker.TelegramStatusClient = FakeClient
        try:
            with tempfile.TemporaryDirectory() as td:
                db = StatusDatabase(Path(td) / "status.sqlite3")
                store = ApiProfileStore(Path(td) / "status.sqlite3")
                records = asyncio.run(
                    concurrent_checker.run_concurrent_check(
                        ["@retry"],
                        db,
                        [make_profile(1, "api_01"), make_profile(2, "api_02")],
                        store,
                        per_api_delay_seconds=0,
                        job_id="job-concurrent-retry",
                    )
                )
                latest_job = db.latest_check_job()

            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].error, "")
            self.assertGreaterEqual(len(set(calls)), 2)
            self.assertIsNotNone(latest_job)
            self.assertEqual(latest_job.failed_count, 0)
        finally:
            concurrent_checker.TelegramStatusClient = original_client

    def test_invalid_username_error_is_not_query_failure_count(self) -> None:
        record = StatusRecord(
            "@missing",
            "",
            "invalid_username",
            datetime(2026, 6, 15, 2, tzinfo=timezone.utc),
            None,
            "invalid",
            "lookup failed: missing",
        )

        self.assertFalse(is_query_failure_record(record))

    def test_api_round_robin_pool_cycles_in_order(self) -> None:
        pool = ApiRoundRobinPool(
            [make_profile(1, "api_01"), make_profile(2, "api_02"), make_profile(3, "api_03")]
        )

        labels = [pool.next_profile().label for _ in range(5)]

        self.assertEqual(labels, ["api_01", "api_02", "api_03", "api_01", "api_02"])

    def test_api_round_robin_pool_removes_flood_wait_profile(self) -> None:
        pool = ApiRoundRobinPool([make_profile(1, "api_01"), make_profile(2, "api_02")])

        first = pool.next_profile()
        pool.remove(first)

        self.assertEqual(pool.next_profile().label, "api_02")
        self.assertEqual(pool.next_profile().label, "api_02")

    def test_concurrent_delay_range_is_randomized_within_bounds(self) -> None:
        values = [next_query_delay_seconds((5.0, 10.0)) for _ in range(20)]

        self.assertTrue(all(5.0 <= value <= 10.0 for value in values))
        self.assertEqual(next_query_delay_seconds(3.0), 3.0)

    def test_format_thai_time_outputs_readable_local_time(self) -> None:
        value = datetime(2026, 6, 15, 2, 38, 5, tzinfo=timezone.utc)

        self.assertEqual(format_thai_time(value), "2026-06-15 09:38:05")

    def test_offline_today_displays_recent_exact_time(self) -> None:
        record = StatusRecord(
            "@pcaug",
            "",
            "offline",
            datetime(2026, 6, 15, 4, tzinfo=timezone.utc),
            datetime(2026, 6, 15, 1, 9, tzinfo=timezone.utc),
            "offline",
        )

        self.assertEqual(display_category(record), RECENT_EXACT_CATEGORY)
        self.assertEqual(display_description(record), "最近在线于今天 08:09")
        self.assertEqual(display_final_status(record), "今天")

    def test_offline_yesterday_displays_recent_exact_time(self) -> None:
        record = StatusRecord(
            "@vadw1456",
            "",
            "offline",
            datetime(2026, 6, 15, 4, tzinfo=timezone.utc),
            datetime(2026, 6, 14, 8, 31, tzinfo=timezone.utc),
            "offline",
        )

        self.assertEqual(display_category(record), RECENT_EXACT_CATEGORY)
        self.assertEqual(display_description(record), "最近在线于昨天 15:31")
        self.assertEqual(display_final_status(record), "昨天")

    def test_offline_older_displays_history_exact_time(self) -> None:
        record = StatusRecord(
            "@jing55eacee346d465ae",
            "",
            "offline",
            datetime(2026, 6, 15, 4, tzinfo=timezone.utc),
            datetime(2026, 5, 5, 14, 19, tzinfo=timezone.utc),
            "offline",
        )

        self.assertEqual(display_category(record), HISTORY_EXACT_CATEGORY)
        self.assertEqual(display_description(record), "最近在线于 2026-05-05 21:19")
        self.assertEqual(display_final_status(record), "最近在线于 2026")

    def test_last_month_displays_long_ago(self) -> None:
        record = StatusRecord(
            "@zzwredede",
            "",
            "last_month",
            datetime(2026, 6, 15, 4, tzinfo=timezone.utc),
            None,
            "long time ago",
        )

        self.assertEqual(display_description(record), LONG_AGO_DESCRIPTION)
        self.assertEqual(display_final_status(record), LONG_AGO_CATEGORY)

    def test_hidden_status_unavailable_displays_long_ago(self) -> None:
        record = StatusRecord(
            "@zzwredede",
            "",
            "hidden",
            datetime(2026, 6, 15, 4, tzinfo=timezone.utc),
            None,
            "status unavailable",
        )

        self.assertEqual(display_description(record), LONG_AGO_DESCRIPTION)
        self.assertEqual(display_final_status(record), LONG_AGO_CATEGORY)

    def test_import_usernames_from_txt_normalizes_and_deduplicates(self) -> None:
        file_obj = io.BytesIO("telegram\n@telegram\n durov \n\n".encode("utf-8"))

        usernames = import_usernames("users.txt", file_obj)

        self.assertEqual(usernames, ["@telegram", "@durov"])

    def test_save_usernames_csv_writes_username_column(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "users.csv"
            save_usernames_csv(["@telegram", "@durov"], path)

            self.assertEqual(load_usernames(path), ["@telegram", "@durov"])

    def test_api_profile_rows_adds_display_only_sequence(self) -> None:
        rows = api_profile_rows([make_profile(10, "api_b"), make_profile(11, "api_a")])

        self.assertEqual([row["序号"] for row in rows], ["1", "2"])
        self.assertEqual(
            list(rows[0].keys()),
            [
                "序号",
                "状态",
                "账号名称",
                "账号类型",
                "手机号",
                "是否启用",
                "登录状态",
                "会话文件名",
                "StringSession",
                "API密钥",
                "最近使用时间",
                "冷却到期时间",
                "备注",
            ],
        )

    def test_api_profile_rows_expands_missing_session_note(self) -> None:
        profile = make_profile(10, "api_missing")
        profile = ApiProfile(
            id=profile.id,
            label=profile.label,
            api_id=profile.api_id,
            api_hash=profile.api_hash,
            phone=profile.phone,
            session_name="telegram_status_api_missing",
            enabled=profile.enabled,
            login_status=LOGIN_UNKNOWN,
            last_used_at=profile.last_used_at,
            cooldown_until=profile.cooldown_until,
            note="session 文件不存在",
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )

        rows = api_profile_rows([profile])

        self.assertIn("当前检查会话文件：telegram_status_api_missing.session", rows[0]["备注"])
        self.assertIn("请重新登录", rows[0]["备注"])

    def test_string_session_profile_is_displayed_masked(self) -> None:
        profile = make_profile(12, "string_api")
        profile = ApiProfile(
            id=profile.id,
            label=profile.label,
            api_id=profile.api_id,
            api_hash=profile.api_hash,
            phone="",
            session_name="StringSession",
            enabled=profile.enabled,
            login_status=profile.login_status,
            last_used_at=profile.last_used_at,
            cooldown_until=profile.cooldown_until,
            note=profile.note,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
            account_type="string_session",
            string_session="1AQAabcdefx9K2",
        )

        rows = api_profile_rows([profile])

        self.assertEqual(rows[0]["账号类型"], "StringSession")
        self.assertEqual(rows[0]["手机号"], "-")
        self.assertEqual(rows[0]["会话文件名"], "StringSession")
        self.assertEqual(rows[0]["StringSession"], "1AQA****x9K2")
        self.assertNotIn("abcdef", str(rows[0]))

    def test_store_adds_string_session_profile_with_new_type(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ApiProfileStore(Path(td) / "status.sqlite3")

            profile_id = store.add_string_session_profile(
                "字符串账号",
                123,
                "hashhash",
                " 1AQAabcdefx9K2 ",
                "备注",
            )
            profile = store.get(profile_id)

            self.assertIsNotNone(profile)
            self.assertEqual(profile.account_type, "string_session")
            self.assertEqual(profile.phone, "")
            self.assertEqual(profile.session_name, "StringSession")
            self.assertEqual(profile.string_session, "1AQAabcdefx9K2")

    def test_parse_string_session_zip_skips_invalid_and_duplicates(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("account_01.txt", "\nSESSION_A\n")
            archive.writestr("nested/tg001.txt", "SESSION_B\n")
            archive.writestr("nested/tg001 copy.txt", "SESSION_C\n")
            archive.writestr("duplicate.txt", "SESSION_A\n")
            archive.writestr("existing.txt", "SESSION_EXISTING\n")
            archive.writestr("empty.txt", "\n\n")
            archive.writestr("readme.md", "ignored")
            archive.writestr("../escape.txt", "SESSION_ESCAPE")

        result = parse_string_session_zip(
            buffer.getvalue(),
            existing_sessions={"SESSION_EXISTING"},
            existing_labels={"tg001"},
        )

        self.assertEqual(result["duplicate"], 2)
        self.assertEqual(result["invalid"], 2)
        self.assertEqual(result["non_txt"], 1)
        self.assertEqual(
            result["items"],
            [
                ("account_01", "SESSION_A"),
                ("tg001_2", "SESSION_B"),
                ("tg001 copy", "SESSION_C"),
            ],
        )

    def test_parse_session_import_zip_reads_json_session_pairs(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "12546483446.json",
                '{"api_id": 12345, "api_hash": "hash123", "phone": "+12546483446", "app_title": "Demo"}',
            )
            archive.writestr("12546483446.session", b"session-bytes")
            archive.writestr("string_01.txt", "STRING_SESSION_A\n")
            archive.writestr("missing_session.json", '{"api_id": 1, "api_hash": "h"}')
            archive.writestr("orphan.session", b"orphan")
            archive.writestr("readme.md", "ignored")

        result = parse_session_import_zip(
            buffer.getvalue(),
            existing_string_sessions=set(),
            existing_labels={"+12546483446"},
            existing_session_names={"sessions/12546483446"},
        )

        self.assertEqual(result["unsupported"], 1)
        self.assertEqual(result["invalid"], 2)
        self.assertEqual(result["string_items"], [("string_01", "STRING_SESSION_A")])
        self.assertEqual(len(result["session_items"]), 1)
        session_item = result["session_items"][0]
        self.assertEqual(session_item["label"], "+12546483446_2")
        self.assertEqual(session_item["api_id"], 12345)
        self.assertEqual(session_item["api_hash"], "hash123")
        self.assertEqual(session_item["phone"], "+12546483446")
        self.assertEqual(session_item["session_name"], "12546483446_2")
        self.assertEqual(session_item["session_bytes"], b"session-bytes")
        self.assertIn("app_title=Demo", session_item["note"])

    def test_zip_import_api_fields_only_required_for_pure_string_session_zip(self) -> None:
        self.assertFalse(zip_import_requires_manual_api_fields(True, False))
        self.assertFalse(zip_import_requires_manual_api_fields(True, True))
        self.assertTrue(zip_import_requires_manual_api_fields(False, True))

        self.assertFalse(zip_import_should_block_without_api([object()], [object()], "", ""))
        self.assertTrue(zip_import_should_block_without_api([], [object()], "", ""))
        self.assertFalse(zip_import_should_block_without_api([], [object()], "123", "hash"))

    def test_save_imported_session_file_writes_to_sessions_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            original_dir = dashboard.IMPORTED_SESSIONS_DIR
            dashboard.IMPORTED_SESSIONS_DIR = Path(td) / "sessions"
            try:
                session_name = save_imported_session_file("12546483446", b"session-bytes")

                self.assertEqual(session_name, str(Path(td) / "sessions" / "12546483446"))
                self.assertEqual(
                    (Path(td) / "sessions" / "12546483446.session").read_bytes(),
                    b"session-bytes",
                )
            finally:
                dashboard.IMPORTED_SESSIONS_DIR = original_dir

    def test_rename_profile_updates_label_session_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_cwd = Path.cwd()
            os.chdir(td)
            try:
                store = ApiProfileStore(Path(td) / "status.sqlite3")
                profile_id = store.add_profile(
                    "土豆1",
                    123,
                    "hashhash",
                    "+10000000000",
                    "telegram_status_土豆1",
                )
                Path("telegram_status_土豆1.session").write_text("session", encoding="utf-8")

                updated, message = store.rename_profile(profile_id, " 土豆A ")

                self.assertEqual(updated.label, "土豆A")
                self.assertEqual(updated.session_name, "telegram_status_土豆A")
                self.assertIn("session 文件已同步重命名", message)
                self.assertFalse(Path("telegram_status_土豆1.session").exists())
                self.assertTrue(Path("telegram_status_土豆A.session").exists())
            finally:
                os.chdir(old_cwd)

    def test_rename_profile_does_not_overwrite_existing_session_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_cwd = Path.cwd()
            os.chdir(td)
            try:
                store = ApiProfileStore(Path(td) / "status.sqlite3")
                profile_id = store.add_profile(
                    "土豆1",
                    123,
                    "hashhash",
                    "+10000000000",
                    "telegram_status_土豆1",
                )
                Path("telegram_status_土豆1.session").write_text("old", encoding="utf-8")
                Path("telegram_status_土豆A.session").write_text("new", encoding="utf-8")

                with self.assertRaisesRegex(FileExistsError, "新会话文件名已存在"):
                    store.rename_profile(profile_id, "土豆A")

                profile = store.get(profile_id)
                self.assertIsNotNone(profile)
                self.assertEqual(profile.label, "土豆1")
                self.assertEqual(profile.session_name, "telegram_status_土豆1")
                self.assertEqual(Path("telegram_status_土豆1.session").read_text(), "old")
                self.assertEqual(Path("telegram_status_土豆A.session").read_text(), "new")
            finally:
                os.chdir(old_cwd)

    def test_rename_profile_validates_label(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ApiProfileStore(Path(td) / "status.sqlite3")
            profile_id = store.add_profile(
                "土豆1",
                123,
                "hashhash",
                "+10000000000",
                "telegram_status_土豆1",
            )
            store.add_profile(
                "土豆2",
                456,
                "hashhash",
                "+10000000001",
                "telegram_status_土豆2",
            )

            with self.assertRaisesRegex(ValueError, "不能为空"):
                store.rename_profile(profile_id, "   ")
            with self.assertRaisesRegex(ValueError, "已存在"):
                store.rename_profile(profile_id, "土豆2")
            with self.assertRaisesRegex(ValueError, "路径危险字符"):
                store.rename_profile(profile_id, "土豆/A")

    def test_manual_selection_rejects_not_logged_in_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ApiProfileStore(Path(td) / "status.sqlite3")
            profile_id = store.add_profile(
                "土豆未登录",
                123,
                "hashhash",
                "+10000000000",
                "telegram_status_土豆未登录",
            )
            store.update_login_status(profile_id, LOGIN_UNKNOWN, "session 文件不存在")

            with self.assertRaisesRegex(ConfigError, "账号 土豆未登录 未登录，不能用于检查"):
                validate_selected_profiles_for_check(store, [profile_id])


def make_profile(profile_id: int, label: str) -> ApiProfile:
    now = datetime(2026, 6, 15, 2, tzinfo=timezone.utc)
    return ApiProfile(
        id=profile_id,
        label=label,
        api_id=1000 + profile_id,
        api_hash="hash",
        phone="+10000000000",
        session_name=f"session_{profile_id}",
        enabled=True,
        login_status="已登录",
        last_used_at=None,
        cooldown_until=None,
        note="",
        created_at=now,
        updated_at=now,
    )


if __name__ == "__main__":
    unittest.main()
