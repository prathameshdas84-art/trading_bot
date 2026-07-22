"""Exception hierarchy for the trading bot.

Every error the bot raises inherits from :class:`TradingBotError`, so the CLI
layer can catch one type and exit cleanly instead of dumping a traceback.
"""

from __future__ import annotations


class TradingBotError(Exception):
    """Base class for every error raised by this application."""


class ConfigurationError(TradingBotError):
    """Missing/invalid configuration (e.g. API credentials not set)."""


class ValidationError(TradingBotError):
    """User input failed validation before any request was sent."""


class NetworkError(TradingBotError):
    """Connection failure, timeout, or unreadable response from Binance."""


class BinanceAPIError(TradingBotError):
    """Binance returned an error payload (non-2xx or an error `code`).

    Attributes:
        code: Binance error code (e.g. -2019 "Margin is insufficient").
        message: Human readable message from Binance.
        status_code: HTTP status code of the response.
    """

    def __init__(self, code: int | None, message: str, status_code: int | None = None):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(f"Binance API error {code} (HTTP {status_code}): {message}")
