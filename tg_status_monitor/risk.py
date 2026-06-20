from __future__ import annotations

import math
from dataclasses import dataclass

from .api_profiles import LOGIN_OK, ApiProfile
from .db import now_utc

API_RATE_LIMIT_SECONDS = 3.0
CONCURRENT_AVERAGE_DELAY_SECONDS = 7.5
NORMAL_AVG_LIMIT = 2000
LARGE_AVG_LIMIT = 5000
HIGH_RISK_AVG_LIMIT = 10000


@dataclass(frozen=True)
class TaskRisk:
    total_usernames: int
    logged_in_api_count: int
    available_api_count: int
    cooldown_api_count: int
    speed_per_minute: float
    estimated_hours: float | None
    average_per_api: int
    risk_level: str

    @property
    def requires_confirmation(self) -> bool:
        return self.risk_level in {"高风险", "建议分批"}


def calculate_task_risk(
    total_usernames: int,
    profiles: list[ApiProfile],
    rate_limit_seconds: float = API_RATE_LIMIT_SECONDS,
    parallel_account_limit: int | None = None,
) -> TaskRisk:
    now = now_utc()
    logged_in = sum(1 for profile in profiles if profile.login_status == LOGIN_OK)
    cooldown = sum(
        1
        for profile in profiles
        if profile.cooldown_until is not None and profile.cooldown_until > now
    )
    available = sum(
        1
        for profile in profiles
        if profile.enabled
        and profile.login_status == LOGIN_OK
        and not (profile.cooldown_until is not None and profile.cooldown_until > now)
    )
    effective_available = available
    if parallel_account_limit is not None:
        effective_available = min(available, max(parallel_account_limit, 0))
    speed = 0.0 if effective_available <= 0 else effective_available * (60.0 / rate_limit_seconds)
    estimated_hours = None if speed <= 0 else total_usernames / speed / 60.0
    average = 0 if effective_available <= 0 else math.ceil(total_usernames / effective_available)
    return TaskRisk(
        total_usernames=total_usernames,
        logged_in_api_count=logged_in,
        available_api_count=available,
        cooldown_api_count=cooldown,
        speed_per_minute=speed,
        estimated_hours=estimated_hours,
        average_per_api=average,
        risk_level=risk_level_for_average(average),
    )


def risk_level_for_average(average_per_api: int) -> str:
    if average_per_api <= NORMAL_AVG_LIMIT:
        return "正常"
    if average_per_api <= LARGE_AVG_LIMIT:
        return "偏大"
    if average_per_api <= HIGH_RISK_AVG_LIMIT:
        return "高风险"
    return "建议分批"


def format_estimated_hours(hours: float | None) -> str:
    if hours is None:
        return "无法估算"
    if hours < 1:
        return f"约 {hours * 60:.0f} 分钟"
    return f"约 {hours:.1f} 小时"
