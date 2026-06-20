from __future__ import annotations

import logging
from pathlib import Path


DEFAULT_LOG_FILE = Path("logs/app.log")


def configure_logging(log_file: str | Path = DEFAULT_LOG_FILE) -> None:
    path = Path(log_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
