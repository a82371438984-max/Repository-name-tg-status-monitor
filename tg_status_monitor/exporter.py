from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .db import CheckJobRecord, StatusRecord, StatusDatabase

HIDDEN_CATEGORY = "隐私隐藏"
HIDDEN_DESCRIPTION = "Telegram 隐私限制，无法获取精确最后在线时间"
INVALID_USERNAME_CATEGORY = "无效用户名"
RECENT_EXACT_CATEGORY = "最近具体时间在线"
HISTORY_EXACT_CATEGORY = "历史具体时间在线"
INVALID_USERNAME_DESCRIPTION = (
    "Telegram 无法解析该用户名，可能不存在、已改名或不是公开用户名"
)
BOT_USERNAME_DESCRIPTION = "该账号是机器人用户名，不支持在线状态查询"
BOT_USERNAME_ERROR = "机器人用户名，已跳过在线状态检查"
CHANNEL_USERNAME_CATEGORY = "频道用户名"
CHANNEL_USERNAME_DESCRIPTION = "频道用户名，已经跳过"
LONG_AGO_CATEGORY = "很久没上线"
LONG_AGO_DESCRIPTION = "Telegram 显示该账号很久没上线，无法获取精确最后在线时间"
INVALID_USERNAME_ERROR = "Telegram 无法解析该用户名，可能不存在、已改名或不是公开用户名"
DEFAULT_EXPORT_PATH = Path("exports/latest_status.csv")
EXPORT_DIR = Path("exports")
THAI_TZ = ZoneInfo("Asia/Bangkok")
CATEGORY_LABELS = {
    "online": "在线",
    "recently": "最近在线",
    "last_week": "一周内在线",
    "last_month": LONG_AGO_CATEGORY,
    "offline": "离线",
    "hidden": HIDDEN_CATEGORY,
    "invalid_username": INVALID_USERNAME_CATEGORY,
    "bot_username": INVALID_USERNAME_CATEGORY,
    "channel_username": CHANNEL_USERNAME_CATEGORY,
    "unknown": "未知",
}
RAW_STATUS_LABELS = {
    "online": "在线",
    "offline": "离线",
    "recently": "最近在线",
    "last_week": "一周内在线",
    "last_month": LONG_AGO_CATEGORY,
    "hidden": HIDDEN_CATEGORY,
    "unknown": "未知",
    "invalid_username": INVALID_USERNAME_CATEGORY,
    "bot_username": "机器人账号",
    "channel_username": CHANNEL_USERNAME_CATEGORY,
}
DESCRIPTION_LABELS = {
    "online": "当前在线",
    "recently": "最近在线，Telegram 未提供精确最后在线时间",
    "last_week": "一周内在线，Telegram 未提供精确最后在线时间",
    "last_month": LONG_AGO_DESCRIPTION,
    "offline": "已离线",
    "unknown": "无法判断状态",
}
CSV_FIELDNAMES = [
    "用户名",
    "昵称",
    "状态分类",
    "最近7天在线",
    "最后在线时间",
    "检查时间",
    "使用账号",
    "说明",
    "错误信息",
]


@dataclass(frozen=True)
class ExportResult:
    path: Path
    latest_path: Path
    timestamp_path: Path
    count: int
    job_status: str = ""
    job_note: str = ""


def export_records(
    records: list[StatusRecord],
    output_path: str | Path = DEFAULT_EXPORT_PATH,
    job: CheckJobRecord | None = None,
    account_display_map: dict[int, str] | None = None,
) -> ExportResult:
    path = Path(output_path)
    timestamp_path = timestamped_export_path(len(records), EXPORT_DIR)
    latest_path = DEFAULT_EXPORT_PATH
    if job is None:
        try:
            job = StatusDatabase("telegram_status.sqlite3").latest_data_job()
        except Exception:
            job = None

    written: set[Path] = set()
    if account_display_map is None:
        account_display_map = load_account_display_map()
    for target in [path, latest_path, timestamp_path]:
        resolved = target
        if resolved in written:
            continue
        write_csv(records, resolved, job, account_display_map)
        written.add(resolved)

    return ExportResult(
        path=timestamp_path,
        latest_path=latest_path,
        timestamp_path=timestamp_path,
        count=len(records),
        job_status=display_job_status(job) if job else "",
        job_note=job.export_note if job else "",
    )


def write_csv(
    records: list[StatusRecord],
    path: Path,
    job: CheckJobRecord | None = None,
    account_display_map: dict[int, str] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=CSV_FIELDNAMES,
        )
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    "用户名": record.username,
                    "昵称": record.display_name,
                    "状态分类": display_final_status(record),
                    "最近7天在线": "是" if is_recent_7_days_record(record) else "",
                    "最后在线时间": format_thai_time(record.last_seen_at),
                    "检查时间": format_thai_time(record.checked_at),
                    "使用账号": display_account_for_record(record, account_display_map),
                    "说明": display_description(record),
                    "错误信息": display_error(record),
                }
            )
        if job is not None:
            writer.writerow({})
            writer.writerow({"用户名": "检查任务状态", "昵称": display_job_status(job)})
            data_file_name = getattr(job, "data_file_name", "") or "users.csv"
            writer.writerow({"用户名": "数据文件", "昵称": data_file_name})
            writer.writerow({"用户名": "最后检查用户名", "昵称": job.last_username})
            writer.writerow({"用户名": "最后使用API", "昵称": job.last_api_label})
            writer.writerow({"用户名": "已完成数量", "昵称": str(job.completed_count)})
            writer.writerow({"用户名": "总数量", "昵称": str(job.total_count)})
            writer.writerow(
                {
                    "用户名": "剩余数量",
                    "昵称": str(max(job.total_count - job.completed_count, 0)),
                }
            )
            writer.writerow({"用户名": "有效用户名", "昵称": str(valid_username_count(records))})
            writer.writerow({"用户名": "最近7天在线", "昵称": str(recent_7_days_count(records))})
            if job.ended_at and job.status != "completed":
                writer.writerow({"用户名": "终止时间", "昵称": format_thai_time(job.ended_at)})
            if job.stop_reason:
                writer.writerow({"用户名": "终止原因", "昵称": job.stop_reason})


def display_account_for_record(
    record: StatusRecord,
    account_display_map: dict[int, str] | None = None,
) -> str:
    if record.api_profile_id is not None and account_display_map:
        value = account_display_map.get(record.api_profile_id)
        if value:
            return value
    return record.api_label


def load_account_display_map(db_path: str | Path = "telegram_status.sqlite3") -> dict[int, str]:
    try:
        from .api_profiles import ApiProfileStore

        profiles = ApiProfileStore(db_path).list_profiles()
    except Exception:
        return {}
    result: dict[int, str] = {}
    for profile in profiles:
        result[profile.id] = profile.phone.strip() or profile.label
    return result


def display_category(record: StatusRecord) -> str:
    exact_category = offline_exact_category(record)
    if exact_category:
        return exact_category
    return CATEGORY_LABELS.get(record.status, record.status)


def display_raw_status(record: StatusRecord) -> str:
    return RAW_STATUS_LABELS.get(record.status, display_category(record))


def display_final_status(record: StatusRecord) -> str:
    description = display_description(record)
    if "最近在线，Telegram 未提供精确最后在线时间" in description:
        return "最近在线"
    if LONG_AGO_DESCRIPTION in description:
        return LONG_AGO_CATEGORY
    if HIDDEN_DESCRIPTION in description:
        return HIDDEN_CATEGORY
    if description.startswith("最近在线于今天 "):
        return "今天"
    if description.startswith("最近在线于昨天 "):
        return "昨天"
    if description.startswith("最近在线于 "):
        parts = description.split()
        if len(parts) >= 2 and len(parts[1]) >= 4:
            return f"最近在线于 {parts[1][:4]}"
        return description
    if INVALID_USERNAME_DESCRIPTION in description:
        return INVALID_USERNAME_CATEGORY
    if BOT_USERNAME_DESCRIPTION in description:
        return "机器人账号"
    if CHANNEL_USERNAME_DESCRIPTION in description:
        return CHANNEL_USERNAME_CATEGORY
    if "当前在线" in description:
        return "当前在线"
    return display_category(record)


def display_summary_category(record: StatusRecord) -> str:
    final_status = display_final_status(record)
    if final_status == "当前在线":
        return "在线"
    if final_status in {"最近在线", "一周内在线"}:
        return "最近在线"
    if final_status == "今天":
        return "今天"
    if final_status == "昨天":
        return "昨天"
    if final_status == LONG_AGO_CATEGORY:
        return LONG_AGO_CATEGORY
    if final_status.startswith("最近在线于 "):
        return HISTORY_EXACT_CATEGORY
    if final_status == HIDDEN_CATEGORY:
        return HIDDEN_CATEGORY
    if final_status in {INVALID_USERNAME_CATEGORY, "机器人账号"}:
        return INVALID_USERNAME_CATEGORY
    if final_status == CHANNEL_USERNAME_CATEGORY:
        return CHANNEL_USERNAME_CATEGORY
    if final_status == "未知":
        return "未知"
    return display_category(record)


def valid_username_count(records: list[StatusRecord]) -> int:
    total = len(records)
    long_ago = 0
    invalid_username = 0
    bot_username = 0
    channel_username = 0
    for record in records:
        category = display_summary_category(record)
        if category == LONG_AGO_CATEGORY:
            long_ago += 1
        elif record.status == "bot_username":
            bot_username += 1
        elif category == INVALID_USERNAME_CATEGORY:
            invalid_username += 1
        elif category == CHANNEL_USERNAME_CATEGORY:
            channel_username += 1
    return max(total - long_ago - invalid_username - bot_username - channel_username, 0)


def recent_7_days_count(records: list[StatusRecord]) -> int:
    count = 0
    seen_usernames: set[str] = set()
    for record in records:
        if record.username in seen_usernames:
            continue
        if is_recent_7_days_record(record):
            seen_usernames.add(record.username)
            count += 1
    return max(count, 0)


def is_recent_7_days_record(record: StatusRecord) -> bool:
    final_status = display_final_status(record)
    if final_status in {"当前在线", "在线", "最近在线", "今天", "昨天"}:
        return True
    last_seen_at = record.last_seen_at or parse_recent_seen_from_description(
        display_description(record),
        record.checked_at,
    ) or parse_recent_seen_from_description(
        record.detail,
        record.checked_at,
    )
    if last_seen_at is None:
        return False
    checked_at = ensure_aware(record.checked_at)
    last_seen_at = ensure_aware(last_seen_at)
    delta = checked_at - last_seen_at
    return timedelta(0) <= delta <= timedelta(hours=168)


def parse_recent_seen_from_description(
    description: str,
    checked_at: datetime,
) -> datetime | None:
    prefix = "最近在线于 "
    if not description.startswith(prefix):
        return None
    value = description[len(prefix) :].strip()
    if value.startswith("今天 "):
        time_part = value.split(" ", 1)[1]
        base = thai_datetime(checked_at)
        if base is None:
            return None
        return parse_time_on_date(base, time_part)
    if value.startswith("昨天 "):
        time_part = value.split(" ", 1)[1]
        base = thai_datetime(checked_at)
        if base is None:
            return None
        return parse_time_on_date(base - timedelta(days=1), time_part)
    for fmt, length in (("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d %H:%M:%S", 19)):
        try:
            parsed = datetime.strptime(value[:length], fmt)
            return parsed.replace(tzinfo=THAI_TZ)
        except ValueError:
            continue
    return None


def parse_time_on_date(base: datetime, time_part: str) -> datetime | None:
    try:
        hour, minute = [int(part) for part in time_part[:5].split(":", 1)]
    except (TypeError, ValueError):
        return None
    return base.replace(hour=hour, minute=minute, second=0, microsecond=0)


def ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=ZoneInfo("UTC"))
    return value


def display_description(record: StatusRecord) -> str:
    exact_description = offline_exact_description(record)
    if exact_description:
        return exact_description
    if record.status == "last_month":
        return LONG_AGO_DESCRIPTION
    if record.status == "hidden" and record.detail == "status unavailable":
        return LONG_AGO_DESCRIPTION
    if record.status == "hidden":
        return HIDDEN_DESCRIPTION
    if record.status == "invalid_username":
        return INVALID_USERNAME_DESCRIPTION
    if record.status == "bot_username":
        return BOT_USERNAME_DESCRIPTION
    if record.status == "channel_username":
        return CHANNEL_USERNAME_DESCRIPTION
    return DESCRIPTION_LABELS.get(record.status, record.detail)


def display_error(record: StatusRecord) -> str:
    if record.status == "invalid_username":
        return INVALID_USERNAME_ERROR
    if record.status == "bot_username":
        return BOT_USERNAME_ERROR
    return record.error


def display_remark(record: StatusRecord) -> str:
    if record.status == "bot_username":
        return "机器人用户名"
    return ""


def format_thai_time(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return value.astimezone(THAI_TZ).strftime("%Y-%m-%d %H:%M:%S")


def thai_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return value.astimezone(THAI_TZ)


def offline_exact_category(record: StatusRecord) -> str:
    if record.status != "offline" or record.last_seen_at is None:
        return ""
    checked_at = thai_datetime(record.checked_at)
    last_seen_at = thai_datetime(record.last_seen_at)
    if checked_at is None or last_seen_at is None:
        return ""
    days = (checked_at.date() - last_seen_at.date()).days
    if days in {0, 1}:
        return RECENT_EXACT_CATEGORY
    return HISTORY_EXACT_CATEGORY


def offline_exact_description(record: StatusRecord) -> str:
    if record.status != "offline" or record.last_seen_at is None:
        return ""
    checked_at = thai_datetime(record.checked_at)
    last_seen_at = thai_datetime(record.last_seen_at)
    if checked_at is None or last_seen_at is None:
        return ""
    days = (checked_at.date() - last_seen_at.date()).days
    time_text = last_seen_at.strftime("%H:%M")
    if days == 0:
        return f"最近在线于今天 {time_text}"
    if days == 1:
        return f"最近在线于昨天 {time_text}"
    return f"最近在线于 {last_seen_at.strftime('%Y-%m-%d %H:%M')}"


def timestamped_export_path(count: int, directory: str | Path = EXPORT_DIR) -> Path:
    now = datetime.now(THAI_TZ)
    period = "上午" if now.hour < 12 else "下午"
    hour = now.hour % 12 or 12
    filename = (
        f"{now.year}年{now.month}月{now.day}日"
        f"{period}{hour}点{now.minute}分-{count}条数据.csv"
    )
    return Path(directory) / filename


def display_job_status(job: CheckJobRecord | None) -> str:
    if job is None:
        return ""
    labels = {
        "running": "运行中",
        "completed": "正常完成",
        "stopped": "已终止",
        "paused_no_api": "当前无可用 API 账号，检查已暂停",
        "failed": "失败",
    }
    return labels.get(job.status, job.status)
