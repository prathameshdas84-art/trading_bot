"""REST client for the Binance USDT-M Futures Testnet.

Implemented with `requests` directly rather than python-binance so that the
signing scheme, retry policy and logging are all explicit and auditable.

Responsibilities of this layer:
  * HMAC-SHA256 request signing
  * server-time drift correction (avoids the classic -1021 timestamp error)
  * retries on transient network/5xx failures
  * translating HTTP/Binance errors into typed exceptions
  * logging every request and response (with secrets redacted)

It deliberately knows nothing about order *semantics* - that lives in orders.py.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlencode

import requests

from .exceptions import BinanceAPIError, ConfigurationError, NetworkError
from .validators import SymbolRules

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://testnet.binancefuture.com"
_SENSITIVE = {"signature", "apikey", "api_key", "secret"}
_RETRY_STATUS = {500, 502, 503, 504}


def _redact(params: Mapping[str, Any]) -> Dict[str, Any]:
    """Copy of `params` with credentials masked, safe to write to a log file."""
    return {
        k: ("***REDACTED***" if k.lower() in _SENSITIVE else v)
        for k, v in params.items()
    }


class BinanceFuturesClient:
    """Minimal signed HTTP client for /fapi endpoints."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        base_url: str = DEFAULT_BASE_URL,
        recv_window: int = 5000,
        timeout: int = 10,
        max_retries: int = 2,
    ) -> None:
        if not api_key or not api_secret:
            raise ConfigurationError(
                "API credentials missing. Set BINANCE_API_KEY and BINANCE_API_SECRET "
                "(env vars or .env file), or pass --api-key/--api-secret."
            )
        self.api_key = api_key
        self._api_secret = api_secret.encode("utf-8")
        self.base_url = base_url.rstrip("/")
        self.recv_window = recv_window
        self.timeout = timeout
        self.max_retries = max_retries

        self._session = requests.Session()
        self._session.headers.update(
            {"X-MBX-APIKEY": api_key, "User-Agent": "simple-futures-bot/1.0"}
        )
        self._time_offset_ms = 0
        self._exchange_info_cache: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _timestamp(self) -> int:
        return int(time.time() * 1000) + self._time_offset_ms

    def _sign(self, params: Dict[str, Any]) -> Dict[str, Any]:
        params["timestamp"] = self._timestamp()
        params.setdefault("recvWindow", self.recv_window)
        query = urlencode(params, doseq=True)
        params["signature"] = hmac.new(
            self._api_secret, query.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return params

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        signed: bool = False,
    ) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        if signed:
            params = self._sign(dict(params))

        url = f"{self.base_url}{path}"
        logger.info("REQUEST  %s %s params=%s", method, path, _redact(params))

        last_error: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 2):
            try:
                response = self._session.request(
                    method, url, params=params, timeout=self.timeout
                )
            except requests.exceptions.RequestException as exc:
                last_error = exc
                logger.warning(
                    "NETWORK  %s %s attempt %d/%d failed: %s",
                    method, path, attempt, self.max_retries + 1, exc,
                )
                if attempt > self.max_retries:
                    break
                time.sleep(0.5 * attempt)
                continue

            if response.status_code in _RETRY_STATUS and attempt <= self.max_retries:
                logger.warning(
                    "RETRY    %s %s -> HTTP %s (attempt %d)",
                    method, path, response.status_code, attempt,
                )
                time.sleep(0.5 * attempt)
                continue

            return self._handle_response(method, path, response)

        logger.error("NETWORK  %s %s exhausted retries: %s", method, path, last_error)
        raise NetworkError(
            f"Could not reach Binance at {url} after {self.max_retries + 1} attempts: {last_error}"
        )

    def _handle_response(self, method: str, path: str, response: requests.Response) -> Any:
        try:
            payload = response.json()
        except ValueError as exc:
            logger.error(
                "RESPONSE %s %s HTTP %s non-JSON body=%s",
                method, path, response.status_code, response.text[:500],
            )
            raise NetworkError(
                f"Binance returned a non-JSON response (HTTP {response.status_code})."
            ) from exc

        # Binance signals failure with a non-2xx status and/or a negative `code`.
        is_error_payload = (
            isinstance(payload, dict)
            and isinstance(payload.get("code"), int)
            and payload["code"] < 0
        )
        if response.status_code >= 400 or is_error_payload:
            code = payload.get("code") if isinstance(payload, dict) else None
            message = payload.get("msg", "Unknown error") if isinstance(payload, dict) else str(payload)
            logger.error(
                "RESPONSE %s %s HTTP %s code=%s msg=%s",
                method, path, response.status_code, code, message,
            )
            raise BinanceAPIError(code, message, response.status_code)

        logger.info("RESPONSE %s %s HTTP %s body=%s", method, path, response.status_code, payload)
        return payload

    # ------------------------------------------------------------------ #
    # Public endpoints
    # ------------------------------------------------------------------ #

    def ping(self) -> dict:
        return self._request("GET", "/fapi/v1/ping")

    def server_time(self) -> int:
        return int(self._request("GET", "/fapi/v1/time")["serverTime"])

    def sync_time(self) -> int:
        """Align local clock with Binance to avoid -1021 timestamp rejections."""
        before = int(time.time() * 1000)
        server = self.server_time()
        after = int(time.time() * 1000)
        self._time_offset_ms = server - (before + after) // 2
        logger.info("Clock offset with Binance: %d ms", self._time_offset_ms)
        return self._time_offset_ms

    def exchange_info(self, refresh: bool = False) -> Dict[str, Any]:
        if self._exchange_info_cache is None or refresh:
            self._exchange_info_cache = self._request("GET", "/fapi/v1/exchangeInfo")
        return self._exchange_info_cache

    def symbol_rules(self, symbol: str) -> SymbolRules:
        """Look up trading filters for `symbol`, raising if it is not tradable."""
        info = self.exchange_info()
        for entry in info.get("symbols", []):
            if entry.get("symbol") == symbol:
                rules = SymbolRules.from_exchange_info(entry)
                if rules.status != "TRADING":
                    raise BinanceAPIError(
                        None, f"Symbol {symbol} is not currently trading (status={rules.status}).", None
                    )
                return rules
        raise BinanceAPIError(None, f"Unknown symbol '{symbol}' on Binance USDT-M Futures.", None)

    def mark_price(self, symbol: str) -> str:
        return self._request("GET", "/fapi/v1/ticker/price", {"symbol": symbol})["price"]

    # ------------------------------------------------------------------ #
    # Signed endpoints
    # ------------------------------------------------------------------ #

    def account_balance(self) -> list:
        return self._request("GET", "/fapi/v2/balance", signed=True)

    def new_order(self, **params: Any) -> Dict[str, Any]:
        return self._request("POST", "/fapi/v1/order", params, signed=True)

    def query_order(self, symbol: str, order_id: int) -> Dict[str, Any]:
        return self._request(
            "GET", "/fapi/v1/order", {"symbol": symbol, "orderId": order_id}, signed=True
        )

    def cancel_order(self, symbol: str, order_id: int) -> Dict[str, Any]:
        return self._request(
            "DELETE", "/fapi/v1/order", {"symbol": symbol, "orderId": order_id}, signed=True
        )

    def open_orders(self, symbol: Optional[str] = None) -> list:
        return self._request("GET", "/fapi/v1/openOrders", {"symbol": symbol}, signed=True)

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "BinanceFuturesClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
