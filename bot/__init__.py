"""Simplified Binance USDT-M Futures Testnet trading bot."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

from .client import DEFAULT_BASE_URL, BinanceFuturesClient
from .exceptions import (
    BinanceAPIError,
    ConfigurationError,
    NetworkError,
    TradingBotError,
    ValidationError,
)
from .logging_config import setup_logging
from .orders import OrderManager, OrderRequest, OrderResult

__version__ = "1.0.0"

__all__ = [
    "BinanceFuturesClient",
    "OrderManager",
    "OrderRequest",
    "OrderResult",
    "TradingBotError",
    "ConfigurationError",
    "ValidationError",
    "BinanceAPIError",
    "NetworkError",
    "setup_logging",
    "load_credentials",
    "DEFAULT_BASE_URL",
    "__version__",
]


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader so python-dotenv stays an optional dependency."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def load_credentials(
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Resolve credentials from CLI args, then environment, then .env file."""
    _load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    key = api_key or os.getenv("BINANCE_API_KEY", "")
    secret = api_secret or os.getenv("BINANCE_API_SECRET", "")
    url = base_url or os.getenv("BINANCE_BASE_URL", DEFAULT_BASE_URL)
    return key, secret, url
