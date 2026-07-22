#!/usr/bin/env python3
"""Command line interface for the Binance Futures Testnet trading bot.

Examples
--------
    python cli.py market --symbol BTCUSDT --side BUY  --quantity 0.002
    python cli.py limit  --symbol BTCUSDT --side SELL --quantity 0.002 --price 95000
    python cli.py stop-limit --symbol BTCUSDT --side SELL --quantity 0.002 \
        --stop-price 90000 --price 89900
    python cli.py balance
    python cli.py interactive
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Optional

from bot import (
    BinanceAPIError,
    BinanceFuturesClient,
    ConfigurationError,
    NetworkError,
    OrderManager,
    TradingBotError,
    ValidationError,
    __version__,
    load_credentials,
    setup_logging,
)
from bot.orders import OrderRequest, OrderResult

logger = logging.getLogger("cli")

RULE = "-" * 58


# --------------------------------------------------------------------------- #
# Printing helpers
# --------------------------------------------------------------------------- #

def print_request(request: OrderRequest) -> None:
    print(f"\n{RULE}\nORDER REQUEST\n{RULE}")
    for line in request.summary_lines():
        print(line)


def print_result(result: OrderResult) -> None:
    print(f"\n{RULE}\nORDER RESPONSE\n{RULE}")
    rows = [
        ("Order ID", result.order_id),
        ("Client order ID", result.client_order_id),
        ("Symbol", result.symbol),
        ("Side", result.side),
        ("Type", result.type),
        ("Status", result.status),
        ("Original qty", result.orig_qty),
        ("Executed qty", result.executed_qty),
        ("Average price", result.avg_price),
        ("Limit price", result.price),
        ("Stop price", result.stop_price),
        ("Time in force", result.time_in_force),
    ]
    for label, value in rows:
        if value not in (None, "", "0", "0.00"):
            print(f"  {label:<16}: {value}")


def print_success(result: OrderResult) -> None:
    filled = result.executed_qty not in (None, "", "0")
    if result.status == "FILLED":
        print(f"\nSUCCESS: order {result.order_id} filled "
              f"({result.executed_qty} @ avg {result.avg_price}).")
    elif filled:
        print(f"\nSUCCESS: order {result.order_id} partially filled "
              f"({result.executed_qty}/{result.orig_qty}). Status: {result.status}.")
    else:
        print(f"\nSUCCESS: order {result.order_id} accepted and resting on the book. "
              f"Status: {result.status}.")


def fail(message: str, exit_code: int = 1) -> int:
    print(f"\nFAILED: {message}", file=sys.stderr)
    return exit_code


# --------------------------------------------------------------------------- #
# Command handlers
# --------------------------------------------------------------------------- #

def _build_manager(args: argparse.Namespace) -> OrderManager:
    key, secret, url = load_credentials(args.api_key, args.api_secret, args.base_url)
    client = BinanceFuturesClient(key, secret, base_url=url, recv_window=args.recv_window)
    client.sync_time()
    return OrderManager(client)


def handle_order(args: argparse.Namespace, order_type: str) -> int:
    manager = _build_manager(args)
    request = manager.build_request(
        symbol=args.symbol,
        side=args.side,
        order_type=order_type,
        quantity=args.quantity,
        price=getattr(args, "price", None),
        stop_price=getattr(args, "stop_price", None),
        time_in_force=getattr(args, "time_in_force", "GTC"),
        reduce_only=getattr(args, "reduce_only", False),
    )
    print_request(request)

    if args.dry_run:
        print("\nDRY RUN: validation passed, no order was sent.")
        logger.info("Dry run for %s", request.to_payload())
        return 0

    if not args.yes and not _confirm("\nSubmit this order? [y/N]: "):
        print("Cancelled by user.")
        return 0

    result = manager.place(request)
    print_result(result)
    print_success(result)
    return 0


def handle_balance(args: argparse.Namespace) -> int:
    manager = _build_manager(args)
    balances = manager.client.account_balance()
    print(f"\n{RULE}\nACCOUNT BALANCE (testnet)\n{RULE}")
    for entry in balances:
        if float(entry.get("balance", 0)) != 0:
            print(f"  {entry['asset']:<8} balance={entry['balance']:<18} "
                  f"available={entry.get('availableBalance')}")
    return 0


def handle_price(args: argparse.Namespace) -> int:
    manager = _build_manager(args)
    symbol = args.symbol.upper()
    print(f"\n{symbol} last price: {manager.client.mark_price(symbol)}")
    return 0


def handle_open_orders(args: argparse.Namespace) -> int:
    manager = _build_manager(args)
    orders = manager.client.open_orders(args.symbol.upper() if args.symbol else None)
    if not orders:
        print("\nNo open orders.")
        return 0
    print(f"\n{RULE}\nOPEN ORDERS\n{RULE}")
    for order in orders:
        print(f"  {order['orderId']}  {order['symbol']:<10} {order['side']:<4} "
              f"{order['type']:<12} qty={order['origQty']:<10} price={order['price']}")
    return 0


def handle_cancel(args: argparse.Namespace) -> int:
    manager = _build_manager(args)
    response = manager.client.cancel_order(args.symbol.upper(), args.order_id)
    print(f"\nCancelled order {response.get('orderId')} (status {response.get('status')}).")
    return 0


# --------------------------------------------------------------------------- #
# Interactive mode (bonus: enhanced CLI UX)
# --------------------------------------------------------------------------- #

def _confirm(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _ask(prompt: str, default: Optional[str] = None, choices: Optional[tuple] = None) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        raw = input(f"{prompt}{suffix}: ").strip()
        value = raw or (default or "")
        if not value:
            print("  ! This field is required.")
            continue
        if choices and value.upper() not in choices:
            print(f"  ! Choose one of {', '.join(choices)}.")
            continue
        return value


def handle_interactive(args: argparse.Namespace) -> int:
    manager = _build_manager(args)
    print(f"\nBinance Futures Testnet bot v{__version__} - interactive mode")

    while True:
        print(f"\n{RULE}")
        print("  1) Market order\n  2) Limit order\n  3) Stop-limit order")
        print("  4) Check price\n  5) Account balance\n  6) Open orders\n  0) Quit")
        print(RULE)
        try:
            choice = input("Select an option: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0

        if choice == "0":
            print("Bye.")
            return 0

        try:
            if choice in ("1", "2", "3"):
                order_type = {"1": "MARKET", "2": "LIMIT", "3": "STOP"}[choice]
                symbol = _ask("Symbol", "BTCUSDT").upper()
                print(f"  current price: {manager.client.mark_price(symbol)}")
                side = _ask("Side (BUY/SELL)", "BUY", ("BUY", "SELL")).upper()
                quantity = _ask("Quantity")
                price = _ask("Limit price") if order_type in ("LIMIT", "STOP") else None
                stop_price = _ask("Stop trigger price") if order_type == "STOP" else None

                request = manager.build_request(
                    symbol, side, order_type, quantity, price=price, stop_price=stop_price
                )
                print_request(request)
                if _confirm("\nSubmit this order? [y/N]: "):
                    result = manager.place(request)
                    print_result(result)
                    print_success(result)
                else:
                    print("Cancelled.")

            elif choice == "4":
                symbol = _ask("Symbol", "BTCUSDT").upper()
                print(f"  {symbol}: {manager.client.mark_price(symbol)}")

            elif choice == "5":
                for entry in manager.client.account_balance():
                    if float(entry.get("balance", 0)) != 0:
                        print(f"  {entry['asset']:<8} {entry['balance']}")

            elif choice == "6":
                orders = manager.client.open_orders()
                print("  (none)" if not orders else "")
                for order in orders:
                    print(f"  {order['orderId']} {order['symbol']} {order['side']} "
                          f"{order['type']} qty={order['origQty']} price={order['price']}")
            else:
                print("  ! Unrecognised option.")

        except (ValidationError, BinanceAPIError, NetworkError) as exc:
            print(f"  ! {exc}")
            logger.error("Interactive command failed: %s", exc)
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Place orders on the Binance USDT-M Futures Testnet.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--api-key", help="Overrides BINANCE_API_KEY")
    common.add_argument("--api-secret", help="Overrides BINANCE_API_SECRET")
    common.add_argument("--base-url", help="Overrides BINANCE_BASE_URL")
    common.add_argument("--recv-window", type=int, default=5000, help="recvWindow in ms (default 5000)")
    common.add_argument("--log-file", default="bot.log", help="Log file name (default bot.log)")
    common.add_argument("-v", "--verbose", action="store_true", help="Also print debug logs to console")

    trade = argparse.ArgumentParser(add_help=False, parents=[common])
    trade.add_argument("--symbol", required=True, help="Trading pair, e.g. BTCUSDT")
    trade.add_argument("--side", required=True, choices=["BUY", "SELL", "buy", "sell"])
    trade.add_argument("--quantity", required=True, help="Order quantity in base asset")
    trade.add_argument("--reduce-only", action="store_true", help="Only reduce an existing position")
    trade.add_argument("--dry-run", action="store_true", help="Validate only, do not send the order")
    trade.add_argument("-y", "--yes", action="store_true", help="Skip the confirmation prompt")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("market", parents=[trade], help="Place a MARKET order")

    limit = sub.add_parser("limit", parents=[trade], help="Place a LIMIT order")
    limit.add_argument("--price", required=True, help="Limit price (required for LIMIT)")
    limit.add_argument("--time-in-force", default="GTC", choices=["GTC", "IOC", "FOK", "GTX"])

    stop = sub.add_parser("stop-limit", parents=[trade], help="Place a STOP (stop-limit) order [bonus]")
    stop.add_argument("--price", required=True, help="Limit price used once the stop triggers")
    stop.add_argument("--stop-price", required=True, help="Trigger price")
    stop.add_argument("--time-in-force", default="GTC", choices=["GTC", "IOC", "FOK", "GTX"])

    sub.add_parser("balance", parents=[common], help="Show testnet wallet balances")

    price_cmd = sub.add_parser("price", parents=[common], help="Show the latest price for a symbol")
    price_cmd.add_argument("--symbol", required=True)

    open_cmd = sub.add_parser("open-orders", parents=[common], help="List open orders")
    open_cmd.add_argument("--symbol", help="Optional symbol filter")

    cancel = sub.add_parser("cancel", parents=[common], help="Cancel an open order")
    cancel.add_argument("--symbol", required=True)
    cancel.add_argument("--order-id", type=int, required=True)

    sub.add_parser("interactive", parents=[common], help="Guided menu mode [bonus]")

    return parser


def main(argv: Optional[list] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    log_path = setup_logging(
        log_file=args.log_file,
        console_level=logging.DEBUG if args.verbose else logging.WARNING,
    )
    logger.info("=== command=%s args=%s ===", args.command, {
        k: v for k, v in vars(args).items() if k not in ("api_key", "api_secret")
    })

    try:
        if args.command == "market":
            return handle_order(args, "MARKET")
        if args.command == "limit":
            return handle_order(args, "LIMIT")
        if args.command == "stop-limit":
            return handle_order(args, "STOP")
        if args.command == "balance":
            return handle_balance(args)
        if args.command == "price":
            return handle_price(args)
        if args.command == "open-orders":
            return handle_open_orders(args)
        if args.command == "cancel":
            return handle_cancel(args)
        if args.command == "interactive":
            return handle_interactive(args)
        parser.error(f"Unknown command {args.command}")

    except ValidationError as exc:
        logger.error("Validation error: %s", exc)
        return fail(f"Invalid input - {exc}", 2)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return fail(str(exc), 3)
    except BinanceAPIError as exc:
        logger.error("Binance rejected the request: %s", exc)
        return fail(f"Binance rejected the request - {exc.message} (code {exc.code})", 4)
    except NetworkError as exc:
        logger.error("Network error: %s", exc)
        return fail(f"Network problem - {exc}", 5)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 130
    except TradingBotError as exc:
        logger.exception("Unhandled bot error")
        return fail(str(exc), 1)
    except Exception as exc:  # last-resort guard so users never see a traceback
        logger.exception("Unexpected error")
        return fail(f"Unexpected error - {exc}. See {log_path} for details.", 1)
    finally:
        logging.shutdown()


if __name__ == "__main__":
    sys.exit(main())
