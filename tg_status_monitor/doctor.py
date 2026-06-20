from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import DEFAULT_SESSION, load_dotenv


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    message: str
    suggestion: str


def run_self_check(db_path: str | Path = "telegram_status.sqlite3") -> list[CheckResult]:
    load_dotenv()
    session_name = os.getenv("TG_SESSION_NAME") or DEFAULT_SESSION
    session_path = Path(session_name)
    if session_path.suffix != ".session":
        session_path = session_path.with_suffix(".session")

    return [
        check_exists(".env", ".env 是否存在", "复制 .env.example 为 .env 并填写配置"),
        check_env("TG_API_ID", "TG_API_ID 是否存在", "在 .env 中填写 TG_API_ID"),
        check_env("TG_API_HASH", "TG_API_HASH 是否存在", "在 .env 中填写 TG_API_HASH"),
        check_env("TG_PHONE", "TG_PHONE 是否存在", "在 .env 中填写 Telegram 手机号"),
        check_exists(
            session_path,
            "Telegram session 是否存在",
            "首次运行 check 或在控制面板执行检查完成登录",
            missing_status="warning",
        ),
        check_exists("users.csv", "users.csv 是否存在", "导入用户名并保存为当前用户名列表"),
        check_database(db_path),
        check_directory_writable("logs", "logs 目录是否可写"),
        check_directory_writable("exports", "exports 目录是否可写"),
    ]


def check_exists(
    path: str | Path,
    name: str,
    suggestion: str,
    missing_status: str = "error",
) -> CheckResult:
    target = Path(path)
    if target.exists():
        return CheckResult(name, "ok", f"{target} 存在", "")
    return CheckResult(name, missing_status, f"{target} 不存在", suggestion)


def check_env(key: str, name: str, suggestion: str) -> CheckResult:
    if os.getenv(key):
        return CheckResult(name, "ok", "已配置", "")
    return CheckResult(name, "error", "未配置", suggestion)


def check_database(db_path: str | Path) -> CheckResult:
    path = Path(db_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS health_check (id INTEGER)")
            conn.execute("INSERT INTO health_check (id) VALUES (1)")
            conn.execute("DELETE FROM health_check")
        return CheckResult("数据库是否可读写", "ok", f"{path} 可读写", "")
    except Exception as exc:
        return CheckResult(
            "数据库是否可读写",
            "error",
            str(exc),
            "检查数据库路径权限，或删除损坏的 sqlite3 文件后重新 init",
        )


def check_directory_writable(path: str | Path, name: str) -> CheckResult:
    target = Path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target, delete=True):
            pass
        return CheckResult(name, "ok", f"{target} 可写", "")
    except Exception as exc:
        return CheckResult(name, "error", str(exc), f"检查 {target} 目录权限")
