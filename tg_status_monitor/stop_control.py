from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .db import StatusDatabase

STOP_REQUEST_PATH = Path("logs/check_stop_request.json")


def request_stop(
    db_path: str | Path,
    job_id: str,
    reason: str = "收到终止请求",
    source: str = "dashboard",
) -> None:
    STOP_REQUEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "job_id": job_id,
        "stop_requested": True,
        "reason": reason,
        "source": source,
        "requested_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp_path = STOP_REQUEST_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(STOP_REQUEST_PATH)
    StatusDatabase(db_path).update_check_job(
        job_id,
        stop_requested=True,
        stop_reason=reason,
    )


def clear_stop_request(job_id: str | None = None) -> None:
    payload = read_stop_request()
    if job_id and payload.get("job_id") != job_id:
        return
    if STOP_REQUEST_PATH.exists():
        STOP_REQUEST_PATH.unlink()


def is_stop_requested(db_path: str | Path, job_id: str) -> bool:
    payload = read_stop_request()
    if payload.get("job_id") == job_id and payload.get("stop_requested"):
        return True
    return StatusDatabase(db_path).check_job_stop_requested(job_id)


def read_stop_request() -> dict[str, object]:
    if not STOP_REQUEST_PATH.exists():
        return {}
    try:
        payload = json.loads(STOP_REQUEST_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}
