"""Central logging setup.

Design goals:
  * everything (requests, responses, errors) goes to a rotating log file
  * the console stays readable - only warnings/errors unless --verbose is used
  * secrets never reach the log (see `bot.client._redact`)
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DIR = PROJECT_ROOT / "logs"

_FILE_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)-18s | %(message)s"
_CONSOLE_FORMAT = "%(levelname)-8s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_configured = False


def setup_logging(
    log_file: str = "bot.log",
    log_dir: str | Path | None = None,
    file_level: int = logging.DEBUG,
    console_level: int = logging.WARNING,
) -> Path:
    """Configure the root logger once. Returns the path of the log file."""
    global _configured

    directory = Path(log_dir) if log_dir else DEFAULT_LOG_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / log_file

    if _configured:
        return path

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    file_handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(file_level)
    file_handler.setFormatter(logging.Formatter(_FILE_FORMAT, _DATE_FORMAT))
    root.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_level)
    console_handler.setFormatter(logging.Formatter(_CONSOLE_FORMAT))
    root.addHandler(console_handler)

    # urllib3 logs one line per connection; useful only when debugging deeply.
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    _configured = True
    logging.getLogger(__name__).debug("Logging initialised -> %s", path)
    return path
