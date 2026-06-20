from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from telethon import TelegramClient
from telethon.errors import FloodWaitError, UsernameInvalidError, UsernameNotOccupiedError
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat, User

from .classifier import ClassifiedStatus, classify_status

logger = logging.getLogger(__name__)

CHANNEL_USERNAME_DETAIL = "频道用户名，已经跳过"


@dataclass(frozen=True)
class LookupResult:
    username: str
    display_name: str
    classified: ClassifiedStatus
    error: str = ""


class TelegramStatusClient:
    def __init__(
        self,
        session: str,
        api_id: int,
        api_hash: str,
        phone: str | None = None,
        account_type: str = "phone_login",
        string_session: str = "",
    ) -> None:
        self.phone = phone
        self.account_type = account_type
        if account_type == "string_session":
            self.client = TelegramClient(StringSession(string_session.strip()), api_id, api_hash)
        else:
            self.client = TelegramClient(session, api_id, api_hash)

    async def __aenter__(self) -> "TelegramStatusClient":
        if self.account_type == "string_session":
            await self.client.connect()
        else:
            await self.client.start(phone=self.phone)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.client.disconnect()

    async def lookup_status(
        self,
        username: str,
        sleep_on_flood_wait: bool = True,
    ) -> LookupResult:
        clean_username = normalize_username(username)
        try:
            entity = await self.client.get_entity(clean_username)
            if is_channel_username_entity(entity):
                logger.info(
                    "channel username=%s type=%s skipped",
                    clean_username,
                    type(entity).__name__,
                )
                return make_channel_lookup_result(clean_username, entity)
            classified = classify_status(getattr(entity, "status", None))
            display_name = format_display_name(entity)
            logger.info("checked username=%s category=%s", clean_username, classified.status)
            return LookupResult(clean_username, display_name, classified)
        except FloodWaitError as exc:
            if not sleep_on_flood_wait:
                raise
            logger.warning(
                "FloodWait username=%s seconds=%s; waiting before retry",
                clean_username,
                exc.seconds,
            )
            await asyncio.sleep(exc.seconds)
            entity = await self.client.get_entity(clean_username)
            if is_channel_username_entity(entity):
                logger.info(
                    "channel username=%s type=%s skipped after FloodWait",
                    clean_username,
                    type(entity).__name__,
                )
                return make_channel_lookup_result(clean_username, entity)
            classified = classify_status(getattr(entity, "status", None))
            display_name = format_display_name(entity)
            logger.info(
                "checked after FloodWait username=%s category=%s",
                clean_username,
                classified.status,
            )
            return LookupResult(clean_username, display_name, classified)
        except (UsernameInvalidError, UsernameNotOccupiedError, ValueError) as exc:
            error = f"lookup failed: {exc}"
            logger.warning("failed username=%s error=%s", clean_username, error)
            return LookupResult(
                clean_username,
                "",
                ClassifiedStatus("invalid_username", None, error),
                error,
            )
        except Exception as exc:
            error = f"unexpected lookup error: {exc}"
            logger.exception("unexpected failure username=%s", clean_username)
            return LookupResult(
                clean_username,
                "",
                ClassifiedStatus("unknown", None, error),
                error,
            )


def normalize_username(username: str) -> str:
    clean = username.strip()
    if not clean:
        return clean
    return clean if clean.startswith("@") else f"@{clean}"


def make_channel_lookup_result(username: str, entity: object) -> LookupResult:
    return LookupResult(
        username,
        format_display_name(entity),
        ClassifiedStatus("channel_username", None, CHANNEL_USERNAME_DETAIL),
    )


def is_channel_username_entity(entity: object) -> bool:
    if isinstance(entity, (Channel, Chat)):
        return True
    if not isinstance(entity, User):
        return True

    if bool(getattr(entity, "bot", False)):
        return True
    if bool(getattr(entity, "broadcast", False)):
        return True
    if bool(getattr(entity, "megagroup", False)):
        return True

    status = getattr(entity, "status", None)
    has_public_profile_markers = bool(
        getattr(entity, "verified", False)
        or getattr(entity, "usernames", None)
        or getattr(entity, "title", None)
    )
    if status is None and has_public_profile_markers:
        return True

    return False


def format_display_name(entity: object) -> str:
    first_name = getattr(entity, "first_name", "") or ""
    last_name = getattr(entity, "last_name", "") or ""
    title = getattr(entity, "title", "") or ""
    name = " ".join(part for part in [first_name, last_name] if part).strip()
    return name or title
