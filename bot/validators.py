"""Input validation.

Two layers of checks:
  1. Cheap, offline checks (side is BUY/SELL, quantity is a positive number...).
  2. Exchange-aware checks against the live `/fapi/v1/exchangeInfo` filters
     (LOT_SIZE, PRICE_FILTER, MIN_NOTIONAL) so that we fail locally with a clear
     message instead of burning an API call on a rejectable order.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from .exceptions import ValidationError

VALID_SIDES = ("BUY", "SELL")
VALID_ORDER_TYPES = ("MARKET", "LIMIT", "STOP")
VALID_TIME_IN_FORCE = ("GTC", "IOC", "FOK", "GTX")

_BIG = Decimal("9" * 15)


def format_decimal(value: Decimal) -> str:
    """Render a Decimal the way Binance expects: plain, no exponent, no cruft."""
    return format(value.normalize(), "f")


@dataclass(frozen=True)
class SymbolRules:
    """Trading rules for one symbol, distilled from exchangeInfo."""

    symbol: str
    status: str
    quantity_precision: int
    price_precision: int
    min_qty: Decimal
    max_qty: Decimal
    step_size: Decimal
    min_price: Decimal
    max_price: Decimal
    tick_size: Decimal
    min_notional: Decimal

    @classmethod
    def from_exchange_info(cls, entry: Mapping[str, Any]) -> "SymbolRules":
        filters = {f["filterType"]: f for f in entry.get("filters", [])}
        lot = filters.get("LOT_SIZE", {})
        price = filters.get("PRICE_FILTER", {})
        notional = filters.get("MIN_NOTIONAL", {})
        return cls(
            symbol=entry["symbol"],
            status=entry.get("status", "UNKNOWN"),
            quantity_precision=int(entry.get("quantityPrecision", 8)),
            price_precision=int(entry.get("pricePrecision", 8)),
            min_qty=Decimal(str(lot.get("minQty", "0"))),
            max_qty=Decimal(str(lot.get("maxQty", _BIG))),
            step_size=Decimal(str(lot.get("stepSize", "0"))),
            min_price=Decimal(str(price.get("minPrice", "0"))),
            max_price=Decimal(str(price.get("maxPrice", _BIG))),
            tick_size=Decimal(str(price.get("tickSize", "0"))),
            # Futures uses "notional"; older payloads used "minNotional".
            min_notional=Decimal(
                str(notional.get("notional", notional.get("minNotional", "0")))
            ),
        )


# --------------------------------------------------------------------------- #
# Offline checks
# --------------------------------------------------------------------------- #

def validate_symbol(symbol: str) -> str:
    if not symbol or not symbol.strip():
        raise ValidationError("Symbol is required (e.g. BTCUSDT).")
    cleaned = symbol.strip().upper()
    if not cleaned.isalnum():
        raise ValidationError(f"Symbol '{symbol}' contains invalid characters.")
    return cleaned


def validate_side(side: str) -> str:
    cleaned = (side or "").strip().upper()
    if cleaned not in VALID_SIDES:
        raise ValidationError(f"Side must be one of {VALID_SIDES}, got '{side}'.")
    return cleaned


def validate_order_type(order_type: str) -> str:
    cleaned = (order_type or "").strip().upper().replace("-", "_")
    if cleaned in ("STOP_LIMIT", "STOPLIMIT"):
        cleaned = "STOP"
    if cleaned not in VALID_ORDER_TYPES:
        raise ValidationError(
            f"Order type must be one of {VALID_ORDER_TYPES} (STOP = stop-limit), got '{order_type}'."
        )
    return cleaned


def validate_time_in_force(tif: str) -> str:
    cleaned = (tif or "").strip().upper()
    if cleaned not in VALID_TIME_IN_FORCE:
        raise ValidationError(
            f"timeInForce must be one of {VALID_TIME_IN_FORCE}, got '{tif}'."
        )
    return cleaned


def parse_positive_decimal(raw: Any, field: str) -> Decimal:
    if raw is None or str(raw).strip() == "":
        raise ValidationError(f"{field} is required.")
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation as exc:
        raise ValidationError(f"{field} must be a number, got '{raw}'.") from exc
    if not value.is_finite():
        raise ValidationError(f"{field} must be a finite number, got '{raw}'.")
    if value <= 0:
        raise ValidationError(f"{field} must be greater than zero, got '{raw}'.")
    return value


# --------------------------------------------------------------------------- #
# Exchange-aware checks
# --------------------------------------------------------------------------- #

def _assert_multiple(value: Decimal, floor: Decimal, step: Decimal, field: str) -> None:
    if step <= 0:
        return
    remainder = (value - floor) % step
    if remainder != 0:
        raise ValidationError(
            f"{field} {format_decimal(value)} does not respect the exchange step size "
            f"{format_decimal(step)}. Try {format_decimal(value - remainder)}."
        )


def validate_quantity(quantity: Decimal, rules: SymbolRules) -> Decimal:
    if quantity < rules.min_qty:
        raise ValidationError(
            f"Quantity {format_decimal(quantity)} is below the minimum "
            f"{format_decimal(rules.min_qty)} for {rules.symbol}."
        )
    if quantity > rules.max_qty:
        raise ValidationError(
            f"Quantity {format_decimal(quantity)} exceeds the maximum "
            f"{format_decimal(rules.max_qty)} for {rules.symbol}."
        )
    _assert_multiple(quantity, rules.min_qty, rules.step_size, "Quantity")
    return quantity


def validate_price(price: Decimal, rules: SymbolRules, label: str = "Price") -> Decimal:
    if rules.min_price > 0 and price < rules.min_price:
        raise ValidationError(
            f"{label} {format_decimal(price)} is below the minimum "
            f"{format_decimal(rules.min_price)} for {rules.symbol}."
        )
    if rules.max_price > 0 and price > rules.max_price:
        raise ValidationError(
            f"{label} {format_decimal(price)} exceeds the maximum "
            f"{format_decimal(rules.max_price)} for {rules.symbol}."
        )
    _assert_multiple(price, rules.min_price, rules.tick_size, label)
    return price


def validate_notional(quantity: Decimal, price: Decimal, rules: SymbolRules) -> None:
    if rules.min_notional <= 0:
        return
    notional = quantity * price
    if notional < rules.min_notional:
        raise ValidationError(
            f"Order notional {format_decimal(notional)} USDT is below the exchange minimum "
            f"{format_decimal(rules.min_notional)} USDT for {rules.symbol}."
        )
