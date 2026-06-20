from __future__ import annotations

import asyncio
import html
import io
import json
import logging
import os
import subprocess
import threading
import zipfile
from datetime import datetime, timezone
from time import sleep, time
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from tg_status_monitor.api_profiles import (
    ACCOUNT_TYPE_PHONE_LOGIN,
    ACCOUNT_TYPE_SESSION_FILE,
    ACCOUNT_TYPE_STRING_SESSION,
    LOGIN_COOLDOWN,
    LOGIN_FAILED,
    LOGIN_OK,
    LOGIN_UNKNOWN,
    ApiProfile,
    ApiProfileStore,
    check_api_profile_authorized,
    complete_login,
    mask_api_hash,
    mask_string_session,
    refresh_all_login_status_with_progress,
    send_login_code,
    missing_session_note,
    session_file_path,
    STRING_SESSION_DISPLAY_NAME,
    test_profile_login,
    validate_profile_label,
)
from tg_status_monitor.checker import (
    check_once,
    is_bot_username,
    is_query_failure_record,
    load_usernames,
)
from tg_status_monitor.concurrent_checker import run_concurrent_check
from tg_status_monitor.config import ConfigError, resolve_telegram_config
from tg_status_monitor.db import CheckJobRecord, StatusDatabase, StatusRecord
from tg_status_monitor.doctor import run_self_check
from tg_status_monitor.exporter import (
    DEFAULT_EXPORT_PATH,
    display_description,
    display_error,
    display_final_status,
    display_account_for_record,
    display_job_status,
    export_records,
    format_thai_time,
)
from tg_status_monitor.importer import import_usernames, save_usernames_csv
from tg_status_monitor.logging_config import DEFAULT_LOG_FILE, configure_logging
from tg_status_monitor.pending_export import export_pending_usernames
from tg_status_monitor.resume import build_resume_plan
from tg_status_monitor.risk import (
    calculate_task_risk,
    format_estimated_hours,
)
from tg_status_monitor.stats import summarize_records
from tg_status_monitor.stop_control import (
    clear_stop_request,
    is_stop_requested,
    request_stop,
)
from tg_status_monitor.ui_style import (
    inject_dashboard_css,
    render_metric_card,
    render_overview_hero,
    render_page_header,
    render_section_title,
    render_self_check_panel,
    render_sidebar_nav,
    render_subsection_header,
    render_task_banner,
    status_cell_style,
)


DB_PATH = "telegram_status.sqlite3"
USERS_PATH = Path("users.csv")
IMPORTED_SESSIONS_DIR = Path("sessions")
JOB_STATE_PATH = Path("logs/dashboard_check_job.json")
API_REFRESH_STATE_PATH = Path("logs/api_profile_refresh_state.json")
API_REFRESH_TIMEOUT_SECONDS = 900
CHECK_JOBS: dict[str, dict[str, object]] = {}
CHECK_JOBS_LOCK = threading.Lock()
logger = logging.getLogger(__name__)
SERIAL_EXECUTION_MODE = "串行轮询"
CONCURRENT_EXECUTION_MODE = "并发轮询"
LEGACY_CONCURRENT_EXECUTION_MODE = "多 API 并发"
PAGE_OVERVIEW = "总览"
PAGE_ACCOUNTS_DATA = "账号和数据"
PAGE_ACTIONS = "检查与导出"
PAGE_RESULTS = "最新结果"
PAGE_OVERVIEW_TITLE = "Telegram 用户状态控制面板"
DEFAULT_SERIAL_QUERY_DELAY_SECONDS = 3
MIN_QUERY_DELAY_SECONDS = 2
MAX_QUERY_DELAY_SECONDS = 10
DEFAULT_CONCURRENT_QUERY_DELAY_SECONDS = 5
RESULTS_REFRESH_INTERVAL_SECONDS = 5
RESULT_TABLE_PREVIEW_LIMIT = 1000
ACTIVE_RUNNING_JOB_WINDOW_SECONDS = 180
STABLE_JOB_SNAPSHOT_KEY = "dashboard_stable_job_snapshot"
STABLE_RESULTS_SUMMARY_KEY = "dashboard_stable_results_summary"
STARTUP_SNAPSHOT_UNTIL_KEY = "dashboard_startup_snapshot_until"
STARTUP_SNAPSHOT_SECONDS = 30
SUMMARY_FIELD_NAMES = (
    "total",
    "online",
    "recently",
    "today",
    "yesterday",
    "recent_exact",
    "history_exact",
    "long_ago",
    "offline",
    "hidden",
    "invalid_username",
    "bot_username",
    "channel_username",
    "unknown",
    "recent_7_days",
    "valid_username",
)
PAGE_PARAM_TO_LABEL = {
    "overview": PAGE_OVERVIEW,
    "accounts": PAGE_ACCOUNTS_DATA,
    "actions": PAGE_ACTIONS,
    "status": PAGE_ACTIONS,
    "results": PAGE_ACTIONS,
}
ACTIVE_PAGES = {PAGE_OVERVIEW, PAGE_ACCOUNTS_DATA, PAGE_ACTIONS}


def page_anchor_state_key(page: str) -> str:
    return f"page_anchor::{page}"


def remember_page_anchor(page: str, anchor: str) -> None:
    if page and anchor:
        st.session_state[page_anchor_state_key(page)] = anchor


def render_anchor(anchor: str) -> None:
    st.markdown(
        f'<div id="{html.escape(anchor)}" class="page-scroll-anchor"></div>',
        unsafe_allow_html=True,
    )


def render_pending_scroll_anchor() -> None:
    anchor = st.session_state.pop("pending_scroll_anchor", "")
    if not anchor:
        return
    components.html(
        f"""
        <script>
        const targetId = {json.dumps(anchor)};
        const scrollToTarget = () => {{
          const target = window.parent.document.getElementById(targetId);
          if (target) {{
            const main = window.parent.document.querySelector('[data-testid="stMain"]');
            if (main) {{
              const mainRect = main.getBoundingClientRect();
              const targetRect = target.getBoundingClientRect();
              const targetTop = targetRect.top - mainRect.top + main.scrollTop - 156;
              main.scrollTo({{top: Math.max(0, targetTop), behavior: "auto"}});
            }} else {{
              target.scrollIntoView({{block: "start", behavior: "auto"}});
            }}
          }}
        }};
        window.setTimeout(scrollToTarget, 80);
        window.setTimeout(scrollToTarget, 360);
        window.setTimeout(scrollToTarget, 900);
        </script>
        """,
        height=0,
        width=0,
    )


def render_file_uploader_click_bridge() -> None:
    components.html(
        """
        <script>
        (() => {
          const doc = window.parent.document;
          if (doc.__tgStatusFileUploaderBridge) return;
          doc.__tgStatusFileUploaderBridge = true;
          doc.addEventListener("click", (event) => {
            const dropzone = event.target.closest('[data-testid="stFileUploaderDropzone"]');
            if (!dropzone) return;
            const input = dropzone.querySelector('input[type="file"]');
            if (!input || input.disabled || event.target === input) return;
            event.preventDefault();
            event.stopPropagation();
            input.click();
          }, true);
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def remembered_foldout(
    label: str,
    key: str,
    *,
    page: str,
    anchor: str,
    default: bool = False,
) -> bool:
    state_key = f"foldout_{key}"
    if state_key not in st.session_state:
        st.session_state[state_key] = default

    def toggle_foldout_state() -> None:
        expanded_now = not bool(st.session_state.get(state_key, default))
        st.session_state[state_key] = expanded_now
        if expanded_now:
            remember_page_anchor(page, anchor)

    expanded = bool(st.session_state[state_key])
    icon = "▾" if expanded else "▸"
    st.button(
        f"{icon} {label}",
        key=f"{state_key}_button",
        width="stretch",
        on_click=toggle_foldout_state,
    )
    expanded = bool(st.session_state[state_key])
    st.session_state[state_key] = expanded
    if expanded:
        remember_page_anchor(page, anchor)
    return expanded


def is_concurrent_execution_mode(mode: object) -> bool:
    return str(mode or SERIAL_EXECUTION_MODE) in {
        CONCURRENT_EXECUTION_MODE,
        LEGACY_CONCURRENT_EXECUTION_MODE,
    }


def display_execution_mode(mode: object) -> str:
    return CONCURRENT_EXECUTION_MODE if is_concurrent_execution_mode(mode) else SERIAL_EXECUTION_MODE


def clamp_int(value: object, minimum: int, maximum: int, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def normalize_query_wait_settings(
    serial_delay: object = DEFAULT_SERIAL_QUERY_DELAY_SECONDS,
    concurrent_delay: object = DEFAULT_CONCURRENT_QUERY_DELAY_SECONDS,
) -> tuple[int, int]:
    serial = clamp_int(
        serial_delay,
        MIN_QUERY_DELAY_SECONDS,
        MAX_QUERY_DELAY_SECONDS,
        DEFAULT_SERIAL_QUERY_DELAY_SECONDS,
    )
    concurrent = clamp_int(
        concurrent_delay,
        MIN_QUERY_DELAY_SECONDS,
        MAX_QUERY_DELAY_SECONDS,
        DEFAULT_CONCURRENT_QUERY_DELAY_SECONDS,
    )
    return serial, concurrent


def current_query_wait_settings() -> tuple[int, int]:
    return normalize_query_wait_settings(
        st.session_state.get("serial_query_delay_seconds", DEFAULT_SERIAL_QUERY_DELAY_SECONDS),
        st.session_state.get(
            "concurrent_query_delay_seconds",
            DEFAULT_CONCURRENT_QUERY_DELAY_SECONDS,
        ),
    )


def prepare_query_wait_settings_state() -> tuple[int, int]:
    serial, concurrent = current_query_wait_settings()
    st.session_state["serial_query_delay_seconds"] = serial
    st.session_state["concurrent_query_delay_seconds"] = concurrent
    return serial, concurrent


def query_wait_description(
    execution_mode: object,
    serial_delay: object,
    concurrent_delay: object,
) -> str:
    serial, concurrent = normalize_query_wait_settings(serial_delay, concurrent_delay)
    if is_concurrent_execution_mode(execution_mode):
        return f"当前轮询间隔：并发轮询，每个账号每次查询后等待 {concurrent} 秒"
    return f"当前轮询间隔：串行轮询，每次查询后等待 {serial} 秒"


def query_wait_description_for_job(job: dict[str, object]) -> str:
    return query_wait_description(
        job.get("execution_mode", SERIAL_EXECUTION_MODE),
        job.get("serial_query_delay_seconds", DEFAULT_SERIAL_QUERY_DELAY_SECONDS),
        job.get("concurrent_query_delay_seconds", DEFAULT_CONCURRENT_QUERY_DELAY_SECONDS),
    )


def api_mode_for_job(job: dict[str, object] | None) -> str:
    if not job:
        return str(st.session_state.get("api_mode") or "自动分配")
    mode = str(job.get("api_mode") or "")
    if mode in {"自动分配", "手动选择"}:
        return mode
    selected = job.get("selected_profile_ids")
    return "手动选择" if isinstance(selected, list) and selected else "自动分配"


def display_data_file_name(name: object = None) -> str:
    text = str(name or "").strip()
    if not text:
        return USERS_PATH.name
    return Path(text).name or USERS_PATH.name


def current_data_file_name(job: dict[str, object] | None = None) -> str:
    if job and job.get("data_file_name"):
        return display_data_file_name(job.get("data_file_name"))
    return display_data_file_name(
        st.session_state.get("current_data_file_name")
        or st.session_state.get("imported_usernames_file_name")
        or USERS_PATH.name
    )


def data_file_name_for_resume_plan(resume_plan) -> str:
    previous = getattr(resume_plan, "previous_job", None)
    if previous and getattr(previous, "data_file_name", ""):
        return display_data_file_name(previous.data_file_name)
    return current_data_file_name()


def segmented_choice(
    label: str,
    options: list[str],
    default: str,
    *,
    key: str,
    disabled: bool = False,
    label_visibility: str = "visible",
) -> str:
    choice = st.segmented_control(
        label,
        options,
        default=default,
        key=key,
        selection_mode="single",
        disabled=disabled,
        label_visibility=label_visibility,
        width="stretch",
    )
    return str(choice or default)


def render_static_segmented_choice(
    label: str,
    options: list[str],
    selected: str,
) -> None:
    buttons = "".join(
        (
            '<div class="readonly-segment readonly-segment--active">'
            if option == selected
            else '<div class="readonly-segment">'
        )
        + html.escape(option)
        + "</div>"
        for option in options
    )
    st.markdown(
        f"""
        <div class="readonly-segment-group" aria-label="{html.escape(label)}">
          {buttons}
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_metric_grid(cards: list[tuple], columns: int = 4) -> None:
    card_html: list[str] = []
    for raw_card in cards:
        label = raw_card[0]
        value = raw_card[1]
        hint = raw_card[2] if len(raw_card) > 2 else ""
        tone = raw_card[3] if len(raw_card) > 3 else ""
        featured = bool(raw_card[4]) if len(raw_card) > 4 else False
        classes = ["metric-card"]
        if tone:
            classes.append(f"metric-card--{tone}")
        if featured:
            classes.append("metric-card--featured")
        card_html.append(
            f'<div class="{html.escape(" ".join(classes))}">'
            f'<div class="metric-label">{html.escape(str(label))}</div>'
            f'<div class="metric-value">{html.escape(str(value))}</div>'
            f'<div class="metric-hint">{html.escape(str(hint))}</div>'
            "</div>"
        )
    st.markdown(
        f'<div class="metric-grid metric-grid--cols-{int(columns)}">{"".join(card_html)}</div>',
        unsafe_allow_html=True,
    )


def risk_tone(risk_level: str) -> str:
    return {
        "正常": "green",
        "偏大": "yellow",
        "高风险": "orange",
        "建议分批": "red",
    }.get(risk_level, "blue")


def is_profile_cooling(profile: ApiProfile) -> bool:
    return bool(profile.cooldown_until and profile.cooldown_until > datetime_now_utc())


def is_profile_available(profile: ApiProfile) -> bool:
    return profile.enabled and profile.login_status == LOGIN_OK and not is_profile_cooling(profile)


def profile_matches_api_filter(profile: ApiProfile, selected_filter: str) -> bool:
    status = profile_status(profile)
    if selected_filter == "全部":
        return True
    if selected_filter == "已登录":
        return profile.login_status == LOGIN_OK
    if selected_filter == "未登录":
        return profile.login_status == LOGIN_UNKNOWN
    if selected_filter == "冷却中":
        return status == "冷却中"
    if selected_filter == "可用账号":
        return is_profile_available(profile)
    if selected_filter == "异常暂停":
        return status == "异常暂停" or profile.login_status == "异常暂停"
    if selected_filter == "手机号登录":
        return profile.account_type == ACCOUNT_TYPE_PHONE_LOGIN
    if selected_filter == "Session文件":
        return profile.account_type == ACCOUNT_TYPE_SESSION_FILE
    if selected_filter == "StringSession":
        return profile.account_type == ACCOUNT_TYPE_STRING_SESSION
    return True


def current_dashboard_page() -> str:
    if "current_page" in st.session_state:
        current = str(st.session_state.get("current_page") or PAGE_OVERVIEW)
        if current == PAGE_RESULTS:
            current = PAGE_ACTIONS
        if current not in ACTIVE_PAGES:
            current = PAGE_OVERVIEW
        st.session_state["current_page"] = current
        return current

    raw_page = st.query_params.get("page", "")
    if isinstance(raw_page, list):
        raw_page = raw_page[0] if raw_page else ""
    page = PAGE_PARAM_TO_LABEL.get(str(raw_page), "")
    if page:
        st.session_state["current_page"] = page
        return page
    st.session_state["current_page"] = PAGE_OVERVIEW
    return PAGE_OVERVIEW


def main() -> None:
    configure_logging()
    st.set_page_config(
        page_title="Telegram 状态控制面板",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_dashboard_css()
    render_file_uploader_click_bridge()
    handle_stop_query_param()

    raw_job = current_check_job()
    job = display_check_job(raw_job)
    running = bool(raw_job and raw_job.get("status") == "running")
    latest_checked_at = latest_check_time(raw_job)
    job_status = overview_job_status(job)
    current_page = current_dashboard_page()
    live_refresh = dashboard_job_needs_live_refresh(raw_job)
    render_sidebar_nav(
        job_status=job_status,
        current_mode=display_execution_mode(
            job.get("execution_mode", SERIAL_EXECUTION_MODE)
            if job
            else st.session_state.get("execution_mode", SERIAL_EXECUTION_MODE)
        ),
        monitor_status=dashboard_monitor_status(job),
        latest_check=latest_checked_at,
        data_file_name=current_data_file_name(job),
        current_page=current_page,
    )
    if live_refresh:
        render_page_header_fragment(current_page)
    else:
        render_page_header(
            title=current_page,
            subtitle=PAGE_OVERVIEW_TITLE,
            system_status=dashboard_system_status(running),
            job_status=job_status,
            latest_check=latest_checked_at,
        )
    with st.container(key="page_body"):
        render_current_page(current_page, job, latest_checked_at, running, live_refresh)
    render_pending_scroll_anchor()


def render_current_page(
    current_page: str,
    job: dict[str, object] | None,
    latest_checked_at: str,
    running: bool,
    live_refresh: bool = False,
) -> None:
    if current_page == PAGE_OVERVIEW:
        render_anchor("overview-summary")
        with st.container(border=True):
            if live_refresh:
                render_overview_fragment()
            else:
                render_overview(job, latest_checked_at)
        render_anchor("overview-self-check")
        with st.container(border=True):
            render_self_check()
        render_anchor("overview-logs")
        with st.container(border=True):
            render_logs()
        return

    if current_page == PAGE_ACCOUNTS_DATA:
        render_anchor("accounts-api-library")
        with st.container(border=True):
            render_api_profiles(disabled=running)
        api_refresh_running = is_api_refresh_running()
        render_anchor("accounts-importer")
        with st.container(border=True):
            render_importer(disabled=running or api_refresh_running)
        return

    if current_page == PAGE_ACTIONS:
        api_refresh_running = is_api_refresh_running()
        render_anchor("actions-controls")
        with st.container(border=True):
            render_actions(disabled=api_refresh_running)
        return

    st.session_state["current_page"] = PAGE_OVERVIEW
    render_anchor("overview-summary")
    with st.container(border=True):
        render_overview(job, latest_checked_at)
    render_anchor("overview-self-check")
    with st.container(border=True):
        render_self_check()
    render_anchor("overview-logs")
    with st.container(border=True):
        render_logs()


def render_overview(
    job: dict[str, object] | None = None,
    latest_checked_at: str | None = None,
) -> None:
    render_section_title("运行概览")
    results = run_self_check(DB_PATH)
    passed = sum(1 for result in results if result.status == "ok")
    total = len(results)
    users_count = count_usernames()
    try:
        profiles = ApiProfileStore(DB_PATH).list_profiles()
    except Exception:
        profiles = []
    profile_stats = api_profile_stats(profiles)
    profiles_count = profile_stats["total"]
    latest_checked_at = latest_checked_at if latest_checked_at is not None else latest_check_time()
    latest_export = latest_export_name()
    job_status = overview_job_status(job)
    job_hint = overview_job_hint(job)
    system_status = "系统可用" if passed == total else "自检异常"

    export_label, export_hint = latest_export_overview_parts(latest_export)
    render_overview_hero(
        title="",
        detail="关键状态集中展示，账号、数据导入、检查和导出通过左侧控制台切换。",
        side_status=job_status,
        side_title=job_hint,
        side_detail=latest_checked_at or "暂无检查时间",
        badge_label=job_status if job else system_status,
    )
    render_metric_grid(
        [
            ("当前系统状态", system_status, f"自检通过 {passed}/{total}", "green" if passed == total else "red", True),
            ("当前任务状态", job_status, job_hint, "blue"),
            ("当前任务进度", job_hint, "已完成 / 总数", "blue"),
            ("API 账号总数", profiles_count, "账号库", "blue"),
            ("已登录账号数", profile_stats["logged_in"], "", "green"),
            ("全局可用账号", profile_stats["available"], "", "green", True),
            ("全局冷却账号", profile_stats["cooldown"], "", "orange"),
            ("最新检查时间", latest_checked_at or "-", "泰国时间", "blue"),
            ("最新导出文件", export_label, export_hint, "blue"),
        ],
        columns=3,
    )


def dashboard_system_status(running: bool) -> str:
    if running:
        return "运行中"
    try:
        results = run_self_check(DB_PATH)
    except Exception:
        return "自检异常"
    if not results:
        return "自检异常"
    return "系统可用" if all(result.status == "ok" for result in results) else "自检异常"


def job_stop_requested(job: dict[str, object] | None) -> bool:
    return bool(job and job.get("status") == "running" and job.get("stop_requested"))


def overview_job_status(job: dict[str, object] | None) -> str:
    if not job:
        return "未运行"
    status = str(job.get("status", "") or "")
    if status == "running" and job_stop_requested(job):
        return "正在终止"
    return {
        "running": "运行中",
        "completed": "已完成",
        "stopped": "已终止",
        "paused_no_api": "已暂停",
        "exception_paused": "异常中断",
        "failed": "失败",
    }.get(status, status or "未运行")


def dashboard_monitor_status(job: dict[str, object] | None) -> str:
    return overview_job_status(job) if job else "未运行"


def dashboard_job_needs_live_refresh(job: dict[str, object] | None) -> bool:
    if st.session_state.get("dashboard_start_requested"):
        return True
    if not job:
        return False
    status = str(job.get("status", "") or "")
    return status == "running" or job_stop_requested(job)


def overview_job_hint(job: dict[str, object] | None) -> str:
    if not job:
        return "等待开始"
    total = int(job.get("total", 0) or 0)
    done = int(job.get("done", job.get("current_index", 0)) or 0)
    if total > 0:
        return f"{done}/{total}"
    return str(job.get("message", "") or "-")


def job_progress_numbers(job: dict[str, object] | None) -> tuple[int, int, int]:
    if not job:
        return 0, 0, 0
    total = int(job.get("total", 0) or 0)
    done = int(job.get("done", job.get("completed_count", 0)) or 0)
    current_index = int(job.get("current_index", done) or 0)
    return total, done, current_index


def job_has_stable_progress(job: dict[str, object] | None) -> bool:
    total, done, _current_index = job_progress_numbers(job)
    return total > 0 and done > 0


def job_has_empty_startup_progress(job: dict[str, object] | None) -> bool:
    if not job:
        return False
    if str(job.get("status", "")) != "running":
        return False
    total, done, _current_index = job_progress_numbers(job)
    if total <= 0:
        return True
    return done <= 0


def dashboard_startup_snapshot_active() -> bool:
    return time() < float(st.session_state.get(STARTUP_SNAPSHOT_UNTIL_KEY, 0) or 0)


def remember_stable_job_snapshot(job: dict[str, object] | None) -> None:
    if not job_has_stable_progress(job):
        return
    snapshot = {
        key: value
        for key, value in dict(job or {}).items()
        if key not in {"stop_event", "records", "worker_states"}
    }
    snapshot["snapshot_saved_at"] = time()
    st.session_state[STABLE_JOB_SNAPSHOT_KEY] = snapshot


def display_check_job(job: dict[str, object] | None) -> dict[str, object] | None:
    if not job:
        return None
    if job_has_stable_progress(job):
        remember_stable_job_snapshot(job)
        return job
    if not job_has_empty_startup_progress(job) and not dashboard_startup_snapshot_active():
        return job
    snapshot = st.session_state.get(STABLE_JOB_SNAPSHOT_KEY)
    if not isinstance(snapshot, dict) or not job_has_stable_progress(snapshot):
        return job

    display_job = dict(job)
    for key in (
        "total",
        "done",
        "current_index",
        "failed",
        "skipped_bots",
        "skipped_channels",
        "current_username",
        "current_api",
        "data_file_name",
    ):
        if key in snapshot:
            display_job[key] = snapshot[key]
    display_job["message"] = "正在启动任务，沿用上次稳定进度快照"
    display_job["using_stable_progress_snapshot"] = True
    return display_job


@st.fragment(run_every="10s")
def render_page_header_fragment(title: str) -> None:
    raw_job = current_check_job()
    job = display_check_job(raw_job)
    running = bool(raw_job and raw_job.get("status") == "running")
    latest_checked_at = latest_check_time(raw_job)
    render_page_header(
        title=title,
        subtitle=PAGE_OVERVIEW_TITLE,
        system_status=dashboard_system_status(running),
        job_status=overview_job_status(job),
        latest_check=latest_checked_at,
    )


@st.fragment(run_every="10s")
def render_overview_fragment() -> None:
    raw_job = current_check_job()
    job = display_check_job(raw_job)
    render_overview(job, latest_check_time(raw_job))


def count_usernames() -> int:
    try:
        return len(load_usernames(USERS_PATH))
    except Exception:
        return 0


def count_api_profiles() -> int:
    try:
        return len(ApiProfileStore(DB_PATH).list_profiles())
    except Exception:
        return 0


def count_available_api_profiles(profile_ids: list[int] | None = None) -> int:
    try:
        return len(ApiProfileStore(DB_PATH).available_profiles(profile_ids))
    except Exception:
        return 0


def latest_check_time(job: dict[str, object] | None = None) -> str:
    job_id = str(job.get("id") or "") if job else ""
    if job_id:
        try:
            db = StatusDatabase(DB_PATH)
            with db.connect() as conn:
                row = conn.execute(
                    """
                    SELECT
                        (SELECT MAX(checked_at) FROM status_history WHERE job_id = ?) AS latest_checked_at,
                        heartbeat_at
                    FROM check_jobs
                    WHERE id = ?
                    """,
                    (job_id, job_id),
                ).fetchone()
            if row:
                candidates = [
                    parse_datetime_value(row["latest_checked_at"]),
                    parse_datetime_value(row["heartbeat_at"]),
                    parse_datetime_value(job.get("heartbeat_at")),
                ]
                latest = max((value for value in candidates if value), default=None)
                if latest:
                    return format_thai_time(latest)
        except Exception:
            pass
    try:
        db = StatusDatabase(DB_PATH)
        with db.connect() as conn:
            latest_value = conn.execute(
                "SELECT MAX(checked_at) AS latest_checked_at FROM status_history"
            ).fetchone()["latest_checked_at"]
    except Exception:
        return ""
    latest = parse_datetime_value(latest_value)
    if not latest:
        return ""
    return format_thai_time(latest)


def latest_export_name() -> str:
    export_dir = DEFAULT_EXPORT_PATH.parent
    if DEFAULT_EXPORT_PATH.exists():
        return DEFAULT_EXPORT_PATH.name
    if not export_dir.exists():
        return ""
    candidates = [
        path
        for path in export_dir.glob("*.csv")
        if path.name != DEFAULT_EXPORT_PATH.name
        and path.name != "latest_pending_users.csv"
        and "未完成用户名" not in path.name
    ]
    if not candidates:
        return ""
    latest = max(candidates, key=lambda path: path.stat().st_mtime)
    return latest.name


def latest_export_overview_parts(filename: str) -> tuple[str, str]:
    if not filename:
        return f"最新结果文件：{DEFAULT_EXPORT_PATH.name}", "最新检查结果 CSV"
    if filename == DEFAULT_EXPORT_PATH.name:
        return f"最新结果文件：{DEFAULT_EXPORT_PATH.name}", "最新检查结果 CSV"
    return f"历史导出文件：{filename}", "历史检查结果 CSV"


def render_self_check() -> None:
    render_section_title("自检")
    results = run_self_check(DB_PATH)
    passed = sum(1 for result in results if result.status == "ok")
    total = len(results)
    has_problem = passed != total
    percent = round(passed / max(total, 1) * 100)
    render_self_check_panel(
        percent=percent,
        passed_text=f"{passed}/{total}",
        items=[
            (
                safe_text(result.name),
                "ok" if result.status == "ok" else ("warn" if result.status == "warning" else "error"),
            )
            for result in results
        ],
        has_problem=has_problem,
    )


def render_api_profiles(disabled: bool = False) -> None:
    render_section_title("API 账号库")
    try:
        store = ApiProfileStore(DB_PATH)
        store.import_env_profile_if_missing()
        profiles = store.list_profiles()
    except Exception as exc:
        st.error(f"API 账号库加载失败：{exc}")
        return

    refresh_running = is_api_refresh_running()
    controls_disabled = disabled or refresh_running
    render_api_profile_stats(profiles)
    normalize_api_refresh_counts(profiles)
    if disabled:
        st.info("检查运行中，API 账号库暂不可操作")
    if refresh_running:
        st.info("API 账号状态刷新中，暂时不能导入用户名或开始检查。")
    render_api_refresh_status()
    manual_message = st.session_state.pop("api_refresh_manual_message", "")
    if manual_message:
        st.success(manual_message)
    test_message = st.session_state.pop("api_profile_test_message", "")
    if test_message:
        if test_message.startswith("该账号已登录"):
            st.success(test_message)
        else:
            st.warning(test_message)
    string_session_message = st.session_state.pop("string_session_import_message", None)
    if isinstance(string_session_message, dict):
        st.success(
            f"成功导入 {int(string_session_message.get('session_success', 0) or 0)} 个 session 文件账号；"
            f"成功导入 {int(string_session_message.get('string_success', string_session_message.get('success', 0)) or 0)} 个 StringSession 账号；"
            f"跳过重复 {int(string_session_message.get('duplicate', 0) or 0)} 个；"
            f"跳过无效 {int(string_session_message.get('invalid', 0) or 0)} 个；"
            f"忽略非支持文件 {int(string_session_message.get('unsupported', string_session_message.get('non_txt', 0)) or 0)} 个；"
            f"未导入需手动 api_id/api_hash 的 txt StringSession {int(string_session_message.get('skipped_string_missing_api', 0) or 0)} 个"
        )

    render_subsection_header("账号库操作", "添加账号、导入 Session / StringSession、筛选账号并执行登录状态操作。")
    if remembered_foldout(
        "添加 API 账号",
        "add_api_profile",
        page=PAGE_ACCOUNTS_DATA,
        anchor="accounts-api-library",
    ):
        remember_page_anchor(PAGE_ACCOUNTS_DATA, "accounts-api-library")
        with st.form("add_api_profile"):
            label = st.text_input("账号名称", disabled=controls_disabled)
            api_id = st.text_input("api_id（API编号）", disabled=controls_disabled)
            api_hash = st.text_input("api_hash（API密钥）", type="password", disabled=controls_disabled)
            phone = st.text_input("phone（手机号）", disabled=controls_disabled)
            suggested_session = f"telegram_status_{label}" if label else ""
            session_name = st.text_input(
                "session_name（会话文件名）",
                value=suggested_session,
                disabled=controls_disabled,
            )
            note = st.text_input("备注", disabled=controls_disabled)
            submitted = st.form_submit_button("保存 API 账号", disabled=controls_disabled)
            if submitted:
                try:
                    if not all([label, api_id, api_hash, phone, session_name]):
                        raise ValueError("所有字段均不能为空")
                    store.add_profile(label, int(api_id), api_hash, phone, session_name, note)
                    st.success("API 账号已保存")
                    st.rerun()
                except Exception as exc:
                    st.error(f"保存失败：{exc}")

    if remembered_foldout(
        "导入 Session / StringSession 账号",
        "import_session_profiles",
        page=PAGE_ACCOUNTS_DATA,
        anchor="accounts-api-library",
    ):
        remember_page_anchor(PAGE_ACCOUNTS_DATA, "accounts-api-library")
        st.warning(
            "请只导入自己账号生成的 StringSession。StringSession 等同于登录凭证，"
            "请勿导入来源不明的第三方协议号，避免账号风险。"
        )
        uploaded_string_session = st.file_uploader(
            "上传 .txt StringSession / .zip 批量 StringSession / .zip 批量 json+session 文件",
            type=["txt", "zip"],
            disabled=controls_disabled,
            key="string_session_upload",
        )
        uploaded_string_session_text = ""
        uploaded_string_session_label = ""
        zip_preview: dict[str, object] | None = None
        zip_has_session_files = False
        zip_has_string_sessions = False
        is_zip_import = bool(
            uploaded_string_session is not None
            and uploaded_string_session.name.lower().endswith(".zip")
        )
        if uploaded_string_session is not None:
            try:
                if uploaded_string_session.name.lower().endswith(".txt"):
                    uploaded_bytes = uploaded_string_session.getvalue()
                    uploaded_string_session_label = sanitize_string_session_label(
                        uploaded_string_session.name
                    )
                    uploaded_string_session_text = first_nonempty_line(
                        uploaded_bytes.decode("utf-8-sig")
                    )
                    upload_token = f"{uploaded_string_session.name}:{len(uploaded_bytes)}"
                    if st.session_state.get("string_session_txt_upload_token") != upload_token:
                        st.session_state["string_session_txt_upload_token"] = upload_token
                        st.session_state["string_session_label"] = uploaded_string_session_label
                        st.session_state["string_session_value"] = uploaded_string_session_text
                elif is_zip_import:
                    zip_preview = parse_session_import_zip(
                        uploaded_string_session.getvalue(),
                        existing_string_sessions=existing_string_sessions(store),
                        existing_labels={profile.label for profile in store.list_profiles()},
                        existing_session_names={profile.session_name for profile in store.list_profiles()},
                    )
                    zip_has_session_files = bool(zip_preview["session_items"])
                    zip_has_string_sessions = bool(zip_preview["string_items"])
            except Exception as exc:
                st.error(f"读取导入文件失败：{exc}")
        if is_zip_import:
            if zip_has_session_files and zip_has_string_sessions:
                st.warning(
                    "检测到 json + session 文件包，同时包含 txt StringSession；"
                    "Session 文件将自动读取 api_id/api_hash，txt StringSession 需要单独填写 api_id/api_hash。"
                )
            elif zip_has_session_files:
                st.success("检测到 json + session 文件包，将自动读取 api_id/api_hash。")
            elif zip_has_string_sessions:
                st.info("检测到 txt StringSession 包，需要填写 api_id/api_hash。")
            else:
                st.warning("未检测到可导入的 json+session 成对文件或 txt StringSession。")
        with st.form("add_string_session_profile"):
            ss_label = ""
            ss_value = ""
            if not is_zip_import:
                ss_label = st.text_input(
                    "账号名称",
                    key="string_session_label",
                    disabled=controls_disabled,
                )
            ss_api_id = ""
            ss_api_hash = ""
            require_manual_api = (not is_zip_import) or zip_import_requires_manual_api_fields(
                zip_has_session_files,
                zip_has_string_sessions,
            )
            if require_manual_api:
                ss_api_id = st.text_input("api_id（API编号）", key="string_session_api_id", disabled=controls_disabled)
                ss_api_hash = st.text_input(
                    "api_hash（API密钥）",
                    type="password",
                    key="string_session_api_hash",
                    disabled=controls_disabled,
                )
            elif is_zip_import:
                st.caption("Session 文件批量导入将从 json 自动读取 api_id / api_hash / phone。")
            if not is_zip_import:
                ss_value = st.text_area(
                    "StringSession",
                    key="string_session_value",
                    disabled=controls_disabled,
                )
            ss_note = st.text_input("备注", key="string_session_note", disabled=controls_disabled)
            ss_submitted = st.form_submit_button(
                "批量导入 Session / StringSession" if is_zip_import else "保存 StringSession 账号",
                disabled=controls_disabled,
            )
            if ss_submitted:
                try:
                    if is_zip_import:
                        result = parse_session_import_zip(
                            uploaded_string_session.getvalue(),
                            existing_string_sessions=existing_string_sessions(store),
                            existing_labels={profile.label for profile in store.list_profiles()},
                            existing_session_names={profile.session_name for profile in store.list_profiles()},
                        )
                        has_session_items = bool(result["session_items"])
                        if zip_import_should_block_without_api(
                            result["session_items"],
                            result["string_items"],
                            ss_api_id,
                            ss_api_hash,
                        ):
                            raise ValueError("txt StringSession 批量导入需要填写 api_id 和 api_hash")
                        if result["string_items"] and not all([ss_api_id, ss_api_hash]):
                            skipped_string_missing_api = len(result["string_items"])
                        else:
                            skipped_string_missing_api = 0
                        string_success = 0
                        string_items = result["string_items"] if all([ss_api_id, ss_api_hash]) else []
                        for item_label, item_session in string_items:
                            store.add_string_session_profile(
                                item_label,
                                int(ss_api_id),
                                ss_api_hash,
                                item_session,
                                ss_note,
                            )
                            string_success += 1
                        session_success = 0
                        for item in result["session_items"]:
                            session_path = save_imported_session_file(
                                str(item["session_name"]),
                                bytes(item["session_bytes"]),
                            )
                            copied_path = Path(f"{session_path}.session")
                            logger.info(
                                "session 文件账号导入：json文件=%s session文件=%s phone=%s api_id存在=%s 已复制=%s session_path=%s session大小=%s",
                                item.get("json_file", ""),
                                item.get("session_file", ""),
                                item.get("phone", "") or "-",
                                bool(item.get("api_id")),
                                copied_path.exists(),
                                copied_path,
                                copied_path.stat().st_size if copied_path.exists() else 0,
                            )
                            note = build_session_file_note(str(item.get("note", "")), ss_note)
                            store.add_session_file_profile(
                                str(item["label"]),
                                int(item["api_id"]),
                                str(item["api_hash"]),
                                str(item.get("phone", "")),
                                session_path,
                                note,
                            )
                            session_success += 1
                        st.session_state["string_session_import_message"] = {
                            "session_success": session_success,
                            "string_success": string_success,
                            "duplicate": result["duplicate"],
                            "invalid": result["invalid"],
                            "unsupported": result["unsupported"],
                            "skipped_string_missing_api": skipped_string_missing_api,
                        }
                        st.rerun()
                    if not all([ss_label, ss_api_id, ss_api_hash, ss_value.strip()]):
                        raise ValueError("账号名称、api_id、api_hash、StringSession 均不能为空")
                    store.add_string_session_profile(
                        ss_label,
                        int(ss_api_id),
                        ss_api_hash,
                        ss_value.strip(),
                        ss_note,
                    )
                    st.success("StringSession 账号已保存，请刷新账号状态检测登录状态")
                    st.rerun()
                except Exception as exc:
                    st.error(f"保存失败：{exc}")

    if remembered_foldout(
        "查看 API 账号列表",
        "api_profile_list",
        page=PAGE_ACCOUNTS_DATA,
        anchor="accounts-api-library",
    ):
        remember_page_anchor(PAGE_ACCOUNTS_DATA, "accounts-api-library")
        selected_filter = "全部"
        filtered_profiles = profiles
        if profiles:
            selected_filter = segmented_choice(
                "快速筛选",
                [
                    "全部",
                    "已登录",
                    "未登录",
                    "冷却中",
                    "可用账号",
                    "异常暂停",
                    "手机号登录",
                    "Session文件",
                    "StringSession",
                ],
                "全部",
                key="api_profile_filter",
                disabled=False,
            )
            filtered_profiles = [
                profile
                for profile in profiles
                if profile_matches_api_filter(profile, selected_filter)
            ]
            render_api_profile_table(profiles, selected_filter)
        else:
            st.info("暂无 API 账号。未配置账号库时，CLI 仍会回退使用 .env 单账号。")

        st.info(
            "如果账号曾登录但现在显示未登录，可能原因：session 文件被删除；"
            "账号名称修改后 session_name 变化；session 文件重命名失败；当前账号需要重新登录。"
        )
        st.caption("未登录账号请在“登录操作”中的“首次登录 / 验证码登录”里重新发送验证码登录。")

        profile_options = {profile_option_label(p): p.id for p in filtered_profiles}
        selected_label = st.selectbox(
            "选择要操作的 API 账号",
            [""] + list(profile_options.keys()),
            disabled=controls_disabled,
        )
        selected_id = profile_options.get(selected_label)

        render_subsection_header("登录操作", "测试登录、发送验证码、提交验证码和两步验证密码都保留在这里")
        login_cols = st.columns([1, 2])
        with login_cols[0]:
            if st.button("测试登录", width="stretch", disabled=controls_disabled or selected_id is None):
                profile = store.get(selected_id)
                if profile:
                    status, note = asyncio.run(test_profile_login(profile))
                    store.update_login_status(profile.id, status, note)
                    if status == LOGIN_OK:
                        st.session_state["api_profile_test_message"] = "该账号已登录"
                    else:
                        if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
                            st.session_state["api_profile_login_profile_id"] = profile.id
                        st.session_state["api_profile_test_message"] = (
                            f"该账号未登录，请发送验证码并完成登录。{note}"
                        )
                    st.rerun()
        with login_cols[1]:
            if selected_id and not controls_disabled:
                render_profile_login_form(store, selected_id)
            elif selected_id:
                st.caption("当前账号暂不可登录操作")
            else:
                st.caption("请先选择要操作的 API 账号")

        render_subsection_header("状态操作", "刷新全局登录状态，或启用 / 停用当前选中账号")
        state_cols = st.columns(2)
        with state_cols[0]:
            refresh_label = "正在刷新..." if refresh_running else "刷新账号状态"
            if st.button(
                refresh_label,
                width="stretch",
                disabled=disabled or refresh_running,
            ):
                start_api_profile_status_refresh()
                st.rerun()
        with state_cols[1]:
            if st.button("启用 / 停用", width="stretch", disabled=controls_disabled or selected_id is None):
                profile = store.get(selected_id)
                if profile:
                    store.update_enabled(profile.id, not profile.enabled)
                    st.success("状态已更新")
                    st.rerun()

        render_rename_profile_form(store, profiles, selected_id, controls_disabled)

        render_subsection_header("危险操作", "删除前必须勾选确认；不会删除 session 文件")
        danger_cols = st.columns([1, 1])
        with danger_cols[0]:
            confirm_delete = st.checkbox("确认删除配置", disabled=controls_disabled)
        with danger_cols[1]:
            if st.button(
                "删除",
                width="stretch",
                disabled=controls_disabled or selected_id is None or not confirm_delete,
            ):
                if selected_id:
                    store.delete(selected_id)
                    st.success("已删除配置，未删除 session 文件")
                    st.rerun()


def render_api_profile_stats(profiles: list[ApiProfile]) -> None:
    stats = api_profile_stats(profiles)
    cards = [
        ("API账号总数", stats["total"], "", "blue"),
        ("已登录", stats["logged_in"], "", "green"),
        ("未登录", stats["not_logged_in"], "", "yellow"),
        ("登录失败", stats["failed"], "", "red"),
        ("全局冷却账号", stats["cooldown"], "", "orange"),
        ("全局可用账号", stats["available"], "", "green", True),
        ("异常暂停", stats["exception_paused"], "", "red"),
    ]
    render_metric_grid(cards, columns=4)


def api_profile_stats(profiles: list[ApiProfile]) -> dict[str, int]:
    now = datetime_now_utc()
    cooldown = sum(
        1
        for profile in profiles
        if profile.login_status == LOGIN_COOLDOWN
        or bool(profile.cooldown_until and profile.cooldown_until > now)
    )
    logged_in = sum(1 for profile in profiles if profile.login_status == LOGIN_OK)
    not_logged_in = sum(1 for profile in profiles if profile.login_status == LOGIN_UNKNOWN)
    failed = sum(1 for profile in profiles if profile.login_status == LOGIN_FAILED)
    exception_paused = sum(1 for profile in profiles if profile.login_status == "异常暂停")
    available = sum(
        1
        for profile in profiles
        if profile.enabled
        and profile.login_status == LOGIN_OK
        and not (profile.cooldown_until and profile.cooldown_until > now)
    )
    return {
        "total": len(profiles),
        "logged_in": logged_in,
        "not_logged_in": not_logged_in,
        "failed": failed,
        "cooldown": cooldown,
        "available": available,
        "exception_paused": exception_paused,
    }


def profile_status_counts(profiles: list[ApiProfile]) -> dict[str, int]:
    stats = api_profile_stats(profiles)
    return {
        "total": stats["total"],
        LOGIN_OK: stats["logged_in"],
        LOGIN_UNKNOWN: stats["not_logged_in"],
        LOGIN_FAILED: stats["failed"],
        LOGIN_COOLDOWN: stats["cooldown"],
        "available": stats["available"],
    }


def normalize_api_refresh_counts(profiles: list[ApiProfile]) -> None:
    state = read_api_refresh_state()
    if state.get("refresh_status") != "done":
        return
    counts = state.get("counts")
    if not isinstance(counts, dict):
        counts = {}
    current_counts = profile_status_counts(profiles)
    if int(counts.get("total", 0) or 0) == current_counts["total"] and int(
        counts.get("available", 0) or 0
    ) == current_counts["available"]:
        return
    write_api_refresh_state(
        "done",
        str(state.get("message") or "账号登录状态刷新完成"),
        {**counts, **current_counts},
        total=current_counts["total"],
        current_index=current_counts["total"],
        auto_started=bool(state.get("auto_started", False)),
        finished_at=float(state.get("finished_at", 0) or time()),
    )


def is_api_refresh_running() -> bool:
    return str(read_api_refresh_state().get("refresh_status") or "") == "running"


def render_rename_profile_form(
    store: ApiProfileStore,
    profiles: list[ApiProfile],
    selected_id: int | None,
    disabled: bool,
) -> None:
    if not profiles:
        return
    with st.expander("编辑账号名称"):
        current_profile = store.get(selected_id) if selected_id else None
        current_label = current_profile.label if current_profile else ""
        st.caption(f"当前账号：{current_label or '请先选择要操作的 API 账号'}")
        with st.form("rename_api_profile"):
            new_label = st.text_input(
                "新账号名称",
                value=current_label,
                disabled=disabled or current_profile is None,
            )
            submitted = st.form_submit_button(
                "保存修改",
                disabled=disabled or current_profile is None,
            )
            if not submitted or not current_profile:
                return
            old_label = current_profile.label
            old_session_name = current_profile.session_name
            try:
                updated, message = store.rename_profile(current_profile.id, new_label)
                status, note = asyncio.run(test_profile_login(updated))
                store.update_login_status(updated.id, status, note)
                logger.info(
                    "登录状态重新检测：账号=%s 状态=%s",
                    updated.label,
                    status,
                )
                st.success(message)
                if status == LOGIN_OK:
                    st.success("修改成功，账号登录状态：已登录")
                else:
                    st.warning(f"修改成功，账号登录状态：{status}。{note}")
                write_api_refresh_state(
                    "done",
                    "账号登录状态刷新完成",
                    profile_status_counts(store.list_profiles()),
                    auto_started=True,
                )
                st.rerun()
            except Exception as exc:
                logger.warning(
                    "账号名称修改失败：旧名称=%s 旧session=%s 原因=%s",
                    old_label,
                    old_session_name,
                    exc,
                )
                st.error(f"保存失败：{exc}")


def render_profile_login_form(store: ApiProfileStore, profile_id: int) -> None:
    profile = store.get(profile_id)
    if not profile:
        return

    expand_login = st.session_state.get("api_profile_login_profile_id") == profile_id
    with st.expander("首次登录 / 验证码登录", expanded=expand_login):
        if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
            st.caption("当前账号类型：StringSession")
            st.caption(f"StringSession：{mask_string_session(profile.string_session)}")
            status, note = asyncio.run(check_api_profile_authorized(profile))
            store.update_login_status(profile.id, status, note)
            if status == LOGIN_OK:
                st.success("该 StringSession 账号已登录")
            else:
                st.warning(f"该 StringSession 未登录或已失效。{note}")
                st.caption("请重新生成并导入有效 StringSession。")
            return
        st.caption(f"当前会话文件名：{profile.session_name}")
        st.caption(f"当前 session 路径：{session_file_path(profile.session_name)}")
        if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
            st.caption("当前账号类型：Session文件，可通过验证码重新登录并覆盖/更新原 session 文件。")
        status, note = asyncio.run(check_api_profile_authorized(profile))
        store.update_login_status(profile.id, status, note)
        if status == LOGIN_OK:
            st.success("该账号已登录")
        else:
            st.info("该账号未登录，请发送验证码并完成登录")
            if note:
                st.caption(note)
            if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
                if profile.phone:
                    st.caption(f"验证码将发送到：{profile.phone}")
                else:
                    st.warning("该 session 文件账号缺少手机号，无法发送验证码。")
        if st.button("发送验证码", key=f"send_code_{profile_id}"):
            ok, phone_code_hash, message = asyncio.run(send_login_code(profile))
            if ok:
                st.session_state[f"phone_code_hash_{profile_id}"] = phone_code_hash
                if not phone_code_hash:
                    store.update_login_status(profile.id, LOGIN_OK, "登录成功")
                    write_api_refresh_state(
                        "done",
                        "账号登录状态刷新完成",
                        {LOGIN_OK: 1, LOGIN_UNKNOWN: 0, LOGIN_FAILED: 0, LOGIN_COOLDOWN: 0},
                        auto_started=True,
                    )
                    st.rerun()
                st.success(message)
            else:
                store.update_login_status(profile.id, "登录失败", message)
                st.error(f"发送失败：{message}")

        with st.form(f"complete_login_{profile_id}"):
            code = st.text_input("验证码")
            password = st.text_input("两步验证密码", type="password")
            submitted = st.form_submit_button("提交验证码")
            if submitted:
                phone_code_hash = st.session_state.get(f"phone_code_hash_{profile_id}", "")
                if not phone_code_hash:
                    st.error("请先发送验证码")
                    return
                status, note = asyncio.run(
                    complete_login(profile, code, phone_code_hash, password)
                )
                store.update_login_status(profile.id, status, note)
                if status == LOGIN_OK:
                    refreshed = store.get(profile.id)
                    if refreshed:
                        verified_status, verified_note = asyncio.run(
                            check_api_profile_authorized(refreshed)
                        )
                        store.update_login_status(refreshed.id, verified_status, verified_note)
                        status, note = verified_status, verified_note
                if status == LOGIN_OK:
                    st.session_state.pop(f"phone_code_hash_{profile_id}", None)
                    st.session_state.pop("api_profile_login_profile_id", None)
                    write_api_refresh_state(
                        "done",
                        "账号登录状态刷新完成",
                        {LOGIN_OK: 1, LOGIN_UNKNOWN: 0, LOGIN_FAILED: 0, LOGIN_COOLDOWN: 0},
                        auto_started=True,
                    )
                    logger.info(
                        "API账号=%s 验证码登录成功，状态已更新为已登录",
                        profile.label,
                    )
                    st.success("登录成功")
                    st.rerun()
                else:
                    st.warning(f"登录状态：{status}。{note}")


def start_api_profile_status_refresh() -> None:
    state = read_api_refresh_state()
    if state.get("refresh_status") == "running":
        started_at = float(state.get("started_at", 0) or 0)
        if time() - started_at <= API_REFRESH_TIMEOUT_SECONDS:
            return
        write_api_refresh_state(
            "timeout",
            "账号登录状态刷新超时，请点击“刷新账号状态”重试",
        )
        logger.warning("API账号状态刷新超时")
        return

    store = ApiProfileStore(DB_PATH)
    profiles = store.list_profiles()
    write_api_refresh_state(
        "running",
        "正在刷新账号登录状态，请稍候...",
        counts=profile_status_counts(profiles),
        total=len(profiles),
        current_index=0,
        current_label="",
        auto_started=False,
    )

    def refresh() -> None:
        try:
            store = ApiProfileStore(DB_PATH)
            counts = asyncio.run(
                refresh_all_login_status_with_progress(
                    store,
                    progress=lambda index, total, profile, _status: write_api_refresh_state(
                        "running",
                        "正在刷新账号登录状态，请稍候...",
                        counts=profile_status_counts(store.list_profiles()),
                        total=total,
                        current_index=index,
                        current_label=profile.label,
                        auto_started=False,
                    ),
                )
            )
            final_profiles = store.list_profiles()
            write_api_refresh_state(
                "done",
                "账号登录状态刷新完成",
                {**counts, **profile_status_counts(final_profiles)},
                total=len(final_profiles),
                current_index=len(final_profiles),
                current_label="",
                auto_started=False,
            )
        except Exception as exc:
            logger.warning("API 账号状态后台刷新失败：%s", exc)
            write_api_refresh_state(
                "failed",
                f"账号登录状态刷新失败：{exc}",
                counts=profile_status_counts(ApiProfileStore(DB_PATH).list_profiles()),
                auto_started=False,
            )

    threading.Thread(target=refresh, daemon=True).start()


def read_api_refresh_state() -> dict[str, object]:
    if not API_REFRESH_STATE_PATH.exists():
        return {"refresh_status": "idle"}
    try:
        state = json.loads(API_REFRESH_STATE_PATH.read_text(encoding="utf-8"))
        status = str(state.get("refresh_status") or "idle")
        if status == "running":
            started_at = float(state.get("started_at", 0) or 0)
            if started_at and time() - started_at > API_REFRESH_TIMEOUT_SECONDS:
                state["refresh_status"] = "timeout"
                state["message"] = "账号登录状态刷新超时，请点击“刷新账号状态”重试"
                state["finished_at"] = time()
                state["auto_started"] = True
                API_REFRESH_STATE_PATH.write_text(
                    json.dumps(state, ensure_ascii=False, default=str),
                    encoding="utf-8",
                )
                logger.warning("API账号状态刷新超时")
        return state
    except Exception as exc:
        logger.warning("读取 API 账号刷新状态失败：%s", exc)
        return {"refresh_status": "failed", "message": str(exc)}


def write_api_refresh_state(
    refresh_status: str,
    message: str = "",
    counts: dict[str, int] | None = None,
    total: int | None = None,
    current_index: int | None = None,
    current_label: str = "",
    auto_started: bool = False,
    finished_at: float | None = None,
) -> None:
    API_REFRESH_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    previous: dict[str, object] = {}
    if API_REFRESH_STATE_PATH.exists():
        try:
            previous = json.loads(API_REFRESH_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            previous = {}
    state: dict[str, object] = {
        "refresh_status": refresh_status,
        "message": message,
        "counts": counts or {},
        "auto_started": auto_started,
    }
    if total is not None:
        state["total"] = total
    if current_index is not None:
        state["current_index"] = current_index
    if current_label:
        state["current_label"] = current_label
    if refresh_status == "running":
        previous_started = float(previous.get("started_at", 0) or 0)
        state["started_at"] = previous_started if previous.get("refresh_status") == "running" and previous_started else time()
    else:
        state["finished_at"] = finished_at if finished_at is not None else time()
    API_REFRESH_STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def render_api_refresh_status() -> None:
    state = read_api_refresh_state()
    status = str(state.get("refresh_status") or "idle")
    message = str(state.get("message") or "")
    if status == "running":
        st.session_state["api_refresh_was_running"] = True
        current_index = int(state.get("current_index", 0) or 0)
        total = int(state.get("total", 0) or 0)
        current_label = str(state.get("current_label") or "-")
        st.info(
            f"{message or '正在刷新账号登录状态，请稍候...'}\n\n"
            f"当前进度：{current_index}/{total}\n\n"
            f"当前账号：{current_label}"
        )
    elif status == "done":
        counts_text = format_refresh_counts(state.get("counts", {}), state.get("finished_at"))
        st.success(counts_text or "账号登录状态刷新完成")
        st.session_state.pop("api_refresh_was_running", None)
    elif status == "failed":
        st.error(message or "账号登录状态刷新失败")
        st.session_state.pop("api_refresh_was_running", None)
    elif status == "timeout":
        st.warning(message or "账号登录状态刷新超时，请点击“刷新账号状态”重试")
        st.session_state.pop("api_refresh_was_running", None)


def format_chinese_datetime(value: datetime | None = None) -> str:
    value = value or datetime.now()
    return f"{value.year}年{value.month}月{value.day}日 {value:%H:%M:%S}"


def format_refresh_update_time(value: object = None) -> str:
    if isinstance(value, datetime):
        return format_chinese_datetime(value)
    if isinstance(value, (int, float)) and value:
        return format_chinese_datetime(datetime.fromtimestamp(float(value)))
    if isinstance(value, str) and value:
        try:
            return format_refresh_update_time(float(value))
        except ValueError:
            try:
                return format_chinese_datetime(datetime.fromisoformat(value))
            except ValueError:
                return value
    return format_chinese_datetime()


def format_refresh_counts(counts: object, updated_at: object = None) -> str:
    if not isinstance(counts, dict):
        counts = {}
    return (
        "账号登录状态刷新完成："
        f"总数：{int(counts.get('total', 0) or 0)}，"
        f"已登录：{int(counts.get(LOGIN_OK, 0) or 0)}，"
        f"未登录：{int(counts.get(LOGIN_UNKNOWN, 0) or 0)}，"
        f"登录失败：{int(counts.get(LOGIN_FAILED, 0) or 0)}，"
        f"冷却中：{int(counts.get(LOGIN_COOLDOWN, 0) or 0)}，"
        f"可用于检查：{int(counts.get('available', 0) or 0)}。"
        f"更新时间：{format_refresh_update_time(updated_at)}"
    )


def first_nonempty_line(text: str) -> str:
    for line in text.splitlines():
        value = line.strip()
        if value:
            return value
    return ""


def parse_string_session_zip(
    zip_bytes: bytes,
    existing_sessions: set[str] | None = None,
    existing_labels: set[str] | None = None,
) -> dict[str, object]:
    result = parse_session_import_zip(
        zip_bytes,
        existing_string_sessions=existing_sessions,
        existing_labels=existing_labels,
        existing_session_names=set(),
    )
    return {
        "items": result["string_items"],
        "success": len(result["string_items"]),
        "duplicate": result["duplicate"],
        "invalid": result["invalid"],
        "non_txt": result["unsupported"],
    }


def zip_import_requires_manual_api_fields(
    zip_has_session_files: bool,
    zip_has_string_sessions: bool,
) -> bool:
    return zip_has_string_sessions and not zip_has_session_files


def zip_import_should_block_without_api(
    session_items: object,
    string_items: object,
    api_id: str,
    api_hash: str,
) -> bool:
    return bool(string_items) and not all([api_id, api_hash]) and not bool(session_items)


def parse_session_import_zip(
    zip_bytes: bytes,
    existing_string_sessions: set[str] | None = None,
    existing_labels: set[str] | None = None,
    existing_session_names: set[str] | None = None,
) -> dict[str, object]:
    existing_string_sessions = {
        value.strip() for value in (existing_string_sessions or set()) if value.strip()
    }
    used_string_sessions = set(existing_string_sessions)
    used_labels = set(existing_labels or set())
    used_session_names = {
        imported_session_basename(value) for value in (existing_session_names or set()) if value
    }
    used_session_names.update(
        path.stem for path in IMPORTED_SESSIONS_DIR.glob("*.session")
    )
    string_items: list[tuple[str, str]] = []
    json_entries: dict[str, tuple[PurePosixPath, dict[str, object]]] = {}
    session_entries: dict[str, tuple[PurePosixPath, bytes]] = {}
    duplicate = 0
    invalid = 0
    unsupported = 0

    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("zip 文件无法读取") from exc

    with archive:
        for info in archive.infolist():
            path = PurePosixPath(info.filename.replace("\\", "/"))
            if info.is_dir():
                continue
            if path.is_absolute() or ".." in path.parts:
                invalid += 1
                continue
            suffix = path.suffix.lower()
            if suffix not in {".txt", ".json", ".session"}:
                unsupported += 1
                continue
            try:
                raw = archive.read(info)
            except Exception:
                invalid += 1
                continue
            stem_key = path.with_suffix("").as_posix()
            if suffix == ".txt":
                try:
                    string_session = first_nonempty_line(raw.decode("utf-8-sig"))
                except Exception:
                    invalid += 1
                    continue
                if not string_session:
                    invalid += 1
                    continue
                if string_session in used_string_sessions:
                    duplicate += 1
                    continue
                label = unique_string_session_label(path.name, used_labels)
                used_string_sessions.add(string_session)
                used_labels.add(label)
                string_items.append((label, string_session))
            elif suffix == ".json":
                try:
                    payload = json.loads(raw.decode("utf-8-sig"))
                except Exception:
                    invalid += 1
                    continue
                if not isinstance(payload, dict):
                    invalid += 1
                    continue
                json_entries[stem_key] = (path, payload)
            elif suffix == ".session":
                if not raw:
                    invalid += 1
                    continue
                session_entries[stem_key] = (path, raw)

    session_items: list[dict[str, object]] = []
    for stem_key, (json_path, payload) in json_entries.items():
        session_entry = session_entries.get(stem_key)
        if session_entry is None:
            invalid += 1
            continue
        api_id = payload.get("api_id")
        api_hash = str(payload.get("api_hash") or "").strip()
        try:
            parsed_api_id = int(api_id)
        except (TypeError, ValueError):
            invalid += 1
            continue
        if not api_hash:
            invalid += 1
            continue
        phone = str(payload.get("phone") or "").strip()
        session_path, session_bytes = session_entry
        logger.info(
            "zip session 配对：json文件=%s session文件=%s phone=%s api_id存在=%s session大小=%s",
            json_path,
            session_path,
            phone or "-",
            bool(api_id),
            len(session_bytes),
        )
        raw_label = phone or json_path.stem
        label = unique_string_session_label(raw_label, used_labels)
        session_name = unique_imported_session_name(json_path.stem, used_session_names)
        used_labels.add(label)
        used_session_names.add(session_name)
        note = session_file_note_from_json(payload)
        session_items.append(
            {
                "label": label,
                "api_id": parsed_api_id,
                "api_hash": api_hash,
                "phone": phone,
                "session_name": session_name,
                "json_file": str(json_path),
                "session_file": str(session_path),
                "session_bytes": session_bytes,
                "note": note,
            }
        )

    for stem_key in session_entries:
        if stem_key not in json_entries:
            invalid += 1

    return {
        "string_items": string_items,
        "session_items": session_items,
        "duplicate": duplicate,
        "invalid": invalid,
        "unsupported": unsupported,
    }


def unique_string_session_label(filename: str, used_labels: set[str]) -> str:
    base = sanitize_string_session_label(filename)
    for index in range(1, 1000):
        suffix = "" if index == 1 else f"_{index}"
        limit = max(1, 30 - len(suffix))
        candidate = f"{base[:limit]}{suffix}"
        try:
            candidate = validate_profile_label(candidate)
        except ValueError:
            candidate = f"string_session{suffix}"
        if candidate not in used_labels:
            return candidate
    raise ValueError("账号名称冲突过多，请调整 zip 内文件名")


def sanitize_string_session_label(filename: str) -> str:
    stem = Path(filename).stem.strip()
    value = "".join("_" if char in '/\\:*?"<>|' else char for char in stem)
    value = value.strip(" ._")
    if not value:
        return "string_session"
    return value[:30]


def unique_imported_session_name(stem: str, used_session_names: set[str]) -> str:
    base = sanitize_session_basename(stem)
    for index in range(1, 1000):
        suffix = "" if index == 1 else f"_{index}"
        limit = max(1, 80 - len(suffix))
        candidate = f"{base[:limit]}{suffix}"
        if candidate not in used_session_names:
            return candidate
    raise ValueError("session 文件名冲突过多，请调整 zip 内文件名")


def sanitize_session_basename(stem: str) -> str:
    value = Path(stem).stem.strip()
    value = "".join("_" if char in '/\\:*?"<>|' else char for char in value)
    value = value.strip(" ._")
    return value or "imported_session"


def imported_session_basename(session_name: str) -> str:
    path = Path(str(session_name))
    return path.stem


def session_file_note_from_json(payload: dict[str, object]) -> str:
    parts = []
    for key in ["app_title", "device", "device_model", "system_version"]:
        value = str(payload.get(key) or "").strip()
        if value:
            parts.append(f"{key}={value}")
    if not parts:
        return "zip 导入 session 文件"
    return "zip 导入 session 文件；" + "；".join(parts)


def save_imported_session_file(session_name: str, session_bytes: bytes) -> str:
    safe_name = sanitize_session_basename(session_name)
    IMPORTED_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = IMPORTED_SESSIONS_DIR / f"{safe_name}.session"
    if path.exists():
        raise FileExistsError(f"session 文件已存在：{path}")
    path.write_bytes(session_bytes)
    return str(IMPORTED_SESSIONS_DIR / safe_name)


def build_session_file_note(json_note: str, user_note: str) -> str:
    notes = [note.strip() for note in [json_note, user_note] if note and note.strip()]
    return "；".join(notes)


def existing_string_sessions(store: ApiProfileStore) -> set[str]:
    return {
        profile.string_session.strip()
        for profile in store.list_profiles()
        if profile.account_type == ACCOUNT_TYPE_STRING_SESSION
        and profile.string_session.strip()
    }


def account_display_map() -> dict[int, str]:
    try:
        profiles = ApiProfileStore(DB_PATH).list_profiles()
    except Exception:
        return {}
    return {profile.id: profile.phone.strip() or profile.label for profile in profiles}


def api_profile_rows(profiles: list[ApiProfile]) -> list[dict[str, str]]:
    return [
        {
            "序号": str(index),
            "状态": profile_status(profile),
            "账号名称": profile.label,
            "账号类型": api_profile_type_label(profile),
            "手机号": profile.phone or "-",
            "是否启用": "启用" if profile.enabled else "停用",
            "登录状态": profile.login_status,
            "会话文件名": api_profile_session_display(profile),
            "StringSession": api_profile_string_session_display(profile),
            "API密钥": mask_api_hash(profile.api_hash),
            "最近使用时间": format_thai_time(profile.last_used_at),
            "冷却到期时间": format_thai_time(profile.cooldown_until),
            "备注": api_profile_note(profile),
        }
        for index, profile in enumerate(profiles, start=1)
    ]


def api_profile_type_label(profile: ApiProfile) -> str:
    if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
        return "StringSession"
    if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
        return "Session文件"
    return "手机号登录"


def api_profile_session_display(profile: ApiProfile) -> str:
    if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
        return STRING_SESSION_DISPLAY_NAME
    return profile.session_name


def api_profile_string_session_display(profile: ApiProfile) -> str:
    if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
        return mask_string_session(profile.string_session)
    return "-"


def profile_option_label(profile: ApiProfile) -> str:
    if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
        account = "StringSession"
    elif profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
        account = profile.phone or profile.session_name
    else:
        account = profile.phone
    return f"{profile.label} / {account or '-'}"


def api_profile_note(profile: ApiProfile) -> str:
    if profile.login_status == LOGIN_UNKNOWN and profile.note == "session 文件不存在":
        return missing_session_note(profile.session_name)
    return profile.note


def render_api_profile_table(profiles: list[ApiProfile], selected_filter: str = "全部") -> None:
    filtered_profiles = [
        profile for profile in profiles if profile_matches_api_filter(profile, selected_filter)
    ]
    rows = api_profile_rows(filtered_profiles)
    st.caption(f"当前筛选：{selected_filter} · 显示 {len(filtered_profiles)} / {len(profiles)} 个账号")
    if not rows:
        st.info("当前筛选条件下暂无 API 账号")
        return
    df = pd.DataFrame(rows)
    styled = df.style.map(status_cell_style, subset=["状态", "登录状态", "是否启用"])
    st.dataframe(styled, width="stretch", height=420, hide_index=True)


def profile_status(profile: ApiProfile) -> str:
    if not profile.enabled:
        return "停用"
    if profile.cooldown_until and profile.cooldown_until > datetime_now_utc():
        return "冷却中"
    if profile.login_status == "异常暂停":
        return "异常暂停"
    if profile.login_status == LOGIN_OK:
        return "已登录"
    if profile.login_status == "冷却中":
        return "冷却中"
    if profile.login_status == "登录失败":
        return "登录失败"
    return "未登录"


def render_importer(disabled: bool = False) -> None:
    render_section_title("导入用户名")
    if is_api_refresh_running():
        st.info("API 账号状态刷新中，暂时不能导入用户名或开始检查。")
    elif disabled:
        st.info("检查运行中，用户名导入暂不可操作")
    uploaded = st.file_uploader(
        "上传 .csv / .txt / .xlsx",
        type=["csv", "txt", "xlsx"],
        disabled=disabled,
        key="username_import_upload",
    )
    if uploaded is not None:
        try:
            usernames = import_usernames(uploaded.name, uploaded)
        except Exception as exc:
            st.error(f"导入失败：{exc}")
            return
        st.session_state["imported_usernames"] = usernames
        st.session_state["imported_usernames_file_name"] = uploaded.name
        st.session_state["current_data_file_name"] = display_data_file_name(uploaded.name)
    else:
        usernames = list(st.session_state.get("imported_usernames") or [])
        if not usernames:
            return

    imported_name = str(st.session_state.get("imported_usernames_file_name") or "上次上传文件")
    st.success(f"已解析 {len(usernames)} 个用户名：{imported_name}")
    st.dataframe(
        [
            {
                "用户名": username,
                "备注": "机器人用户名" if is_bot_username(username) else "",
            }
            for username in usernames
        ],
        width="stretch",
        height=320,
    )

    if st.button("保存为当前用户名列表", type="primary", disabled=disabled):
        save_usernames_csv(usernames, USERS_PATH)
        st.session_state["current_data_file_name"] = imported_name
        st.success(f"已保存到 {USERS_PATH}")


def render_actions(disabled: bool = False) -> None:
    render_section_title("检查与导出")
    job = current_check_job()
    running = bool(job and job.get("status") == "running")
    starting = bool(st.session_state.get("dashboard_start_requested"))
    if starting and not running and not st.session_state.get("dashboard_start_in_progress"):
        st.session_state.pop("dashboard_start_requested", None)
        starting = False
    blocked = running or disabled or starting
    if disabled:
        st.info("API 账号状态刷新中，暂时不能导入用户名或开始检查。")
    if starting and not running:
        st.info("正在启动检查任务，请稍候...")
    store = ApiProfileStore(DB_PATH)
    profiles = store.list_profiles()
    mode_locked = running or starting
    mode_default = api_mode_for_job(job) if mode_locked else str(st.session_state.get("api_mode") or "自动分配")
    execution_default = (
        display_execution_mode(job.get("execution_mode", SERIAL_EXECUTION_MODE))
        if mode_locked and job
        else display_execution_mode(st.session_state.get("execution_mode", SERIAL_EXECUTION_MODE))
    )
    with st.container(key="actions_params_panel"):
        render_subsection_header("检查参数", "设置账号分配方式和本次检查执行模式。")
        render_subsection_header("账号分配方式")
        if mode_locked:
            render_static_segmented_choice("账号分配方式", ["自动分配", "手动选择"], mode_default)
            mode = mode_default
            st.caption(f"本次任务实际账号分配方式：{mode_default}")
        else:
            mode = segmented_choice(
                "账号分配方式",
                ["自动分配", "手动选择"],
                mode_default,
                key="api_mode_selector",
                disabled=blocked,
                label_visibility="collapsed",
            )
            st.caption("自动分配会使用当前可用账号；手动选择仅使用勾选账号。")
        st.markdown("<div style='height: 10px'></div>", unsafe_allow_html=True)
        render_subsection_header("检查执行模式")
        if mode_locked:
            render_static_segmented_choice(
                "检查执行模式",
                [SERIAL_EXECUTION_MODE, CONCURRENT_EXECUTION_MODE],
                execution_default,
            )
            execution_mode = execution_default
            st.caption(f"本次任务实际检查执行模式：{execution_default}")
        else:
            execution_mode = segmented_choice(
                "检查执行模式",
                [SERIAL_EXECUTION_MODE, CONCURRENT_EXECUTION_MODE],
                execution_default,
                key="execution_mode_selector",
                disabled=blocked,
                label_visibility="collapsed",
            )
            st.caption("串行轮询逐个查询；并发轮询按可用账号并行分配。")
        selected_profile_ids: list[int] | None = None
        if mode == "手动选择":
            if mode_locked and job:
                selected_profile_ids = (
                    job.get("selected_profile_ids")
                    if isinstance(job.get("selected_profile_ids"), list)
                    else []
                )
                st.caption(f"本次任务手动选择账号：{len(selected_profile_ids)} 个")
            else:
                options = {profile_option_label(p): p.id for p in profiles if p.enabled}
                selected_names = st.multiselect(
                    "选择本次检查使用的 API 账号",
                    list(options.keys()),
                    disabled=blocked,
                    key="manual_api_selected_names",
                )
                selection_order = st.session_state.get("manual_api_selection_order", [])
                selection_order = [name for name in selection_order if name in selected_names]
                for name in selected_names:
                    if name not in selection_order:
                        selection_order.append(name)
                st.session_state["manual_api_selection_order"] = selection_order
                selected_profile_ids = [options[name] for name in selection_order]
                if not selected_profile_ids:
                    st.caption("请至少选择一个 API 账号")
        st.markdown("<div style='height: 14px'></div>", unsafe_allow_html=True)
        if not mode_locked:
            st.session_state["api_mode"] = mode
            st.session_state["selected_profile_ids"] = selected_profile_ids
            st.session_state["execution_mode"] = execution_mode

        query_wait_settings = render_query_wait_controls(execution_mode, blocked)
    data_file_name = current_data_file_name(job)

    with st.container(key="actions_precheck_panel"):
        risk = render_task_risk_precheck(
            profiles,
            selected_profile_ids,
            execution_mode,
            query_wait_settings,
            data_file_name,
        )
        high_risk_confirmed = True
        if risk and risk.requires_confirmation:
            high_risk_confirmed = st.checkbox(
                "我已了解风险，仍要继续检查",
                key="confirm_high_risk_check",
                disabled=blocked,
            )
            st.markdown("<div style='height: 8px'></div>", unsafe_allow_html=True)
            st.warning("高风险确认：数据量较大，长时间连续查询可能触发 Telegram 限制。建议分批检查。")
    st.session_state["high_risk_confirmed"] = high_risk_confirmed

    with st.container(key="actions_operations_panel"):
        render_subsection_header("检查操作与导出文件")
        operation_cols = st.columns([2, 3])
        with operation_cols[0]:
            start_col, stop_col = st.columns(2)
            with start_col:
                start_label = "正在启动中…" if starting and not running else ("正在检查中…" if running else "开始单次检查")
                start_help = (
                    "检查任务运行中，不能重复启动。"
                    if running
                    else "检查任务正在启动，请稍候。"
                    if starting
                    else None
                )
                if st.button(
                    start_label,
                    type="primary",
                    width="stretch",
                    disabled=blocked or not high_risk_confirmed,
                    help=start_help,
                ):
                    remember_stable_job_snapshot(job)
                    st.session_state[STARTUP_SNAPSHOT_UNTIL_KEY] = time() + STARTUP_SNAPSHOT_SECONDS
                    st.session_state["dashboard_start_requested"] = True
                    st.session_state["dashboard_start_in_progress"] = True
                    start_notice = st.empty()
                    start_notice.info("正在启动检查任务，请稍候...")
                    with st.spinner("正在准备任务..."):
                        try:
                            started_job_id = start_check_from_dashboard()
                        except Exception as exc:
                            st.session_state.pop("dashboard_start_requested", None)
                            st.session_state.pop("dashboard_start_in_progress", None)
                            start_notice.empty()
                            st.error(f"启动失败：{exc}")
                            return
                    st.session_state.pop("dashboard_start_requested", None)
                    st.session_state.pop("dashboard_start_in_progress", None)
                    if started_job_id:
                        job = current_check_job()
                        remember_stable_job_snapshot(job)
                        running = bool(job and job.get("status") == "running")
                        starting = False
                        blocked = running or disabled
                        if running:
                            start_notice.empty()
                            st.rerun()
                        else:
                            start_notice.empty()
                            st.error("启动失败：检查任务未进入运行状态")
                            return
                    else:
                        start_notice.empty()
                        return

            with stop_col:
                if running and job:
                    stop_requested = bool(
                        job.get("stop_requested") or st.session_state.get("stop_requested_notice")
                    )
                    if st.button(
                        "正在终止..." if stop_requested else "终止单次检查",
                        width="stretch",
                        disabled=stop_requested,
                    ):
                        request_stop_job(str(job.get("id")), job)
                        st.session_state["stop_requested_notice"] = True
                        st.rerun()
                else:
                    st.button("终止单次检查", width="stretch", disabled=True)
            if running and job and (job.get("stop_requested") or st.session_state.get("stop_requested_notice")):
                st.warning("已收到终止请求，当前 username 完成后停止")

        with operation_cols[1]:
            export_col, pending_col = st.columns(2)
            with export_col:
                if st.button("导出最新 CSV", width="stretch", disabled=running):
                    with st.spinner("正在导出最新 CSV..."):
                        db = StatusDatabase(DB_PATH)
                        records = db.latest_current_batch()
                        latest_job = db.latest_data_job()
                        result = export_records(
                            records,
                            DEFAULT_EXPORT_PATH,
                            latest_job,
                            account_display_map=account_display_map(),
                        )
                    job_status = result.job_status or display_job_status(latest_job)
                    st.success("导出成功，已生成 2 个文件：")
                    st.markdown(
                        f"""
                        最新结果文件：  
                        `{DEFAULT_EXPORT_PATH}`

                        历史备份文件：  
                        `{result.timestamp_path}`

                        说明：  
                        `latest_status.csv` 会被每次导出覆盖，用于查看最新结果。  
                        泰国时间文件不会覆盖，用于历史留档。

                        检查任务状态：`{job_status or '-'}`

                        记录数量：`{result.count}`
                        """
                    )

            with pending_col:
                if st.button("导出未完成用户名", width="stretch", disabled=running):
                    with st.spinner("正在导出未完成用户名..."):
                        export_pending_from_dashboard()

            if st.button("打开导出文件位置", width="stretch", disabled=running):
                with st.spinner("正在打开导出文件位置..."):
                    open_export_location()
                st.success("已打开导出文件位置")

    render_anchor("actions-status")
    with st.container(key="actions_runtime_panel"):
        raw_status_job = current_check_job()
        if dashboard_job_needs_live_refresh(raw_status_job):
            render_check_status_fragment()
        else:
            render_check_status_panel(raw_status_job)
    render_anchor("actions-results")
    with st.container(key="actions_results_panel"):
        render_results()


def render_query_wait_controls(
    execution_mode: str,
    disabled: bool = False,
) -> tuple[int, int]:
    render_subsection_header("查询等待时长")
    serial, concurrent = prepare_query_wait_settings_state()
    cols = st.columns(2)
    with cols[0]:
        serial = int(
            st.number_input(
                "串行轮询等待秒数",
                min_value=MIN_QUERY_DELAY_SECONDS,
                max_value=MAX_QUERY_DELAY_SECONDS,
                step=1,
                key="serial_query_delay_seconds",
                disabled=disabled,
            )
        )
        st.caption(f"串行轮询每次查询后等待 {serial} 秒")
    with cols[1]:
        concurrent = int(
            st.number_input(
                "并发轮询等待秒数",
                min_value=MIN_QUERY_DELAY_SECONDS,
                max_value=MAX_QUERY_DELAY_SECONDS,
                step=1,
                key="concurrent_query_delay_seconds",
                disabled=disabled,
            )
        )
        st.caption(f"并发轮询每个账号每次查询后等待 {concurrent} 秒")
    serial, concurrent = normalize_query_wait_settings(
        serial,
        concurrent,
    )
    st.caption(
        f"{query_wait_description(execution_mode, serial, concurrent)}。可输入 2 到 10 秒。"
    )
    return serial, concurrent


def render_task_risk_precheck(
    profiles: list[ApiProfile],
    selected_profile_ids: list[int] | None,
    execution_mode: str,
    query_wait_settings: tuple[int, int] | None = None,
    data_file_name: str | None = None,
):
    try:
        usernames = load_usernames(USERS_PATH)
    except Exception:
        return None
    if not usernames:
        return None
    selected = profiles
    if selected_profile_ids:
        selected_set = set(selected_profile_ids)
        selected = [profile for profile in profiles if profile.id in selected_set]
    serial_delay, concurrent_delay = query_wait_settings or current_query_wait_settings()
    if is_concurrent_execution_mode(execution_mode):
        risk = calculate_task_risk(
            len(usernames),
            selected,
            rate_limit_seconds=concurrent_delay,
        )
    else:
        risk = calculate_task_risk(
            len(usernames),
            selected,
            rate_limit_seconds=serial_delay,
            parallel_account_limit=1,
        )
    render_subsection_header("预检统计", "根据当前用户名列表和 API 账号状态估算")
    render_metric_grid(
        [
            ("本次用户名", risk.total_usernames, "", "blue"),
            (
                "本次预检可用账号",
                risk.available_api_count,
                f"已登录 {risk.logged_in_api_count}",
                "green",
                True,
            ),
            ("本次预检冷却账号", risk.cooldown_api_count, "", "orange"),
            ("风险等级", risk.risk_level, "", risk_tone(risk.risk_level), True),
        ],
        columns=4,
    )
    render_metric_grid(
        [
            ("当前数据文件", display_data_file_name(data_file_name), "本次检查数据来源", "blue"),
            ("理论速度", f"约 {risk.speed_per_minute:.0f} 条/分钟", "按当前执行模式估算", "blue"),
            ("预计耗时", format_estimated_hours(risk.estimated_hours), "不含人工暂停时间", "blue"),
            ("单账号平均任务量", f"约 {risk.average_per_api} 条", "平均分配参考值", "blue"),
        ],
        columns=4,
    )
    if risk.available_api_count == 0:
        st.warning("当前无可用 API 账号，检查已暂停 / 请等待冷却恢复。")
    return risk


def export_pending_from_dashboard() -> None:
    db = StatusDatabase(DB_PATH)
    job = db.latest_check_job()
    if (job is None or not job.input_usernames) and USERS_PATH.exists():
        try:
            usernames = load_usernames(USERS_PATH)
            plan = build_resume_plan(db, usernames)
            job = plan.previous_job
        except Exception:
            job = None
    if job is None or not job.input_usernames:
        st.error("没有可导出未完成用户名的检查任务")
        return
    result = export_pending_usernames(db, job)
    st.success(f"已导出未完成用户名 {result.count} 个")
    st.markdown(
        f"""
        最新未完成用户名文件：  
        `{result.latest_path}`

        历史备份文件：  
        `{result.timestamp_path}`
        """
    )


def remaining_count(done: int, total: int) -> int:
    return max(total - done, 0)


def stop_message(prefix: str, done: int, total: int, last_username: object) -> str:
    return (
        f"{prefix}，已完成 {done}/{total}，"
        f"剩余 {remaining_count(done, total)} 条用户名未完成检查，"
        f"最后检查用户名：{last_username or '-'}"
    )


def auto_export_job(db: StatusDatabase, job_id: str, title: str = "") -> str:
    if latest_job_value(job_id, "auto_export_done", False):
        return str(latest_job_value(job_id, "auto_export_message", "") or "")
    job = sync_db_job_counts(db, job_id) or db.latest_check_job()
    if job is None or job.id != job_id:
        return ""
    records = db.records_for_job(job)
    latest_result = export_records(
        records,
        DEFAULT_EXPORT_PATH,
        job,
        account_display_map=account_display_map(),
    )
    pending_result = export_pending_usernames(db, job)
    message = (
        (f"{title}\n\n" if title else "")
        + "已自动导出最新 CSV：\n"
        f"`{latest_result.latest_path}`\n\n"
        f"`{latest_result.timestamp_path}`\n\n"
        "已自动导出未完成用户名：\n"
        f"`{pending_result.latest_path}`\n\n"
        f"`{pending_result.timestamp_path}`"
    )
    update_job(
        job_id,
        auto_export_done=True,
        auto_export_message=message,
        auto_export_latest_path=str(latest_result.latest_path),
        auto_export_latest_backup_path=str(latest_result.timestamp_path),
        auto_export_pending_path=str(pending_result.latest_path),
        auto_export_pending_backup_path=str(pending_result.timestamp_path),
    )
    return message


def try_auto_export_job(db: StatusDatabase, job_id: str, title: str = "") -> str:
    try:
        return auto_export_job(db, job_id, title)
    except Exception as exc:  # pragma: no cover - exercised through UI/background threads.
        logger.exception("自动导出失败，job_id=%s", job_id)
        message = (f"{title}\n\n" if title else "") + f"自动导出失败：{exc}"
        update_job(
            job_id,
            auto_export_done=False,
            auto_export_message=message,
            auto_export_error=str(exc),
            message=message,
        )
        return message


def sync_db_job_counts(db: StatusDatabase, job_id: str):
    job = db.get_check_job(job_id)
    if job is None:
        return None
    records = db.records_for_job_id(job_id)
    completed_count = len(records)
    fields: dict[str, object] = {
        "completed_count": completed_count,
        "failed_count": sum(1 for record in records if is_query_failure_record(record)),
        "skipped_bot_count": sum(1 for record in records if record.status == "bot_username"),
        "skipped_channel_count": sum(
            1 for record in records if record.status == "channel_username"
        ),
    }
    if records:
        fields["last_username"] = records[-1].username
        fields["last_api_label"] = records[-1].api_label
    db.update_check_job(job_id, **fields)
    return db.get_check_job(job_id)


def current_check_job() -> dict[str, object] | None:
    job_id = st.session_state.get("check_job_id")
    with CHECK_JOBS_LOCK:
        running_jobs = [
            job for job in CHECK_JOBS.values() if job.get("status") == "running"
        ]
        if running_jobs:
            job = max(running_jobs, key=lambda item: float(item.get("started_at", 0)))
            st.session_state["check_job_id"] = job["id"]
            return job
        if job_id and job_id in CHECK_JOBS:
            return CHECK_JOBS[job_id]
        if CHECK_JOBS:
            job = max(
                CHECK_JOBS.values(),
                key=lambda item: float(item.get("started_at", 0)),
            )
            st.session_state["check_job_id"] = job["id"]
            return job
    running_db_state = current_running_db_job_state()
    if running_db_state:
        st.session_state["check_job_id"] = running_db_state.get("id")
        return running_db_state
    state = read_job_state()
    if state:
        if should_mark_interrupted_state(state):
            state = mark_interrupted_dashboard_job(state)
        st.session_state["check_job_id"] = state.get("id")
        return state
    interrupted = interrupted_running_db_job()
    if interrupted:
        return interrupted
    return None


def current_running_db_job_state() -> dict[str, object] | None:
    try:
        db_job = select_active_running_db_job()
    except Exception:
        return None
    if not db_job:
        return None
    state_hint = read_job_state()
    return check_job_record_to_dashboard_state(db_job, state_hint)


def select_active_running_db_job() -> CheckJobRecord | None:
    db = StatusDatabase(DB_PATH)
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT check_jobs.*,
                   (SELECT MAX(checked_at)
                    FROM status_history
                    WHERE job_id = check_jobs.id) AS latest_record_at
            FROM check_jobs
            WHERE status = 'running'
            ORDER BY started_at DESC
            """
        ).fetchall()
    selected = select_active_running_job_row(rows, datetime_now_utc())
    return db.get_check_job(str(selected["id"])) if selected else None


def select_active_running_job_row(rows: list[object], now: datetime) -> object | None:
    active_rows = [row for row in rows if running_job_row_is_active(row, now)]
    if not active_rows:
        return None
    return max(
        active_rows,
        key=lambda row: (
            running_job_activity_at(row) or datetime.min.replace(tzinfo=timezone.utc),
            int(row_value(row, "total_count", 0) or 0),
        ),
    )


def running_job_row_is_active(row: object, now: datetime) -> bool:
    activity_at = running_job_activity_at(row)
    if not activity_at:
        return False
    if activity_at.tzinfo is None:
        activity_at = activity_at.replace(tzinfo=timezone.utc)
    return (now - activity_at.astimezone(timezone.utc)).total_seconds() <= ACTIVE_RUNNING_JOB_WINDOW_SECONDS


def running_job_activity_at(row: object) -> datetime | None:
    candidates = [
        parse_datetime_value(row_value(row, "heartbeat_at")),
        parse_datetime_value(row_value(row, "latest_record_at")),
        parse_datetime_value(row_value(row, "started_at")),
    ]
    valid = [value.astimezone(timezone.utc) for value in candidates if value]
    return max(valid) if valid else None


def parse_datetime_value(value: object = None) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def row_value(row: object, key: str, default: object = None) -> object:
    try:
        return row[key]  # type: ignore[index]
    except Exception:
        return getattr(row, key, default)


def check_job_record_to_dashboard_state(
    job: CheckJobRecord,
    state_hint: dict[str, object] | None = None,
) -> dict[str, object]:
    state: dict[str, object] = {
        "id": job.id,
        "status": job.status,
        "total": job.total_count,
        "done": job.completed_count,
        "current_index": job.completed_count,
        "current_username": job.last_username,
        "current_api": job.last_api_label,
        "failed": job.failed_count,
        "skipped_bots": job.skipped_bot_count,
        "skipped_channels": job.skipped_channel_count,
        "stop_requested": job.stop_requested,
        "message": "正在运行" if job.status == "running" else job.stop_reason,
        "started_at": job.started_at.timestamp(),
        "input_usernames": job.input_usernames,
        "process_id": job.process_id,
        "heartbeat_at": job.heartbeat_at.isoformat() if job.heartbeat_at else "",
        "data_file_name": display_data_file_name(job.data_file_name),
    }
    if state_hint and state_hint.get("id") == job.id:
        for key in (
            "execution_mode",
            "serial_query_delay_seconds",
            "concurrent_query_delay_seconds",
            "active_workers",
            "cooldown_workers",
            "paused_workers",
            "worker_states",
            "selected_profile_ids",
            "data_file_name",
            "api_mode",
        ):
            if key in state_hint:
                state[key] = state_hint[key]
    return state


def interrupted_running_db_job() -> dict[str, object] | None:
    try:
        job = StatusDatabase(DB_PATH).latest_running_check_job()
    except Exception:
        return None
    if not job or not is_stale_db_job(job):
        return None
    state = {
        "id": job.id,
        "status": "exception_paused",
        "total": job.total_count,
        "done": job.completed_count,
        "current_index": job.completed_count,
        "current_username": job.last_username,
        "current_api": job.last_api_label,
        "message": "上次任务异常中断，可继续检查或导出未完成用户名",
        "started_at": job.started_at.timestamp(),
        "input_usernames": job.input_usernames,
        "data_file_name": display_data_file_name(job.data_file_name),
        "stop_requested": False,
    }
    return mark_interrupted_dashboard_job(state)


def is_stale_db_job(job) -> bool:
    if not job.heartbeat_at:
        return False
    age = datetime_now_utc() - job.heartbeat_at.astimezone(timezone.utc)
    return age.total_seconds() > 15


def should_mark_interrupted_state(state: dict[str, object]) -> bool:
    if state.get("status") != "running":
        return False
    job_id = str(state.get("id") or "")
    if job_id:
        try:
            db_job = StatusDatabase(DB_PATH).get_check_job(job_id)
        except Exception:
            db_job = None
        if db_job and is_stale_db_job(db_job):
            return True
    process_id = state.get("process_id")
    if not process_id:
        return False
    try:
        pid = int(process_id)
    except (TypeError, ValueError):
        return False
    return pid != os.getpid() and not is_process_alive(pid)


def is_process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def mark_interrupted_dashboard_job(state: dict[str, object]) -> dict[str, object]:
    job_id = str(state.get("id") or "")
    db = StatusDatabase(DB_PATH)
    synced_job = sync_db_job_counts(db, job_id) if job_id else None
    done = int(
        synced_job.completed_count
        if synced_job
        else state.get("done", state.get("current_index", 0)) or 0
    )
    total = int(synced_job.total_count if synced_job else state.get("total", 0) or 0)
    last_username = str(
        synced_job.last_username if synced_job else state.get("current_username") or ""
    )
    message = "上次任务异常中断，可继续检查或导出未完成用户名"
    state.update(
        status="exception_paused",
        message=(
            f"{message}，已完成 {done}/{total}，"
            f"剩余 {remaining_count(done, total)} 条用户名未完成检查，"
            f"最后检查用户名：{last_username or '-'}"
        ),
        stop_requested=False,
    )
    write_job_state(state)
    if job_id:
        try:
            db.update_check_job(
                job_id,
                status="exception_paused",
                ended_at=datetime_now_utc(),
                completed_count=done,
                total_count=total,
                last_username=last_username,
                stop_reason=message,
                export_note=message,
            )
        except Exception as exc:
            logger.warning("标记异常中断任务失败：%s", exc)
    return state


def update_job(job_id: str, **fields: object) -> None:
    with CHECK_JOBS_LOCK:
        job = CHECK_JOBS.get(job_id)
        if job is not None:
            job.update(fields)
            if fields.get("stop_requested") is not False and read_job_stop_requested(job_id):
                job["stop_requested"] = True
            write_job_state(job)
            touch_job_heartbeat(job_id)
            return
    state = read_job_state()
    if state and state.get("id") == job_id:
        state.update(fields)
        write_job_state(state)
        touch_job_heartbeat(job_id)


def touch_job_heartbeat(job_id: str) -> None:
    try:
        StatusDatabase(DB_PATH).update_check_job(
            job_id,
            process_id=os.getpid(),
            heartbeat_at=datetime_now_utc(),
        )
    except Exception as exc:
        logger.debug("更新任务心跳失败：%s", exc)


def start_job_heartbeat(job_id: str) -> None:
    def loop() -> None:
        while str(latest_job_value(job_id, "status", "")) == "running":
            touch_job_heartbeat(job_id)
            sleep(5)

    threading.Thread(target=loop, daemon=True).start()


def request_stop_current_job() -> None:
    job = current_check_job()
    if not job:
        return
    request_stop_job(str(job["id"]), job)


def request_stop_job(job_id: str, job: dict[str, object] | None = None) -> None:
    if job is None:
        with CHECK_JOBS_LOCK:
            job = CHECK_JOBS.get(job_id)
        if job is None:
            state = read_job_state()
            if state and state.get("id") == job_id:
                job = state
    if not job:
        return
    stop_event = job.get("stop_event")
    if isinstance(stop_event, threading.Event):
        stop_event.set()
    request_stop(DB_PATH, job_id, "收到终止请求", "dashboard")
    update_job(job_id, stop_requested=True, message="已收到终止请求，当前 username 完成后停止")
    logger.info("用户请求终止单次检查")
    logger.info("最后检查用户名：%s", job.get("current_username", "") or "-")
    logger.info("已完成 %s/%s", job.get("done", 0), job.get("total", 0))


def handle_stop_query_param() -> None:
    params = dict(st.query_params)
    stop_job_id = params.get("stop_check")
    if isinstance(stop_job_id, list):
        stop_job_id = stop_job_id[0] if stop_job_id else ""
    if not stop_job_id:
        return
    logger.info("收到终止参数 stop_check=%s", stop_job_id)
    request_stop_job(str(stop_job_id))
    st.query_params.clear()


def clear_stop_request_ui_state() -> None:
    st.session_state.pop("stop_requested_notice", None)
    if "stop_check" in st.query_params:
        del st.query_params["stop_check"]
    clear_stop_request()


def start_check_from_dashboard() -> str | None:
    existing_job = current_check_job()
    if existing_job and existing_job.get("status") == "running":
        return str(existing_job.get("id") or st.session_state.get("check_job_id") or "")
    clear_stop_request_ui_state()
    try:
        store = ApiProfileStore(DB_PATH)
        selected_profile_ids = st.session_state.get("selected_profile_ids")
        usernames = load_usernames(USERS_PATH)
        if not usernames:
            raise ConfigError("users.csv 中没有 username")
        if st.session_state.get("api_mode") == "手动选择" and not selected_profile_ids:
            raise ConfigError("请至少选择一个 API 账号")
        if st.session_state.get("api_mode") == "手动选择":
            validate_selected_profiles_for_check(store, selected_profile_ids)
        profiles = store.available_profiles(selected_profile_ids)
        if store.list_profiles() and not profiles:
            raise ConfigError("当前无可用 API 账号，检查已暂停 / 请等待冷却恢复")
        if st.session_state.get("api_mode") == "手动选择" and not profiles:
            raise ConfigError("所选 API 账号未登录、不可用或处于冷却中")
        execution_mode = display_execution_mode(
            st.session_state.get("execution_mode", SERIAL_EXECUTION_MODE)
        )
        serial_delay, concurrent_delay = current_query_wait_settings()
        risk_profiles = store.list_profiles()
        if selected_profile_ids:
            selected_set = set(selected_profile_ids)
            risk_profiles = [profile for profile in risk_profiles if profile.id in selected_set]
        if is_concurrent_execution_mode(execution_mode):
            risk = calculate_task_risk(
                len(usernames),
                risk_profiles,
                rate_limit_seconds=concurrent_delay,
            )
        else:
            risk = calculate_task_risk(
                len(usernames),
                risk_profiles,
                rate_limit_seconds=serial_delay,
                parallel_account_limit=1,
            )
        if risk.requires_confirmation and not st.session_state.get("high_risk_confirmed"):
            raise ConfigError("本次任务为高风险任务，请先勾选“我已了解风险，仍要继续检查”")
        mode_label = st.session_state.get("api_mode", "自动分配")
        logger.info("当前 API 分配模式：%s", mode_label)
        logger.info("本次可用 API 数量：%s", len(profiles))
        config = None if profiles else resolve_telegram_config(
            SimpleNamespace(api_id=None, api_hash=None, phone=None, session=None)
        )
        db = StatusDatabase(DB_PATH)
        resume_plan = build_resume_plan(db, usernames)
        if not resume_plan.pending_usernames:
            st.success("没有未完成用户名，无需继续检查")
            return None
        data_file_name = data_file_name_for_resume_plan(resume_plan)
    except (ConfigError, OSError, ValueError) as exc:
        st.error(f"无法开始检查：{exc}")
        return None

    job_id = resume_plan.job_id
    st.session_state["current_data_file_name"] = data_file_name
    stop_event = threading.Event()
    with CHECK_JOBS_LOCK:
        CHECK_JOBS[job_id] = {
            "id": job_id,
            "status": "running",
            "total": resume_plan.total_count,
            "current_index": resume_plan.completed_count,
            "current_username": "",
            "done": resume_plan.completed_count,
            "failed": 0,
            "skipped_bots": 0,
            "current_api": "",
            "execution_mode": execution_mode,
            "serial_query_delay_seconds": serial_delay,
            "concurrent_query_delay_seconds": concurrent_delay,
            "skipped_channels": 0,
            "active_workers": 0,
            "cooldown_workers": 0,
            "paused_workers": 0,
            "worker_states": [],
            "stop_requested": False,
            "process_id": os.getpid(),
            "records": [],
            "message": "正在运行",
            "stop_event": stop_event,
            "started_at": datetime.now(timezone.utc).timestamp(),
            "input_usernames": resume_plan.input_usernames,
            "pending_count": len(resume_plan.pending_usernames),
            "resume_from_job": bool(resume_plan.is_resume),
            "resume_completed_count": resume_plan.completed_count,
            "selected_profile_ids": selected_profile_ids,
            "data_file_name": data_file_name,
            "api_mode": mode_label,
        }
        write_job_state(CHECK_JOBS[job_id])
        remember_stable_job_snapshot(CHECK_JOBS[job_id])
    if resume_plan.is_resume:
        logger.info(
            "断点续检任务=%s 已完成 %s/%s，本次继续 %s 个用户名",
            job_id,
            resume_plan.completed_count,
            resume_plan.total_count,
            len(resume_plan.pending_usernames),
        )
    st.session_state["check_job_id"] = job_id
    thread = threading.Thread(
        target=run_check_job,
        args=(
            job_id,
            resume_plan.pending_usernames,
            profiles,
            config,
            store,
            stop_event,
            serial_delay,
            float(concurrent_delay),
        ),
        daemon=True,
    )
    thread.start()
    return job_id


def validate_selected_profiles_for_check(
    store: ApiProfileStore,
    selected_profile_ids: list[int] | None,
) -> None:
    if not selected_profile_ids:
        return
    for profile_id in selected_profile_ids:
        profile = store.get(profile_id)
        if profile and profile.login_status == LOGIN_UNKNOWN:
            raise ConfigError(f"账号 {profile.label} 未登录，不能用于检查。")


def run_check_job(
    job_id: str,
    usernames: list[str],
    profiles: list[ApiProfile],
    config: object | None,
    store: ApiProfileStore,
    stop_event: threading.Event,
    serial_query_delay_seconds: float = DEFAULT_SERIAL_QUERY_DELAY_SECONDS,
    concurrent_query_delay_seconds: float = DEFAULT_CONCURRENT_QUERY_DELAY_SECONDS,
) -> None:
    db = StatusDatabase(DB_PATH)
    original_total = int(latest_job_value(job_id, "total", len(usernames)) or len(usernames))
    resume_completed = int(latest_job_value(job_id, "resume_completed_count", 0) or 0)
    input_usernames = latest_job_value(job_id, "input_usernames", usernames)
    if not isinstance(input_usernames, list):
        input_usernames = usernames
    data_file_name = display_data_file_name(latest_job_value(job_id, "data_file_name", USERS_PATH.name))

    def progress(
        event: str,
        index: int,
        total: int,
        username: str,
        record: StatusRecord | None,
    ) -> None:
        if event == "before":
            update_job(
                job_id,
                current_index=resume_completed + index,
                total=original_total,
                current_username=username,
                message="正在运行",
            )
        elif event == "api":
            update_job(job_id, current_api=username)
        elif event == "api_cooldown":
            with CHECK_JOBS_LOCK:
                job = CHECK_JOBS[job_id]
                job.update(
                    cooldown_workers=int(job.get("cooldown_workers", 0) or 0) + 1,
                    current_api=username,
                )
                if read_job_stop_requested(job_id):
                    job["stop_requested"] = True
                write_job_state(job)
        elif event == "after" and record:
            with CHECK_JOBS_LOCK:
                job = CHECK_JOBS[job_id]
                done = int(job["done"]) + 1
                failed = int(job["failed"]) + (1 if is_query_failure_record(record) else 0)
                skipped_bots = int(job["skipped_bots"]) + (
                    1 if record.status == "bot_username" else 0
                )
                job.update(
                    done=done,
                    failed=failed,
                    skipped_bots=skipped_bots,
                    current_index=resume_completed + index,
                    total=original_total,
                    current_username=record.username,
                    current_api=record.api_label,
                    records=list(job.get("records", [])) + [record],
                )
                if read_job_stop_requested(job_id):
                    job["stop_requested"] = True
                write_job_state(job)

    try:
        if profiles and is_concurrent_execution_mode(
            latest_job_value(job_id, "execution_mode", SERIAL_EXECUTION_MODE)
        ):
            records = asyncio.run(
                run_concurrent_check(
                    usernames,
                    db,
                    profiles,
                    store,
                    per_api_delay_seconds=concurrent_query_delay_seconds,
                    stop_requested=lambda: stop_event.is_set()
                    or read_job_stop_requested(job_id),
                    progress=lambda event, snapshot: update_concurrent_job(
                        job_id,
                        event,
                        snapshot,
                    ),
                    job_id=job_id,
                    total_count=original_total,
                    completed_count=resume_completed,
                    input_usernames=input_usernames,
                    process_id=os.getpid(),
                    data_file_name=data_file_name,
                )
            )
        else:
            db.create_check_job(
                job_id,
                original_total,
                input_usernames=input_usernames,
                process_id=os.getpid(),
                data_file_name=data_file_name,
            )
            records = asyncio.run(
                check_once(
                    usernames,
                    db,
                    config.session_name if config else "",
                    config.api_id if config else 0,
                    config.api_hash if config else "",
                    config.phone if config else None,
                    progress=progress,
                    api_profiles=profiles or None,
                    profile_store=store,
                    stop_requested=lambda: stop_event.is_set()
                    or read_job_stop_requested(job_id),
                    delay=serial_query_delay_seconds,
                    job_id=job_id,
                )
            )
    except Exception as exc:
        done = int(latest_job_value(job_id, "done", resume_completed) or 0)
        latest_db_job = db.latest_check_job()
        if latest_db_job and latest_db_job.id == job_id and latest_db_job.status == "paused_no_api":
            export_message = try_auto_export_job(db, job_id, "已自动暂停")
            update_job(
                job_id,
                status="paused_no_api",
                message=(
                    stop_message(
                        "当前无可用 API 账号，检查已暂停",
                        latest_db_job.completed_count,
                        latest_db_job.total_count,
                        latest_db_job.last_username,
                    )
                    + (f"\n\n{export_message}" if export_message else "")
                ),
            )
            return
        update_job(
            job_id,
            status="failed",
            message=(
                f"检查失败：{exc}，已完成 {done}/{original_total}，"
                f"剩余 {remaining_count(done, original_total)} 条用户名未完成检查"
            ),
        )
        db.update_check_job(
            job_id,
            status="failed",
            ended_at=datetime_now_utc(),
            completed_count=done,
            total_count=original_total,
            last_username=str(latest_job_value(job_id, "current_username", "") or ""),
            last_api_label=str(latest_job_value(job_id, "current_api", "") or ""),
            stop_reason=f"检查失败：{exc}",
            export_note=f"检查失败：{exc}",
            data_file_name=data_file_name,
        )
        return

    if stop_event.is_set() or read_job_stop_requested(job_id):
        synced_job = sync_db_job_counts(db, job_id)
        last_username = (
            synced_job.last_username if synced_job else latest_job_value(job_id, "current_username", "")
        )
        done = synced_job.completed_count if synced_job else latest_job_value(job_id, "done", resume_completed + len(records))
        logger.info("单次检查已终止")
        update_job(
            job_id,
            status="stopped",
            message=stop_message("单次检查已终止", int(done), original_total, last_username),
            records=records,
        )
        db.update_check_job(
            job_id,
            status="stopped",
            ended_at=datetime_now_utc(),
            completed_count=int(done),
            total_count=original_total,
            last_username=str(last_username or ""),
            stop_requested=True,
            stop_reason="检查已手动终止",
            export_note="检查已手动终止",
            data_file_name=data_file_name,
        )
        export_message = try_auto_export_job(db, job_id)
        if export_message:
            update_job(
                job_id,
                message=(
                    stop_message("单次检查已终止", int(done), original_total, last_username)
                    + f"\n\n{export_message}"
                ),
            )
        return

    latest_db_job = db.latest_check_job()
    if latest_db_job and latest_db_job.id == job_id and latest_db_job.status == "paused_no_api":
        latest_db_job = sync_db_job_counts(db, job_id) or latest_db_job
        export_message = try_auto_export_job(db, job_id, "已自动暂停")
        update_job(
            job_id,
            status="paused_no_api",
            message=(
                stop_message(
                    "当前无可用 API 账号，检查已暂停",
                    latest_db_job.completed_count,
                    latest_db_job.total_count,
                    latest_db_job.last_username,
                )
                + (f"\n\n{export_message}" if export_message else "")
            ),
            records=records,
        )
        return
    if latest_db_job and latest_db_job.id == job_id and latest_db_job.status == "failed":
        update_job(
            job_id,
            status="failed",
            message=latest_db_job.stop_reason or "检查失败",
            records=records,
        )
        return

    done = int(latest_job_value(job_id, "done", resume_completed + len(records)) or 0)
    if done < original_total:
        logger.warning("当前无可用 API 账号，检查已暂停")
        update_job(
            job_id,
            status="paused_no_api",
            message=stop_message(
                "当前无可用 API 账号，检查已暂停",
                done,
                original_total,
                records[-1].username if records else latest_job_value(job_id, "current_username", ""),
            ),
            records=records,
        )
        db.update_check_job(
            job_id,
            status="paused_no_api",
            ended_at=datetime_now_utc(),
            completed_count=done,
            total_count=original_total,
            failed_count=sum(1 for record in records if is_query_failure_record(record)),
            skipped_bot_count=sum(1 for record in records if record.status == "bot_username"),
            skipped_channel_count=sum(
                1 for record in records if record.status == "channel_username"
            ),
            last_username=records[-1].username if records else str(latest_job_value(job_id, "current_username", "") or ""),
            last_api_label=records[-1].api_label if records else str(latest_job_value(job_id, "current_api", "") or ""),
            stop_reason="当前无可用 API 账号，检查已暂停",
            export_note="当前无可用 API 账号，检查已暂停",
            data_file_name=data_file_name,
        )
        export_message = try_auto_export_job(db, job_id, "已自动暂停")
        if export_message:
            update_job(
                job_id,
                message=(
                    stop_message(
                        "当前无可用 API 账号，检查已暂停",
                        done,
                        original_total,
                        records[-1].username if records else latest_job_value(job_id, "current_username", ""),
                    )
                    + f"\n\n{export_message}"
                ),
            )
        return

    logger.info("单次检查正常完成，共保存 %s 条记录", len(records))
    update_job(
        job_id,
        status="completed",
        message=f"检查正常完成，共保存 {len(records)} 条记录",
        records=records,
    )
    db.update_check_job(
        job_id,
        status="completed",
        ended_at=datetime_now_utc(),
        completed_count=done,
        total_count=original_total,
        failed_count=sum(1 for record in records if is_query_failure_record(record)),
        skipped_bot_count=sum(1 for record in records if record.status == "bot_username"),
        skipped_channel_count=sum(
            1 for record in records if record.status == "channel_username"
        ),
        last_username=records[-1].username if records else str(latest_job_value(job_id, "current_username", "") or ""),
        last_api_label=records[-1].api_label if records else str(latest_job_value(job_id, "current_api", "") or ""),
        export_note="正常完成",
        data_file_name=data_file_name,
    )
    export_message = try_auto_export_job(db, job_id, "检查正常完成")
    if export_message:
        update_job(
            job_id,
            message=f"检查正常完成，共保存 {done} 条记录\n\n{export_message}",
        )


def update_concurrent_job(
    job_id: str,
    event: str,
    snapshot: dict[str, object],
) -> None:
    with CHECK_JOBS_LOCK:
        job = CHECK_JOBS.get(job_id)
        if job is None:
            return
        job.update(
            total=snapshot.get("total", job.get("total", 0)),
            done=snapshot.get("done", job.get("done", 0)),
            current_index=snapshot.get("done", job.get("current_index", 0)),
            failed=snapshot.get("failed", job.get("failed", 0)),
            skipped_bots=snapshot.get("skipped_bots", job.get("skipped_bots", 0)),
            skipped_channels=snapshot.get(
                "skipped_channels",
                job.get("skipped_channels", 0),
            ),
            active_workers=snapshot.get("active_workers", 0),
            cooldown_workers=snapshot.get("cooldown_workers", 0),
            paused_workers=snapshot.get("paused_workers", 0),
            current_username=snapshot.get("last_username", ""),
            current_api=snapshot.get("last_api_label", ""),
            worker_states=snapshot.get("worker_states", []),
            message="正在运行",
        )
        if read_job_stop_requested(job_id):
            job["stop_requested"] = True
        write_job_state(job)
        touch_job_heartbeat(job_id)


def render_check_status(job: dict[str, object] | None) -> None:
    if not job:
        return
    status = str(job.get("status", ""))
    total = int(job.get("total", 0) or 0)
    done = int(job.get("done", 0) or 0)
    current_index = int(job.get("current_index", 0) or 0)
    progress_value = done / max(total, 1)
    render_task_banner(
        "运行状态",
        check_status_banner_detail(job),
        check_status_badge_label("stopping" if job_stop_requested(job) else status),
    )
    st.caption("下方 API 指标仅代表本次检查任务状态，上方 API 账号库代表全局账号状态。")
    st.info(query_wait_description_for_job(job))
    st.info(f"当前数据文件：{current_data_file_name(job)}")
    if job.get("using_stable_progress_snapshot"):
        st.info("正在启动任务，沿用上次稳定进度快照；写入新的有效进度后会自动切换为实时数据。")
    if status == "running":
        st.progress(progress_value, text=f"当前进度：{current_index}/{total}")
        st.caption(str(job.get("message") or "正在运行"))
        elapsed_seconds = max(1.0, time() - float(job.get("started_at", time()) or time()))
        per_minute = done / elapsed_seconds * 60
        remaining = max(total - done, 0)
        eta_minutes = remaining / per_minute if per_minute > 0 else 0
        execution_mode = display_execution_mode(job.get("execution_mode", SERIAL_EXECUTION_MODE))
        selected_profile_ids = job.get("selected_profile_ids")
        if not isinstance(selected_profile_ids, list):
            selected_profile_ids = None
        available_api_count = count_available_api_profiles(selected_profile_ids)

        render_subsection_header("任务核心", "当前执行对象与终止状态")
        render_metric_grid(
            [
                (
                    "检查模式",
                    display_execution_mode(job.get("execution_mode", SERIAL_EXECUTION_MODE)),
                    f"{current_index}/{total}",
                    "blue",
                ),
                ("当前用户名", job.get("current_username", "") or "-", "检查对象", "blue"),
                ("当前使用账号", job.get("current_api", "") or "-", "轮询账号", "blue"),
                (
                    "终止请求",
                    "是" if job.get("stop_requested") else "否",
                    "当前 username 完成后生效",
                    "orange" if job.get("stop_requested") else "green",
                ),
            ],
            columns=4,
        )

        render_subsection_header("结果进度", "查询失败数量表示：查询过程中出错，未能获得结果的用户名数量。")
        render_metric_grid(
            [
                ("完成数量", done, "", "green", True),
                (
                    "查询失败数量",
                    job.get("failed", 0),
                    "查询过程中出错，未能获得结果的用户名数量。",
                    "red",
                ),
                ("已跳过机器人数量", job.get("skipped_bots", 0), "", "orange"),
                ("频道用户名数量", job.get("skipped_channels", 0), "", "yellow"),
            ],
            columns=4,
        )

        render_subsection_header("账号状态", "下方指标仅代表本次检查任务，不代表全局账号库")
        account_cards = [
            ("本次任务可用账号", available_api_count, "", "green", True),
            ("本次任务活跃 worker", job.get("active_workers", 0), "", "blue"),
            ("本次任务冷却 API", job.get("cooldown_workers", 0), "", "orange"),
            ("本次任务异常 API", job.get("paused_workers", 0), "", "red"),
            ("当前速度", f"{per_minute:.1f}/分钟", f"预计 {eta_minutes:.1f} 分钟", "blue"),
        ]
        if not is_concurrent_execution_mode(execution_mode):
            account_cards[1] = ("本次任务活跃 worker", "串行轮询", str(job.get("current_api", "") or "等待 API"), "blue")
        render_metric_grid(account_cards, columns=5)
        worker_states = job.get("worker_states", [])
        if is_concurrent_execution_mode(execution_mode) and worker_states:
            if remembered_foldout(
                "查看本次任务 API 明细",
                "task_api_details",
                page=PAGE_ACTIONS,
                anchor="actions-status",
            ):
                st.dataframe(pd.DataFrame(worker_states), width="stretch", height=320, hide_index=True)
    elif status == "stopped":
        st.progress(progress_value, text=f"当前进度：{done}/{total}")
        st.warning(rendered_status_message(job, "单次检查已终止"))
        records = list(job.get("records", []))
        if records:
            render_summary(records)
    elif status == "paused_no_api":
        st.progress(progress_value, text=f"当前进度：{done}/{total}")
        st.warning(rendered_status_message(job, "当前无可用 API 账号，检查已暂停"))
        records = list(job.get("records", []))
        if records:
            render_summary(records)
    elif status == "exception_paused":
        st.progress(progress_value, text=f"当前进度：{done}/{total}")
        st.warning(rendered_status_message(job, "上次任务异常中断，可继续检查或导出未完成用户名"))
        records = list(job.get("records", []))
        if records:
            render_summary(records)
    elif status == "completed":
        st.progress(1.0, text=f"当前进度：{done}/{total}")
        st.success(str(job.get("message", "")))
        records = list(job.get("records", []))
        if records:
            render_summary(records)
    elif status == "failed":
        st.error(rendered_status_message(job, "检查失败"))


def check_status_badge_label(status: str) -> str:
    return {
        "stopping": "正在终止",
        "running": "运行中",
        "completed": "已完成",
        "stopped": "已终止",
        "paused_no_api": "已暂停",
        "exception_paused": "异常中断",
        "failed": "失败",
    }.get(status, "未知")


def check_status_banner_detail(job: dict[str, object]) -> str:
    total = int(job.get("total", 0) or 0)
    done = int(job.get("done", job.get("current_index", 0)) or 0)
    current_username = str(job.get("current_username") or job.get("last_username") or "-")
    current_api = str(job.get("current_api") or job.get("last_api_label") or "-")
    mode = display_execution_mode(job.get("execution_mode", SERIAL_EXECUTION_MODE))
    prefix = "终止请求已收到 · " if job_stop_requested(job) else ""
    if total > 0:
        return f"{prefix}{mode} · 已完成 {done}/{total} · 当前用户名 {current_username} · 当前 API {current_api}"
    return prefix + str(job.get("message", "") or mode)


def rendered_status_message(job: dict[str, object], prefix: str) -> str:
    message = str(job.get("message", "") or "")
    if "剩余" in message:
        return message
    total = int(job.get("total", 0) or 0)
    done = int(job.get("done", job.get("completed_count", 0)) or 0)
    last_username = job.get("current_username") or job.get("last_username") or "-"
    if total <= 0:
        return message or prefix
    return stop_message(prefix, done, total, last_username)


@st.fragment(run_every="3s")
def render_check_status_fragment() -> None:
    render_check_status_panel()


def render_check_status_panel(raw_job: dict[str, object] | None = None) -> None:
    raw_job = current_check_job() if raw_job is None else raw_job
    job = display_check_job(raw_job)
    status = str(job.get("status", "")) if job else ""
    current_display_status = overview_job_status(job) if job else "未运行"
    st.session_state["last_check_job_status"] = status
    st.session_state["last_check_job_display_status"] = current_display_status
    if not job:
        render_task_banner("运行状态", "当前没有运行中的检查任务，等待开始单次检查。", "停用")
        st.info("暂无任务状态。启动检查后，这里会显示进度、当前用户名、账号状态和 worker 明细。")
        serial_delay, concurrent_delay = current_query_wait_settings()
        st.caption(
            query_wait_description(
                st.session_state.get("execution_mode", SERIAL_EXECUTION_MODE),
                serial_delay,
                concurrent_delay,
            )
        )
        return
    render_check_status(job)


def latest_job_value(job_id: str, key: str, default: object = None) -> object:
    with CHECK_JOBS_LOCK:
        job = CHECK_JOBS.get(job_id)
        if job is None:
            state = read_job_state()
            if state and state.get("id") == job_id:
                return state.get(key, default)
            return default
        return job.get(key, default)


def write_job_state(job: dict[str, object]) -> None:
    JOB_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    safe_state = {
        key: value
        for key, value in job.items()
        if key not in {"stop_event", "records"}
    }
    JOB_STATE_PATH.write_text(
        json.dumps(safe_state, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def read_job_state() -> dict[str, object] | None:
    if not JOB_STATE_PATH.exists():
        return None
    try:
        return json.loads(JOB_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def read_job_stop_requested(job_id: str) -> bool:
    state = read_job_state()
    return bool(state and state.get("id") == job_id and state.get("stop_requested")) or is_stop_requested(DB_PATH, job_id)


def render_results() -> None:
    render_section_title("最新结果")
    db = StatusDatabase(DB_PATH)
    records = db.latest_current_batch()
    if not records:
        cached_summary = st.session_state.get(STABLE_RESULTS_SUMMARY_KEY)
        if isinstance(cached_summary, dict) and int(cached_summary.get("total", 0) or 0) > 0:
            st.info("正在启动任务，沿用上次稳定结果统计快照；完整数据请使用 CSV 导出。")
            render_summary_cards(cached_summary)
            return
        st.info("暂无检查结果")
        return

    remember_stable_results_summary(summarize_records(records))

    categories = ["全部"] + sorted({display_final_status(record) for record in records})
    if st.session_state.get("latest_results_status_filter") not in categories:
        st.session_state["latest_results_status_filter"] = "全部"
    selected = st.selectbox(
        "按状态分类筛选",
        categories,
        key="latest_results_status_filter",
    )
    st.caption("状态筛选只影响当前页面显示，不修改原始检查数据或导出字段。")
    filtered = [
        record
        for record in records
        if selected == "全部" or display_final_status(record) == selected
    ]

    render_summary(filtered)
    if remembered_foldout(
        "查看最新结果明细",
        "latest_result_details",
        page=PAGE_ACTIONS,
        anchor="actions-results",
    ):
        render_result_table(filtered)


def result_rows(
    records: list[StatusRecord],
    account_display: dict[int, str] | None = None,
) -> list[dict[str, str]]:
    rows = []
    for record in records:
        rows.append(
            {
                "用户名": record.username,
                "昵称": record.display_name,
                "状态分类": display_final_status(record),
                "最后在线时间": format_thai_time(record.last_seen_at),
                "检查时间": format_thai_time(record.checked_at),
                "使用账号": display_account_for_record(record, account_display),
                "说明": display_description(record),
                "错误信息": truncate(display_error(record), 80),
            }
        )
    return rows


def preview_result_records(
    records: list[StatusRecord],
    limit: int = RESULT_TABLE_PREVIEW_LIMIT,
) -> list[StatusRecord]:
    return records[: max(0, limit)]


def render_result_table(records: list[StatusRecord]) -> None:
    total_count = len(records)
    preview_records = preview_result_records(records)
    rows = result_rows(preview_records, account_display_map())
    if not rows:
        st.info("当前筛选条件下暂无结果")
        return
    if total_count > len(preview_records):
        st.info(
            f"当前仅预览前 {len(preview_records)} 条，完整数据请使用 CSV 导出。"
            f"当前筛选结果共 {total_count} 条。"
        )
    df = pd.DataFrame(rows)
    st.dataframe(df, width="stretch", height=420, hide_index=True)


def render_summary(records: list[StatusRecord]) -> None:
    summary = summarize_records(records)
    render_summary_cards(summary)


def remember_stable_results_summary(summary: object) -> None:
    if int(summary_value(summary, "total") or 0) <= 0:
        return
    st.session_state[STABLE_RESULTS_SUMMARY_KEY] = {
        field: int(summary_value(summary, field) or 0)
        for field in SUMMARY_FIELD_NAMES
    }


def summary_value(summary: object, field: str) -> int:
    if isinstance(summary, dict):
        return int(summary.get(field, 0) or 0)
    return int(getattr(summary, field, 0) or 0)


def render_summary_cards(summary: object) -> None:
    render_subsection_header("基础统计", "关键可用性指标")
    render_metric_grid(
        [
            ("总数", summary_value(summary, "total"), "", "blue"),
            ("有效用户名", summary_value(summary, "valid_username"), "", "green", True),
            ("最近7天在线", summary_value(summary, "recent_7_days"), "", "green", True),
        ],
        columns=3,
    )
    render_subsection_header("在线状态", "按 Telegram 最终显示状态归类")
    render_metric_grid(
        [
            ("当前在线用户", summary_value(summary, "online"), "", "green"),
            ("最近在线", summary_value(summary, "recently"), "", "blue"),
            ("今天", summary_value(summary, "today"), "", "blue"),
            ("昨天", summary_value(summary, "yesterday"), "", "blue"),
            ("最近具体时间在线", summary_value(summary, "recent_exact"), "", "blue"),
            ("历史具体时间在线", summary_value(summary, "history_exact"), "", "blue"),
        ],
        columns=3,
    )
    render_subsection_header("异常 / 无效", "无法直接作为近期有效用户的状态")
    render_metric_grid(
        [
            ("很久没上线", summary_value(summary, "long_ago"), "", "orange"),
            ("离线", summary_value(summary, "offline"), "", "yellow"),
            ("隐私隐藏", summary_value(summary, "hidden"), "", "blue"),
            ("无效用户名", summary_value(summary, "invalid_username"), "", "red"),
            ("机器人账号", summary_value(summary, "bot_username"), "", "orange"),
            ("频道用户名", summary_value(summary, "channel_username"), "", "yellow"),
            ("未知", summary_value(summary, "unknown"), "", "blue"),
        ],
        columns=4,
    )


def render_logs() -> None:
    render_section_title("日志")
    if remembered_foldout(
        "查看 logs/app.log 最近 200 行",
        "recent_logs",
        page=PAGE_OVERVIEW,
        anchor="overview-logs",
    ):
        col1, col2 = st.columns(2)
        with col1:
            st.button("刷新日志", width="stretch")
        with col2:
            if st.button("清空日志", width="stretch"):
                DEFAULT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
                DEFAULT_LOG_FILE.write_text("", encoding="utf-8")
                st.success("日志已清空")

        render_log_block(read_recent_logs(DEFAULT_LOG_FILE))


def read_recent_logs(path: Path) -> str:
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return localize_log_text("\n".join(lines[-200:]))


def latest_log_summary() -> str:
    if not DEFAULT_LOG_FILE.exists():
        return "暂无日志"
    lines = [
        line.strip()
        for line in DEFAULT_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        if line.strip()
    ]
    if not lines:
        return "暂无日志"
    return truncate(localize_log_text(lines[-1]), 72)


def render_log_block(text: str) -> None:
    if not text.strip():
        st.info("暂无日志")
        return
    lines = text.splitlines()
    rendered = "\n".join(
        f'<div class="{log_line_class(line)}">{html.escape(line)}</div>' for line in lines
    )
    st.markdown(f'<div class="log-scroll">{rendered}</div>', unsafe_allow_html=True)


def log_line_class(line: str) -> str:
    lower = line.lower()
    if (
        "error" in lower
        or "exception" in lower
        or "traceback" in lower
        or "失败" in line
        or "异常" in line
    ):
        return "log-line--error"
    if "warning" in lower or "warn" in lower or "警告" in line or "冷却" in line:
        return "log-line--warning"
    return "log-line--info"


def localize_log_text(text: str) -> str:
    replacements = {
        "username": "用户名",
        "category": "状态分类",
        "display_name": "昵称",
        "last_seen_at": "最后在线时间",
        "checked_at": "检查时间",
        "error": "错误信息",
        "原始状态": "状态详情",
        "invalid_username": "无效用户名",
        "bot_username": "机器人账号",
        "recently": "最近在线",
        "offline": "离线",
        "online": "在线",
        "hidden": "隐私隐藏",
        "unknown": "未知",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text


def open_export_location() -> None:
    DEFAULT_EXPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "posix":
            subprocess.run(["open", str(DEFAULT_EXPORT_PATH.parent)], check=False)
        else:
            st.info(f"导出目录：{DEFAULT_EXPORT_PATH.parent.resolve()}")
    except Exception as exc:
        st.warning(f"无法自动打开目录：{exc}")
        st.write(DEFAULT_EXPORT_PATH.parent.resolve())


def safe_text(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def status_icon(status: str) -> str:
    if status == "ok":
        return "✅"
    if status == "warning":
        return "⚠️"
    return "❌"


def hide_streamlit_chrome() -> None:
    st.markdown(
        """
        <style>
        #MainMenu {visibility: hidden;}
        header {visibility: hidden; height: 0;}
        footer {visibility: hidden;}
        [data-testid="stToolbar"] {display: none !important;}
        [data-testid="stDecoration"] {display: none !important;}
        [data-testid="stStatusWidget"] {display: none !important;}
        [data-testid="stHeader"] {display: none !important;}
        .stDeployButton {display: none !important;}
        </style>
        """,
        unsafe_allow_html=True,
    )


def truncate(text: str, max_length: int) -> str:
    if len(text) <= max_length:
        return text
    return text[: max_length - 3] + "..."


def datetime_now_utc() -> datetime:
    return datetime.now(timezone.utc)


if __name__ == "__main__":
    main()
