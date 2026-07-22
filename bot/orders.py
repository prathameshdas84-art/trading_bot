"""Order placement logic.

This layer turns validated user intent into a Binance payload, sends it through
the client, then normalises the response into a flat dict the CLI can print.
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Dict, Optional

from .client import BinanceFuturesClient
from .validators import (
    format_decimal,
    parse_positive_decimal,
    validate_notional,
    validate_order_type,
    validate_price,
    validate_quantity,
    validate_side,
    validate_symbol,
    validate_time_in_force,
)

logger = logging.getLogger(__name__)


@dataclass
class OrderRequest:
    """Everything the user asked for, after validation."""

    symbol: str
    side: str
    type: str
    quantity: Decimal
    price: Optional[Decimal] = None
    stop_price: Optional[Decimal] = None
    time_in_force: Optional[str] = None
    reduce_only: bool = False

    def to_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "symbol": self.symbol,
            "side": self.side,
            "type": self.type,
            "quantity": format_decimal(self.quantity),
        }
        if self.price is not None:
            payload["price"] = format_decimal(self.price)
        if self.stop_price is not None:
            payload["stopPrice"] = format_decimal(self.stop_price)
        if self.time_in_force:
            payload["timeInForce"] = self.time_in_force
        if self.reduce_only:
            payload["reduceOnly"] = "true"
        return payload

    def summary_lines(self) -> list[str]:
        lines = [
            f"  Symbol      : {self.symbol}",
            f"  Side        : {self.side}",
            f"  Type        : {'STOP (stop-limit)' if self.type == 'STOP' else self.type}",
            f"  Quantity    : {format_decimal(self.quantity)}",
        ]
        if self.stop_price is not None:
            lines.append(f"  Stop price  : {format_decimal(self.stop_price)}")
        if self.price is not None:
            lines.append(f"  Limit price : {format_decimal(self.price)}")
        if self.time_in_force:
            lines.append(f"  TimeInForce : {self.time_in_force}")
        if self.reduce_only:
            lines.append("  ReduceOnly  : true")
        return lines


@dataclass
class OrderResult:
    """Flattened, print-friendly view of a Binance order response."""

    order_id: Optional[int]
    client_order_id: Optional[str]
    symbol: Optional[str]
    side: Optional[str]
    type: Optional[str]
    status: Optional[str]
    orig_qty: Optional[str]
    executed_qty: Optional[str]
    avg_price: Optional[str]
    price: Optional[str]
    stop_price: Optional[str]
    time_in_force: Optional[str]
    raw: Dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_response(cls, response: Dict[str, Any]) -> "OrderResult":
        return cls(
            order_id=response.get("orderId"),
            client_order_id=response.get("clientOrderId"),
            symbol=response.get("symbol"),
            side=response.get("side"),
            type=response.get("type") or response.get("origType"),
            status=response.get("status"),
            orig_qty=response.get("origQty"),
            executed_qty=response.get("executedQty"),
            avg_price=response.get("avgPrice"),
            price=response.get("price"),
            stop_price=response.get("stopPrice"),
            time_in_force=response.get("timeInForce"),
            raw=response,
        )

    def as_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("raw", None)
        return data


class OrderManager:
    """High-level API used by the CLI: validate -> build -> send -> normalise."""

    def __init__(self, client: BinanceFuturesClient) -> None:
        self.client = client

    # -------------------------------------------------------------- #
    # Builders
    # -------------------------------------------------------------- #

    def build_request(
        self,
        symbol: str,
        side: str,
        order_type: str,
        quantity: Any,
        price: Any = None,
        stop_price: Any = None,
        time_in_force: str = "GTC",
        reduce_only: bool = False,
    ) -> OrderRequest:
        """Validate raw user input and return a ready-to-send OrderRequest.

        Raises ValidationError (offline problems) or BinanceAPIError (unknown
        symbol) before any order is actually placed.
        """
        symbol = validate_symbol(symbol)
        side = validate_side(side)
        order_type = validate_order_type(order_type)
        qty = parse_positive_decimal(quantity, "Quantity")

        rules = self.client.symbol_rules(symbol)
        validate_quantity(qty, rules)

        limit_price: Optional[Decimal] = None
        trigger_price: Optional[Decimal] = None
        tif: Optional[str] = None

        if order_type in ("LIMIT", "STOP"):
            limit_price = parse_positive_decimal(price, "Price (required for LIMIT/STOP orders)")
            validate_price(limit_price, rules, "Price")
            validate_notional(qty, limit_price, rules)
            tif = validate_time_in_force(time_in_force)

        if order_type == "STOP":
            trigger_price = parse_positive_decimal(stop_price, "Stop price (required for STOP orders)")
            validate_price(trigger_price, rules, "Stop price")

        if order_type == "MARKET":
            # No price is submitted, but notional still has to clear the filter,
            # so check it against the current mark price.
            if rules.min_notional > 0:
                reference = Decimal(self.client.mark_price(symbol))
                validate_notional(qty, reference, rules)

        return OrderRequest(
            symbol=symbol,
            side=side,
            type=order_type,
            quantity=qty,
            price=limit_price,
            stop_price=trigger_price,
            time_in_force=tif,
            reduce_only=reduce_only,
        )

    # -------------------------------------------------------------- #
    # Execution
    # -------------------------------------------------------------- #

    def place(self, request: OrderRequest, poll_fill: bool = True) -> OrderResult:
        """Submit an order and return the normalised result."""
        payload = request.to_payload()
        logger.info("Placing order: %s", payload)
        response = self.client.new_order(**payload)
        result = OrderResult.from_response(response)
        logger.info(
            "Order accepted: id=%s status=%s executedQty=%s avgPrice=%s",
            result.order_id, result.status, result.executed_qty, result.avg_price,
        )

        # MARKET orders often come back as NEW with executedQty 0; a single
        # follow-up query gives the caller the actual fill.
        if poll_fill and request.type == "MARKET" and result.order_id:
            filled = self._poll_fill(request.symbol, result.order_id)
            if filled is not None:
                result = filled
        return result

    def _poll_fill(self, symbol: str, order_id: int, attempts: int = 3, delay: float = 0.4):
        for attempt in range(attempts):
            time.sleep(delay)
            try:
                response = self.client.query_order(symbol, order_id)
            except Exception as exc:  # non-fatal: we already have the ack
                logger.warning("Fill polling failed for order %s: %s", order_id, exc)
                return None
            result = OrderResult.from_response(response)
            if result.status in ("FILLED", "PARTIALLY_FILLED", "CANCELED", "EXPIRED", "REJECTED"):
                logger.info("Fill confirmed for order %s: status=%s", order_id, result.status)
                return result
        return result

    # Convenience wrappers ------------------------------------------------ #

    def market_order(self, symbol: str, side: str, quantity: Any, **kwargs) -> OrderResult:
        return self.place(self.build_request(symbol, side, "MARKET", quantity, **kwargs))

    def limit_order(self, symbol: str, side: str, quantity: Any, price: Any, **kwargs) -> OrderResult:
        return self.place(self.build_request(symbol, side, "LIMIT", quantity, price=price, **kwargs))

    def stop_limit_order(
        self, symbol: str, side: str, quantity: Any, price: Any, stop_price: Any, **kwargs
    ) -> OrderResult:
        return self.place(
            self.build_request(symbol, side, "STOP", quantity, price=price, stop_price=stop_price, **kwargs)
        )
