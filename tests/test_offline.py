"""Offline sanity tests - no network, no API keys needed.

Run with:  python -m unittest discover -s tests -v
"""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.exceptions import ValidationError
from bot.orders import OrderManager, OrderResult
from bot.validators import SymbolRules, format_decimal, validate_order_type, validate_side

EXCHANGE_ENTRY = {
    "symbol": "BTCUSDT",
    "status": "TRADING",
    "quantityPrecision": 3,
    "pricePrecision": 2,
    "filters": [
        {"filterType": "LOT_SIZE", "minQty": "0.001", "maxQty": "1000", "stepSize": "0.001"},
        {"filterType": "PRICE_FILTER", "minPrice": "556.80", "maxPrice": "4529764", "tickSize": "0.10"},
        {"filterType": "MIN_NOTIONAL", "notional": "100"},
    ],
}


class FakeClient:
    """Stands in for BinanceFuturesClient without touching the network."""

    def __init__(self):
        self.sent = []

    def symbol_rules(self, symbol):
        if symbol != "BTCUSDT":
            raise ValidationError(f"Unknown symbol {symbol}")
        return SymbolRules.from_exchange_info(EXCHANGE_ENTRY)

    def mark_price(self, symbol):
        return "95000.00"

    def new_order(self, **params):
        self.sent.append(params)
        return {
            "orderId": 4321, "clientOrderId": "abc", "symbol": params["symbol"],
            "side": params["side"], "type": params["type"], "status": "NEW",
            "origQty": params["quantity"], "executedQty": "0", "avgPrice": "0",
            "price": params.get("price", "0"), "stopPrice": params.get("stopPrice", "0"),
            "timeInForce": params.get("timeInForce", "GTC"),
        }

    def query_order(self, symbol, order_id):
        return {"orderId": order_id, "symbol": symbol, "status": "FILLED",
                "executedQty": "0.002", "avgPrice": "95012.30", "origQty": "0.002",
                "side": "BUY", "type": "MARKET"}


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self.rules = SymbolRules.from_exchange_info(EXCHANGE_ENTRY)

    def test_side_normalisation(self):
        self.assertEqual(validate_side("buy"), "BUY")
        with self.assertRaises(ValidationError):
            validate_side("long")

    def test_stop_limit_alias(self):
        self.assertEqual(validate_order_type("stop-limit"), "STOP")

    def test_format_decimal_has_no_exponent(self):
        self.assertEqual(format_decimal(Decimal("0.00100")), "0.001")
        self.assertEqual(format_decimal(Decimal("100.00")), "100")


class OrderBuildingTests(unittest.TestCase):
    def setUp(self):
        self.manager = OrderManager(FakeClient())

    def test_market_order_payload(self):
        request = self.manager.build_request("btcusdt", "buy", "market", "0.002")
        self.assertEqual(
            request.to_payload(),
            {"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "0.002"},
        )

    def test_limit_order_payload(self):
        request = self.manager.build_request("BTCUSDT", "SELL", "LIMIT", "0.002", price="95000.0")
        payload = request.to_payload()
        self.assertEqual(payload["type"], "LIMIT")
        self.assertEqual(payload["price"], "95000")
        self.assertEqual(payload["timeInForce"], "GTC")

    def test_stop_limit_payload(self):
        request = self.manager.build_request(
            "BTCUSDT", "SELL", "stop-limit", "0.002", price="89900.0", stop_price="90000.0"
        )
        payload = request.to_payload()
        self.assertEqual(payload["type"], "STOP")
        self.assertEqual(payload["stopPrice"], "90000")

    def test_limit_requires_price(self):
        with self.assertRaises(ValidationError):
            self.manager.build_request("BTCUSDT", "BUY", "LIMIT", "0.002")

    def test_quantity_below_min(self):
        with self.assertRaises(ValidationError):
            self.manager.build_request("BTCUSDT", "BUY", "MARKET", "0.0001")

    def test_quantity_step_violation(self):
        with self.assertRaises(ValidationError) as ctx:
            self.manager.build_request("BTCUSDT", "BUY", "MARKET", "0.0025")
        self.assertIn("step size", str(ctx.exception))

    def test_price_tick_violation(self):
        with self.assertRaises(ValidationError) as ctx:
            self.manager.build_request("BTCUSDT", "BUY", "LIMIT", "0.002", price="95000.05")
        self.assertIn("step size", str(ctx.exception))

    def test_min_notional_enforced(self):
        with self.assertRaises(ValidationError) as ctx:
            self.manager.build_request("BTCUSDT", "BUY", "LIMIT", "0.001", price="1000")
        self.assertIn("notional", str(ctx.exception))

    def test_negative_quantity_rejected(self):
        with self.assertRaises(ValidationError):
            self.manager.build_request("BTCUSDT", "BUY", "MARKET", "-1")

    def test_non_numeric_quantity_rejected(self):
        with self.assertRaises(ValidationError):
            self.manager.build_request("BTCUSDT", "BUY", "MARKET", "abc")


class ExecutionTests(unittest.TestCase):
    def test_market_order_polls_for_fill(self):
        manager = OrderManager(FakeClient())
        result = manager.market_order("BTCUSDT", "BUY", "0.002")
        self.assertIsInstance(result, OrderResult)
        self.assertEqual(result.status, "FILLED")
        self.assertEqual(result.avg_price, "95012.30")

    def test_limit_order_returns_ack(self):
        manager = OrderManager(FakeClient())
        result = manager.limit_order("BTCUSDT", "SELL", "0.002", "95000")
        self.assertEqual(result.order_id, 4321)
        self.assertEqual(result.status, "NEW")


if __name__ == "__main__":
    unittest.main()
