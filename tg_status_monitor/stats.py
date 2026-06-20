from __future__ import annotations

from dataclasses import dataclass

from .db import StatusRecord
from .exporter import (
    HIDDEN_CATEGORY,
    HISTORY_EXACT_CATEGORY,
    CHANNEL_USERNAME_CATEGORY,
    INVALID_USERNAME_CATEGORY,
    LONG_AGO_CATEGORY,
    RECENT_EXACT_CATEGORY,
    display_summary_category,
    recent_7_days_count,
)


@dataclass(frozen=True)
class StatusSummary:
    total: int
    online: int
    recently: int
    today: int
    yesterday: int
    recent_exact: int
    history_exact: int
    long_ago: int
    offline: int
    hidden: int
    invalid_username: int
    bot_username: int
    channel_username: int
    unknown: int
    recent_7_days: int

    @property
    def valid_username(self) -> int:
        return max(
            self.total
            - self.long_ago
            - self.invalid_username
            - self.bot_username
            - self.channel_username,
            0,
        )


def summarize_records(records: list[StatusRecord]) -> StatusSummary:
    counts = {
        "online": 0,
        "recently": 0,
        "today": 0,
        "yesterday": 0,
        "recent_exact": 0,
        "history_exact": 0,
        "long_ago": 0,
        "offline": 0,
        "hidden": 0,
        "invalid_username": 0,
        "bot_username": 0,
        "channel_username": 0,
        "unknown": 0,
    }
    for record in records:
        category = display_summary_category(record)
        if category == "今天":
            counts["today"] += 1
        elif category == "昨天":
            counts["yesterday"] += 1
        elif category == RECENT_EXACT_CATEGORY:
            counts["recent_exact"] += 1
        elif category == HISTORY_EXACT_CATEGORY:
            counts["history_exact"] += 1
        elif category == LONG_AGO_CATEGORY:
            counts["long_ago"] += 1
        elif category == "最近在线":
            counts["recently"] += 1
        elif record.status == "bot_username":
            counts["bot_username"] += 1
        elif category == INVALID_USERNAME_CATEGORY:
            counts["invalid_username"] += 1
        elif category == CHANNEL_USERNAME_CATEGORY:
            counts["channel_username"] += 1
        elif category == HIDDEN_CATEGORY:
            counts["hidden"] += 1
        elif category == "在线":
            counts["online"] += 1
        elif category == "离线":
            counts["offline"] += 1
        else:
            counts["unknown"] += 1

    return StatusSummary(
        total=len(records),
        online=counts["online"],
        recently=counts["recently"],
        today=counts["today"],
        yesterday=counts["yesterday"],
        recent_exact=counts["recent_exact"],
        history_exact=counts["history_exact"],
        long_ago=counts["long_ago"],
        offline=counts["offline"],
        hidden=counts["hidden"],
        invalid_username=counts["invalid_username"],
        bot_username=counts["bot_username"],
        channel_username=counts["channel_username"],
        unknown=counts["unknown"],
        recent_7_days=recent_7_days_count(records),
    )


def format_summary(records: list[StatusRecord]) -> str:
    summary = summarize_records(records)
    return "\n".join(
        [
            "统计汇总：",
            f"总数：{summary.total}",
            f"当前在线用户：{summary.online}",
            f"最近在线：{summary.recently}",
            f"今天：{summary.today}",
            f"昨天：{summary.yesterday}",
            f"最近具体时间在线：{summary.recent_exact}",
            f"历史具体时间在线：{summary.history_exact}",
            f"很久没上线：{summary.long_ago}",
            f"离线：{summary.offline}",
            f"隐私隐藏：{summary.hidden}",
            f"无效用户名：{summary.invalid_username}",
            f"机器人账号：{summary.bot_username}",
            f"频道用户名：{summary.channel_username}",
            f"有效用户名：{summary.valid_username}",
            f"最近7天在线：{summary.recent_7_days}",
            f"未知：{summary.unknown}",
        ]
    )


def print_summary(records: list[StatusRecord]) -> None:
    print(format_summary(records))
