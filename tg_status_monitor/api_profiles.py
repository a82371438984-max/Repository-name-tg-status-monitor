from __future__ import annotations

import asyncio
import sqlite3
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from telethon import TelegramClient
from telethon.errors import (
    FloodWaitError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from .config import DEFAULT_SESSION, load_dotenv

logger = logging.getLogger(__name__)

LOGIN_OK = "已登录"
LOGIN_FAILED = "登录失败"
LOGIN_UNKNOWN = "未登录"
LOGIN_COOLDOWN = "冷却中"
LOGIN_EXCEPTION_PAUSED = "异常暂停"
ACCOUNT_TYPE_PHONE_LOGIN = "phone_login"
ACCOUNT_TYPE_STRING_SESSION = "string_session"
ACCOUNT_TYPE_SESSION_FILE = "session_file"
STRING_SESSION_DISPLAY_NAME = "StringSession"
SQLITE_BUSY_TIMEOUT_MS = 30000
SQLITE_LOCK_RETRIES = 5
SQLITE_LOCK_RETRY_DELAY = 0.5
DEFAULT_API_REFRESH_CONCURRENCY = 5
INVALID_LABEL_CHARS = re.compile(r'[\\/:\*\?"<>\|]')


@dataclass(frozen=True)
class ApiProfile:
    id: int
    label: str
    api_id: int
    api_hash: str
    phone: str
    session_name: str
    enabled: bool
    login_status: str
    last_used_at: Optional[datetime]
    cooldown_until: Optional[datetime]
    note: str
    created_at: datetime
    updated_at: datetime
    account_type: str = ACCOUNT_TYPE_PHONE_LOGIN
    string_session: str = ""


def init_api_profiles(conn: sqlite3.Connection) -> None:
    conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            api_id INTEGER NOT NULL,
            api_hash TEXT NOT NULL,
            phone TEXT NOT NULL,
            session_name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            login_status TEXT NOT NULL DEFAULT '未登录',
            last_used_at TEXT,
            cooldown_until TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(api_profiles)").fetchall()}
    if "account_type" not in columns:
        conn.execute(
            "ALTER TABLE api_profiles "
            "ADD COLUMN account_type TEXT NOT NULL DEFAULT 'phone_login'"
        )
    if "string_session" not in columns:
        conn.execute(
            "ALTER TABLE api_profiles "
            "ADD COLUMN string_session TEXT NOT NULL DEFAULT ''"
        )


class ApiProfileStore:
    def __init__(self, db_path: str | Path = "telegram_status.sqlite3") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            init_api_profiles(conn)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def list_profiles(self) -> list[ApiProfile]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM api_profiles ORDER BY enabled DESC, label"
            ).fetchall()
        return [_row_to_profile(row) for row in rows]

    def get(self, profile_id: int) -> ApiProfile | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM api_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
        return _row_to_profile(row) if row else None

    def add_profile(
        self,
        label: str,
        api_id: int,
        api_hash: str,
        phone: str,
        session_name: str,
        note: str = "",
        account_type: str = ACCOUNT_TYPE_PHONE_LOGIN,
        string_session: str = "",
    ) -> int:
        now = _to_iso(now_utc())
        def write() -> int:
            with self.connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO api_profiles
                        (label, api_id, api_hash, phone, session_name, enabled,
                         login_status, note, created_at, updated_at, account_type,
                         string_session)
                    VALUES (?, ?, ?, ?, ?, 1, '未登录', ?, ?, ?, ?, ?)
                    """,
                    (
                        label,
                        api_id,
                        api_hash,
                        phone,
                        session_name,
                        note,
                        now,
                        now,
                        account_type,
                        string_session,
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)

        return int(retry_sqlite_locked(write))

    def add_string_session_profile(
        self,
        label: str,
        api_id: int,
        api_hash: str,
        string_session: str,
        note: str = "",
    ) -> int:
        label = validate_profile_label(label)
        string_session = string_session.strip()
        if not string_session:
            raise ValueError("StringSession 不能为空")
        for existing in self.list_profiles():
            if existing.label == label:
                raise ValueError("账号名称已存在，请换一个账号名称")
        return self.add_profile(
            label,
            api_id,
            api_hash,
            "",
            STRING_SESSION_DISPLAY_NAME,
            note,
            account_type=ACCOUNT_TYPE_STRING_SESSION,
            string_session=string_session,
        )

    def add_session_file_profile(
        self,
        label: str,
        api_id: int,
        api_hash: str,
        phone: str,
        session_name: str,
        note: str = "",
    ) -> int:
        label = validate_profile_label(label)
        if not session_name.strip():
            raise ValueError("session_name 不能为空")
        for existing in self.list_profiles():
            if existing.label == label:
                raise ValueError("账号名称已存在，请换一个账号名称")
            if existing.session_name == session_name:
                raise ValueError("session_name 已存在，请换一个文件名")
        return self.add_profile(
            label,
            api_id,
            api_hash,
            phone,
            session_name,
            note,
            account_type=ACCOUNT_TYPE_SESSION_FILE,
        )

    def update_enabled(self, profile_id: int, enabled: bool) -> None:
        self._update(profile_id, enabled=1 if enabled else 0)

    def delete(self, profile_id: int) -> None:
        def write() -> None:
            with self.connect() as conn:
                conn.execute("DELETE FROM api_profiles WHERE id = ?", (profile_id,))
                conn.commit()

        retry_sqlite_locked(write)

    def rename_profile(self, profile_id: int, new_label: str) -> tuple[ApiProfile, str]:
        profile = self.get(profile_id)
        if not profile:
            raise ValueError("API 账号不存在")
        new_label = validate_profile_label(new_label)
        old_label = profile.label
        if new_label == old_label:
            raise ValueError("新账号名称不能和当前账号名称相同")
        for existing in self.list_profiles():
            if existing.id != profile_id and existing.label == new_label:
                raise ValueError("账号名称已存在，请换一个账号名称")

        if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
            new_note = f"账号名称由 {old_label} 修改为 {new_label}"
            self._update(profile_id, label=new_label, note=new_note)
            logger.info("账号名称修改：旧名称=%s 新名称=%s", old_label, new_label)
            updated = self.get(profile_id)
            if not updated:
                raise ValueError("API 账号不存在")
            return updated, "账号名称已更新，StringSession 不涉及会话文件重命名。"

        old_session_name = profile.session_name
        new_session_name = f"telegram_status_{new_label}"
        old_session_file = session_file_path(old_session_name)
        new_session_file = session_file_path(new_session_name)
        if old_session_file.exists() and new_session_file.exists():
            raise FileExistsError("新会话文件名已存在，请换一个账号名称。")

        new_note = f"账号名称由 {old_label} 修改为 {new_label}"
        file_renamed = False
        db_updated = False
        try:
            if old_session_file.exists():
                old_session_file.rename(new_session_file)
                file_renamed = True
                logger.info(
                    "session 文件重命名：旧文件=%s 新文件=%s",
                    old_session_file,
                    new_session_file,
                )
            self._update(
                profile_id,
                label=new_label,
                session_name=new_session_name,
                note=new_note,
            )
            db_updated = True
        except Exception:
            if db_updated:
                self._update(
                    profile_id,
                    label=old_label,
                    session_name=old_session_name,
                    note=profile.note,
                )
            if file_renamed and new_session_file.exists() and not old_session_file.exists():
                try:
                    new_session_file.rename(old_session_file)
                except Exception:
                    logger.exception("回滚 session 文件重命名失败：%s", new_session_file)
            raise

        logger.info("账号名称修改：旧名称=%s 新名称=%s", old_label, new_label)
        updated = self.get(profile_id)
        if not updated:
            raise ValueError("API 账号不存在")
        if file_renamed:
            message = "账号名称和会话文件名已更新，session 文件已同步重命名。"
        else:
            message = "原 session 文件不存在，仅更新账号名称和会话文件名。"
        return updated, message

    def update_login_status(self, profile_id: int, status: str, note: str = "") -> None:
        self._update(profile_id, login_status=status, note=note)

    def update_phone(self, profile_id: int, phone: str) -> None:
        self._update(profile_id, phone=phone)

    def mark_used(self, profile_id: int) -> None:
        self._update(profile_id, last_used_at=_to_iso(now_utc()))

    def mark_flood_wait(self, profile_id: int, seconds: int) -> datetime:
        cooldown_until = now_utc() + timedelta(seconds=seconds)
        self._update(
            profile_id,
            cooldown_until=_to_iso(cooldown_until),
            login_status=LOGIN_COOLDOWN,
            note=f"FloodWait 冷却 {seconds} 秒",
        )
        return cooldown_until

    def mark_exception_paused(self, profile_id: int, reason: str) -> None:
        self._update(profile_id, login_status=LOGIN_EXCEPTION_PAUSED, note=reason)

    def available_profiles(self, profile_ids: list[int] | None = None) -> list[ApiProfile]:
        now = now_utc()
        profiles = self.list_profiles()
        if profile_ids is not None:
            by_id = {profile.id: profile for profile in profiles}
            profiles = [by_id[profile_id] for profile_id in profile_ids if profile_id in by_id]
        profiles = [
            profile
            for profile in profiles
            if profile.enabled
            and profile.login_status == LOGIN_OK
            and (profile.cooldown_until is None or profile.cooldown_until <= now)
        ]
        return profiles

    def import_env_profile_if_missing(self) -> None:
        load_dotenv()
        import os

        api_id = os.getenv("TG_API_ID")
        api_hash = os.getenv("TG_API_HASH")
        phone = os.getenv("TG_PHONE")
        session_name = os.getenv("TG_SESSION_NAME") or DEFAULT_SESSION
        profiles = self.list_profiles()
        if not api_id or not api_hash or not phone:
            return
        try:
            parsed_api_id = int(api_id)
        except ValueError:
            return
        default_profile = next(
            (profile for profile in profiles if profile.label == "默认账号"),
            None,
        )
        if default_profile:
            self._update(
                default_profile.id,
                api_id=parsed_api_id,
                api_hash=api_hash,
                phone=phone,
                session_name=session_name,
            )
            return
        if profiles:
            return
        self.add_profile(
            "默认账号",
            parsed_api_id,
            api_hash,
            phone,
            session_name,
            ".env 自动导入",
        )

    def _update(self, profile_id: int, **fields) -> None:
        if not fields:
            return
        fields["updated_at"] = _to_iso(now_utc())
        assignments = ", ".join(f"{key} = ?" for key in fields)
        values = list(fields.values()) + [profile_id]
        def write() -> None:
            with self.connect() as conn:
                conn.execute(f"UPDATE api_profiles SET {assignments} WHERE id = ?", values)
                conn.commit()

        retry_sqlite_locked(write)


async def check_api_profile_authorized(profile: ApiProfile) -> tuple[str, str]:
    client: TelegramClient | None = None
    session_base = session_base_path(profile.session_name)
    session_path = session_file_path(profile.session_name)
    logger.info(
        "正在检查 API账号=%s 授权状态 account_type=%s session_name=%s session_path=%s",
        profile.label,
        profile.account_type,
        profile.session_name,
        session_path,
    )
    try:
        if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
            if not profile.string_session.strip():
                return LOGIN_UNKNOWN, "StringSession 为空，请重新导入"
            if not profile.api_id or not profile.api_hash:
                return LOGIN_FAILED, "api_id/api_hash 缺失，请重新导入"
            client = TelegramClient(
                StringSession(profile.string_session.strip()),
                profile.api_id,
                profile.api_hash,
            )
            await client.connect()
            authorized = await client.is_user_authorized()
            if authorized:
                logger.info("API账号=%s StringSession 授权检测结果=已登录", profile.label)
                return LOGIN_OK, "登录成功"
            logger.info("API账号=%s StringSession 授权检测结果=未登录", profile.label)
            return LOGIN_UNKNOWN, "StringSession 未授权或已失效，请重新导入"

        if not profile.api_id or not profile.api_hash:
            return LOGIN_FAILED, "api_id/api_hash 缺失，请重新导入"
        if not session_file_exists(profile.session_name):
            checked_paths = ", ".join(str(path) for path in session_file_candidates(profile.session_name))
            note = missing_session_note(profile.session_name)
            logger.info(
                "API账号=%s 未登录，session 文件不存在，session_name=%s，session_path=%s",
                profile.label,
                profile.session_name,
                session_path,
            )
            logger.info(
                "API账号=%s 未授权，状态=未登录；session 文件路径不存在：%s",
                profile.label,
                checked_paths,
            )
            return LOGIN_UNKNOWN, note
        if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
            file_note = validate_session_file_for_auth(session_path)
            if file_note:
                logger.info(
                    "API账号=%s session 文件本地校验失败：%s session_path=%s",
                    profile.label,
                    file_note,
                    session_path,
                )
                return LOGIN_FAILED, file_note
        client = TelegramClient(str(session_base), profile.api_id, profile.api_hash)
        await client.connect()
        authorized = await client.is_user_authorized()
        if authorized:
            if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
                me = await client.get_me()
                actual_phone = str(getattr(me, "phone", "") or "").strip()
                logger.info(
                    "API账号=%s session_file is_user_authorized=True json_phone=%s get_me_phone=%s session_path=%s",
                    profile.label,
                    profile.phone or "-",
                    actual_phone or "-",
                    session_path,
                )
                if profile.phone and actual_phone and normalize_phone_digits(profile.phone) != normalize_phone_digits(actual_phone):
                    return (
                        LOGIN_FAILED,
                        f"json phone 与 get_me().phone 不一致：json={profile.phone}，get_me={actual_phone}",
                    )
            logger.info("API账号=%s 授权成功，session_path=%s", profile.label, session_path)
            logger.info("API账号=%s 授权检测结果=已登录", profile.label)
            return LOGIN_OK, "登录成功"
        logger.info("API账号=%s 授权检测结果=未登录", profile.label)
        if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
            logger.info(
                "API账号=%s session_file is_user_authorized=False session_path=%s",
                profile.label,
                session_path,
            )
            return (
                LOGIN_UNKNOWN,
                "is_user_authorized=False；session 未授权，请重新登录；可能原因：json 与 session 不匹配或 session 已失效",
            )
        return LOGIN_UNKNOWN, "session 未授权，请重新登录"
    except FloodWaitError as exc:
        logger.warning("API账号=%s 触发 FloodWait，请等待 %s 秒", profile.label, exc.seconds)
        return LOGIN_COOLDOWN, f"触发 FloodWait，请等待 {exc.seconds} 秒后再试"
    except Exception as exc:
        logger.warning("API账号=%s 授权检测结果=失败，原因=%s", profile.label, exc)
        if profile.account_type == ACCOUNT_TYPE_SESSION_FILE:
            return LOGIN_FAILED, f"Telethon 连接失败或 session 文件损坏：{exc}"
        return LOGIN_FAILED, str(exc)
    finally:
        if client is not None:
            await client.disconnect()


async def test_profile_login(profile: ApiProfile) -> tuple[str, str]:
    return await check_api_profile_authorized(profile)


async def refresh_profile_login_status(
    store: ApiProfileStore,
    profile: ApiProfile,
) -> tuple[str, str]:
    status, note = await check_api_profile_authorized(profile)
    if status == LOGIN_OK and profile.account_type == ACCOUNT_TYPE_STRING_SESSION and not profile.phone:
        phone = await get_string_session_phone(profile)
        if phone:
            store.update_phone(profile.id, phone)
    store.update_login_status(profile.id, status, note)
    return status, note


async def get_string_session_phone(profile: ApiProfile) -> str:
    client: TelegramClient | None = None
    try:
        if not profile.string_session.strip():
            return ""
        client = TelegramClient(
            StringSession(profile.string_session.strip()),
            profile.api_id,
            profile.api_hash,
        )
        await client.connect()
        if not await client.is_user_authorized():
            return ""
        me = await client.get_me()
        return str(getattr(me, "phone", "") or "").strip()
    except Exception as exc:
        logger.info("API账号=%s 获取 StringSession 手机号失败：%s", profile.label, exc)
        return ""
    finally:
        if client is not None:
            await client.disconnect()


async def refresh_all_login_status(store: ApiProfileStore) -> dict[str, int]:
    counts = {
        LOGIN_OK: 0,
        LOGIN_UNKNOWN: 0,
        LOGIN_FAILED: 0,
        LOGIN_COOLDOWN: 0,
    }
    for profile in store.list_profiles():
        status, _note = await refresh_profile_login_status(store, profile)
        counts[status] = counts.get(status, 0) + 1
    return counts


async def refresh_all_login_status_with_progress(
    store: ApiProfileStore,
    progress: Callable[[int, int, ApiProfile, str], None] | None = None,
    concurrency: int = DEFAULT_API_REFRESH_CONCURRENCY,
) -> dict[str, int]:
    counts = {
        LOGIN_OK: 0,
        LOGIN_UNKNOWN: 0,
        LOGIN_FAILED: 0,
        LOGIN_COOLDOWN: 0,
    }
    profiles = store.list_profiles()
    total = len(profiles)
    concurrency = max(1, int(concurrency or DEFAULT_API_REFRESH_CONCURRENCY))
    semaphore = asyncio.Semaphore(concurrency)
    logger.info("开始刷新 API 账号状态，共 %s 个账号，并发数=%s", total, concurrency)

    async def refresh_one(profile: ApiProfile) -> tuple[ApiProfile, str]:
        async with semaphore:
            logger.info("正在检查 API账号=%s", profile.label)
            try:
                status, _note = await refresh_profile_login_status(store, profile)
            except Exception as exc:
                status = LOGIN_FAILED
                note = str(exc)
                store.update_login_status(profile.id, status, note)
                logger.warning("API账号=%s 状态刷新失败：%s", profile.label, exc)
            return profile, status

    tasks = [asyncio.create_task(refresh_one(profile)) for profile in profiles]
    for index, task in enumerate(asyncio.as_completed(tasks), start=1):
        profile, status = await task
        counts[status] = counts.get(status, 0) + 1
        logger.info("API账号=%s 状态=%s", profile.label, status)
        if progress:
            progress(index, total, profile, status)
    logger.info(
        "API 账号状态刷新完成：已登录 %s，未登录 %s，登录失败 %s，冷却中 %s",
        counts.get(LOGIN_OK, 0),
        counts.get(LOGIN_UNKNOWN, 0),
        counts.get(LOGIN_FAILED, 0),
        counts.get(LOGIN_COOLDOWN, 0),
    )
    return counts


async def authorized_profiles(
    store: ApiProfileStore,
    profile_ids: list[int] | None = None,
) -> list[ApiProfile]:
    candidates = store.available_profiles(profile_ids)
    verified: list[ApiProfile] = []
    for profile in candidates:
        status, note = await check_api_profile_authorized(profile)
        store.update_login_status(profile.id, status, note)
        if status == LOGIN_OK:
            refreshed = store.get(profile.id)
            if refreshed:
                verified.append(refreshed)
    return verified


async def send_login_code(profile: ApiProfile) -> tuple[bool, str, str]:
    if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
        return False, "", "StringSession 账号不支持验证码登录，请重新导入有效 StringSession"
    if not profile.phone.strip():
        return False, "", "该账号缺少手机号，无法发送验证码"
    if not profile.api_id or not profile.api_hash:
        return False, "", "api_id/api_hash 缺失，无法发送验证码"
    status, _note = await check_api_profile_authorized(profile)
    if status == LOGIN_OK:
        return True, "", "该账号已登录"
    session_base = session_base_path(profile.session_name)
    logger.info(
        "API账号=%s session_name=%s 正在发送验证码",
        profile.label,
        profile.session_name,
    )
    client = TelegramClient(str(session_base), profile.api_id, profile.api_hash)
    try:
        await client.connect()
        sent = await client.send_code_request(profile.phone)
        return True, sent.phone_code_hash, "验证码已发送，请在 Telegram 查看"
    except FloodWaitError as exc:
        logger.warning(
            "API账号=%s 授权失败，原因=FloodWait %s 秒",
            profile.label,
            exc.seconds,
        )
        return False, "", f"触发 FloodWait，请等待 {exc.seconds} 秒后再试"
    except Exception as exc:
        logger.warning("API账号=%s 授权失败，原因=%s", profile.label, exc)
        return False, "", str(exc)
    finally:
        await client.disconnect()


async def complete_login(
    profile: ApiProfile,
    code: str,
    phone_code_hash: str,
    password: str = "",
) -> tuple[str, str]:
    if profile.account_type == ACCOUNT_TYPE_STRING_SESSION:
        return LOGIN_UNKNOWN, "StringSession 账号不支持验证码登录，请重新导入有效 StringSession"
    if not profile.phone.strip():
        return LOGIN_FAILED, "该账号缺少手机号，无法完成验证码登录"
    if not profile.api_id or not profile.api_hash:
        return LOGIN_FAILED, "api_id/api_hash 缺失，无法完成验证码登录"
    session_base = session_base_path(profile.session_name)
    session_path = session_file_path(profile.session_name)
    logger.info(
        "API账号=%s session_name=%s 正在提交验证码",
        profile.label,
        profile.session_name,
    )
    client = TelegramClient(str(session_base), profile.api_id, profile.api_hash)
    try:
        await client.connect()
        if await client.is_user_authorized():
            logger.info("API账号=%s 授权成功，session_path=%s", profile.label, session_path)
            return LOGIN_OK, "登录成功"
        try:
            await client.sign_in(
                phone=profile.phone,
                code=code.strip(),
                phone_code_hash=phone_code_hash,
            )
        except SessionPasswordNeededError:
            if not password:
                return LOGIN_UNKNOWN, "该账号开启两步验证，请输入两步验证密码"
            await client.sign_in(password=password)
        if await client.is_user_authorized():
            logger.info("API账号=%s 授权成功，session_path=%s", profile.label, session_path)
            return LOGIN_OK, "登录成功"
        return LOGIN_UNKNOWN, "登录未完成，请重新检查验证码"
    except PhoneCodeInvalidError:
        logger.warning("API账号=%s 授权失败，原因=验证码错误", profile.label)
        return LOGIN_FAILED, "验证码错误"
    except FloodWaitError as exc:
        logger.warning(
            "API账号=%s 授权失败，原因=FloodWait %s 秒",
            profile.label,
            exc.seconds,
        )
        return LOGIN_FAILED, f"触发 FloodWait，请等待 {exc.seconds} 秒后再试"
    except Exception as exc:
        logger.warning("API账号=%s 授权失败，原因=%s", profile.label, exc)
        return LOGIN_FAILED, str(exc)
    finally:
        await client.disconnect()


def mask_api_hash(api_hash: str) -> str:
    if len(api_hash) <= 8:
        return "****"
    return f"{api_hash[:4]}****{api_hash[-4:]}"


def mask_string_session(string_session: str) -> str:
    value = (string_session or "").strip()
    if not value:
        return "-"
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}****{value[-4:]}"


def validate_session_file_for_auth(session_path: Path) -> str:
    if not session_path.exists():
        return f"session 文件不存在：{session_path}"
    try:
        size = session_path.stat().st_size
    except OSError as exc:
        return f"session 文件无法打开：{exc}"
    if size <= 0:
        return f"session 文件为空：{session_path}"
    try:
        conn = sqlite3.connect(f"file:{session_path}?mode=ro", uri=True)
        try:
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return f"session 文件无法打开或已损坏：{exc}"
    return ""


def normalize_phone_digits(phone: str) -> str:
    return "".join(char for char in str(phone) if char.isdigit())


def session_file_exists(session_name: str) -> bool:
    return any(candidate.exists() for candidate in session_file_candidates(session_name))


def session_file_candidates(session_name: str) -> list[Path]:
    return [session_file_path(session_name)]


def session_base_path(session_name: str) -> Path:
    path = Path(session_name).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    if str(path).endswith(".session"):
        path = Path(str(path)[: -len(".session")])
    return path


def session_file_path(session_name: str) -> Path:
    path = Path(session_name).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    if str(path).endswith(".session"):
        return path
    return Path(f"{path}.session")


def missing_session_note(session_name: str) -> str:
    return (
        f"session 文件不存在；当前检查会话文件：{session_file_path(session_name).name}；"
        "请重新登录或检查账号名称修改后 session 是否同步重命名"
    )


def validate_profile_label(label: str) -> str:
    label = label.strip()
    if not label:
        raise ValueError("账号名称不能为空")
    if len(label) > 30:
        raise ValueError("账号名称长度建议 1-30 个字符")
    if INVALID_LABEL_CHARS.search(label):
        raise ValueError('账号名称不能包含路径危险字符：/ \\ : * ? " < > |')
    return label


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


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _row_to_profile(row: sqlite3.Row) -> ApiProfile:
    return ApiProfile(
        id=row["id"],
        label=row["label"],
        api_id=row["api_id"],
        api_hash=row["api_hash"],
        phone=row["phone"],
        session_name=row["session_name"],
        enabled=bool(row["enabled"]),
        login_status=row["login_status"],
        last_used_at=_from_iso(row["last_used_at"]),
        cooldown_until=_from_iso(row["cooldown_until"]),
        note=row["note"],
        created_at=_from_iso(row["created_at"]) or now_utc(),
        updated_at=_from_iso(row["updated_at"]) or now_utc(),
        account_type=row["account_type"] or ACCOUNT_TYPE_PHONE_LOGIN,
        string_session=row["string_session"] or "",
    )
