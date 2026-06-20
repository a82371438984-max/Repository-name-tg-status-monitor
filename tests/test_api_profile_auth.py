from __future__ import annotations

import unittest
import asyncio
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import tg_status_monitor.api_profiles as api_profiles
from tg_status_monitor.api_profiles import (
    ACCOUNT_TYPE_SESSION_FILE,
    ACCOUNT_TYPE_STRING_SESSION,
    LOGIN_FAILED,
    LOGIN_OK,
    LOGIN_UNKNOWN,
    ApiProfile,
    ApiProfileStore,
    check_api_profile_authorized,
    mask_string_session,
    refresh_all_login_status_with_progress,
    send_login_code,
    session_base_path,
    session_file_path,
)


class FakeTelegramClient:
    authorized = True
    fail_connect = False
    disconnected = False
    last_session_name = ""

    def __init__(self, session_name, api_id, api_hash):
        type(self).last_session_name = session_name
        self.session_name = session_name
        self.api_id = api_id
        self.api_hash = api_hash

    async def connect(self):
        if self.fail_connect:
            raise RuntimeError("connect failed")

    async def is_user_authorized(self):
        return self.authorized

    async def disconnect(self):
        type(self).disconnected = True


class ApiProfileAuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.original_client = api_profiles.TelegramClient
        self.original_session_exists = api_profiles.session_file_exists
        self.original_string_session = api_profiles.StringSession
        self.original_validate_session_file = api_profiles.validate_session_file_for_auth
        self.original_refresh_profile_login_status = api_profiles.refresh_profile_login_status
        api_profiles.TelegramClient = FakeTelegramClient
        api_profiles.StringSession = lambda value: f"StringSession:{value}"
        FakeTelegramClient.authorized = True
        FakeTelegramClient.fail_connect = False
        FakeTelegramClient.disconnected = False
        FakeTelegramClient.last_session_name = ""

    async def asyncTearDown(self) -> None:
        api_profiles.TelegramClient = self.original_client
        api_profiles.session_file_exists = self.original_session_exists
        api_profiles.StringSession = self.original_string_session
        api_profiles.validate_session_file_for_auth = self.original_validate_session_file
        api_profiles.refresh_profile_login_status = self.original_refresh_profile_login_status

    async def test_missing_session_is_not_logged_in(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: False

        with self.assertLogs(api_profiles.logger, level="INFO") as logs:
            status, note = await check_api_profile_authorized(make_profile())

        self.assertEqual(status, LOGIN_UNKNOWN)
        self.assertIn("session 文件不存在；当前检查会话文件：session_api_01.session", note)
        self.assertIn("请重新登录", note)
        self.assertIn(
            "API账号=api_01 未登录，session 文件不存在，session_name=session_api_01",
            "\n".join(logs.output),
        )

    async def test_authorized_session_is_logged_in(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: True

        status, note = await check_api_profile_authorized(make_profile())

        self.assertEqual(status, LOGIN_OK)
        self.assertEqual(note, "登录成功")
        self.assertTrue(FakeTelegramClient.disconnected)

    async def test_unauthorized_session_is_not_logged_in(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: True
        FakeTelegramClient.authorized = False

        status, note = await check_api_profile_authorized(make_profile())

        self.assertEqual(status, LOGIN_UNKNOWN)
        self.assertEqual(note, "session 未授权，请重新登录")

    async def test_connection_failure_is_login_failed(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: True
        FakeTelegramClient.fail_connect = True

        status, note = await check_api_profile_authorized(make_profile())

        self.assertEqual(status, LOGIN_FAILED)
        self.assertIn("connect failed", note)

    async def test_session_name_with_dot_keeps_full_name(self) -> None:
        self.assertTrue(str(session_base_path("telegram_status_api.1")).endswith("telegram_status_api.1"))
        self.assertTrue(str(session_file_path("telegram_status_api.1")).endswith("telegram_status_api.1.session"))

    async def test_string_session_authorized_without_session_file(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: False
        profile = make_profile()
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
            account_type=ACCOUNT_TYPE_STRING_SESSION,
            string_session="abcd1234wxyz",
        )

        status, note = await check_api_profile_authorized(profile)

        self.assertEqual(status, LOGIN_OK)
        self.assertEqual(note, "登录成功")
        self.assertEqual(FakeTelegramClient.last_session_name, "StringSession:abcd1234wxyz")

    async def test_empty_string_session_is_not_logged_in(self) -> None:
        profile = make_profile()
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
            account_type=ACCOUNT_TYPE_STRING_SESSION,
            string_session="",
        )

        status, note = await check_api_profile_authorized(profile)

        self.assertEqual(status, LOGIN_UNKNOWN)
        self.assertIn("StringSession 为空", note)

    def test_mask_string_session(self) -> None:
        self.assertEqual(mask_string_session("1AQAabcdefx9K2"), "1AQA****x9K2")

    async def test_session_file_unauthorized_has_clear_note(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: True
        api_profiles.validate_session_file_for_auth = lambda _session_path: ""
        FakeTelegramClient.authorized = False
        profile = make_profile()
        profile = ApiProfile(
            id=profile.id,
            label=profile.label,
            api_id=profile.api_id,
            api_hash=profile.api_hash,
            phone=profile.phone,
            session_name=profile.session_name,
            enabled=profile.enabled,
            login_status=profile.login_status,
            last_used_at=profile.last_used_at,
            cooldown_until=profile.cooldown_until,
            note=profile.note,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
            account_type=ACCOUNT_TYPE_SESSION_FILE,
        )

        status, note = await check_api_profile_authorized(profile)

        self.assertEqual(status, LOGIN_UNKNOWN)
        self.assertIn("session 未授权，请重新登录", note)
        self.assertIn("is_user_authorized=False", note)
        self.assertIn("json 与 session 不匹配", note)

    async def test_session_file_empty_file_has_clear_note(self) -> None:
        api_profiles.session_file_exists = lambda _session_name: True
        profile = make_profile()
        profile = ApiProfile(
            id=profile.id,
            label=profile.label,
            api_id=profile.api_id,
            api_hash=profile.api_hash,
            phone=profile.phone,
            session_name=profile.session_name,
            enabled=profile.enabled,
            login_status=profile.login_status,
            last_used_at=profile.last_used_at,
            cooldown_until=profile.cooldown_until,
            note=profile.note,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
            account_type=ACCOUNT_TYPE_SESSION_FILE,
        )
        api_profiles.validate_session_file_for_auth = lambda _session_path: "session 文件为空：x.session"

        status, note = await check_api_profile_authorized(profile)

        self.assertEqual(status, LOGIN_FAILED)
        self.assertIn("session 文件为空", note)

    async def test_session_file_send_code_requires_phone(self) -> None:
        profile = make_profile()
        profile = ApiProfile(
            id=profile.id,
            label=profile.label,
            api_id=profile.api_id,
            api_hash=profile.api_hash,
            phone="",
            session_name=profile.session_name,
            enabled=profile.enabled,
            login_status=profile.login_status,
            last_used_at=profile.last_used_at,
            cooldown_until=profile.cooldown_until,
            note=profile.note,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
            account_type=ACCOUNT_TYPE_SESSION_FILE,
        )

        ok, phone_code_hash, message = await send_login_code(profile)

        self.assertFalse(ok)
        self.assertEqual(phone_code_hash, "")
        self.assertIn("缺少手机号", message)

    async def test_refresh_all_login_status_runs_with_limited_concurrency(self) -> None:
        active = 0
        max_active = 0

        async def fake_refresh(store, profile):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return LOGIN_OK, "登录成功"

        api_profiles.refresh_profile_login_status = fake_refresh
        with tempfile.TemporaryDirectory() as td:
            store = ApiProfileStore(Path(td) / "status.sqlite3")
            for index in range(6):
                store.add_profile(
                    f"api_{index}",
                    1000 + index,
                    "hashhash",
                    f"+1000000000{index}",
                    f"session_{index}",
                )

            counts = await refresh_all_login_status_with_progress(store, concurrency=3)

        self.assertEqual(counts[LOGIN_OK], 6)
        self.assertEqual(max_active, 3)

    def test_api_profile_store_allows_more_than_100_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ApiProfileStore(Path(td) / "status.sqlite3")
            for index in range(101):
                store.add_profile(
                    f"api_{index}",
                    1000 + index,
                    "hashhash",
                    f"+100000{index}",
                    f"session_{index}",
                )

            self.assertEqual(len(store.list_profiles()), 101)


def make_profile() -> ApiProfile:
    now = datetime(2026, 6, 16, tzinfo=timezone.utc)
    return ApiProfile(
        id=1,
        label="api_01",
        api_id=123,
        api_hash="hash",
        phone="+10000000000",
        session_name="session_api_01",
        enabled=True,
        login_status=LOGIN_UNKNOWN,
        last_used_at=None,
        cooldown_until=None,
        note="",
        created_at=now,
        updated_at=now,
    )


if __name__ == "__main__":
    unittest.main()
