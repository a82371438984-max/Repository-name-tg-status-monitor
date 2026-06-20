from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_ENV_FILE = ".env"
DEFAULT_SESSION = "telegram_status"


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class TelegramConfig:
    api_id: int
    api_hash: str
    phone: str | None
    session_name: str


def load_dotenv(path: str | Path = DEFAULT_ENV_FILE) -> None:
    env_path = Path(path)
    if not env_path.exists():
        return

    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def resolve_telegram_config(args) -> TelegramConfig:
    load_dotenv()

    raw_api_id = args.api_id or os.getenv("TG_API_ID")
    api_hash = args.api_hash or os.getenv("TG_API_HASH")
    phone = args.phone or os.getenv("TG_PHONE")
    session_name = args.session or os.getenv("TG_SESSION_NAME") or DEFAULT_SESSION

    missing = []
    if not raw_api_id:
        missing.append("TG_API_ID")
    if not api_hash:
        missing.append("TG_API_HASH")
    if not phone:
        missing.append("TG_PHONE")

    if missing:
        raise ConfigError(
            "Missing Telegram configuration: "
            + ", ".join(missing)
            + ". Create .env from .env.example or pass --api-id/--api-hash/--phone."
        )

    try:
        api_id = int(raw_api_id)
    except ValueError as exc:
        raise ConfigError("TG_API_ID or --api-id must be an integer.") from exc

    return TelegramConfig(
        api_id=api_id,
        api_hash=api_hash or "",
        phone=phone,
        session_name=session_name,
    )
