# Binance Futures Testnet Trading Bot

A small, dependency-light Python application that places **MARKET**, **LIMIT** and
**STOP-LIMIT** orders on the Binance USDT-M Futures **Testnet**
(`https://testnet.binancefuture.com`), with layered validation, structured logging
and typed error handling.

Built with direct signed REST calls (`requests`) rather than `python-binance`, so the
signing scheme, retry policy and logging are all explicit and reviewable.

---

## Features

| Requirement | Where it lives |
|---|---|
| MARKET + LIMIT orders, BUY and SELL | `bot/orders.py` |
| CLI input + validation | `cli.py`, `bot/validators.py` |
| Client / API layer separated from command layer | `bot/client.py` vs `cli.py` |
| Request, response and error logging to file | `bot/logging_config.py` |
| Exception handling (input, API, network) | `bot/exceptions.py` |
| **Bonus:** third order type (Stop-Limit) | `stop-limit` command |
| **Bonus:** enhanced CLI UX (menus, prompts) | `interactive` command |

Additional touches:

- Validates against live `exchangeInfo` filters (`LOT_SIZE`, `PRICE_FILTER`,
  `MIN_NOTIONAL`) **before** sending, so bad orders fail locally with a clear message
  rather than as a cryptic Binance error code.
- Server-time synchronisation to avoid the common `-1021` timestamp rejection.
- Automatic retry with backoff on network failures and HTTP 5xx.
- API keys and request signatures are **redacted** in every log line.
- MARKET orders are re-queried once after submission so the printed output shows the
  real `executedQty` / `avgPrice` instead of the initial `NEW` acknowledgement.
- 15 offline unit tests that run without credentials or network access.

---

## Project structure

```
trading_bot/
├── bot/
│   ├── __init__.py          # package exports + credential loading
│   ├── client.py            # signed REST client (API layer)
│   ├── orders.py            # order building, placement, response normalisation
│   ├── validators.py        # input + exchange-filter validation
│   ├── logging_config.py    # rotating file logging setup
│   └── exceptions.py        # typed exception hierarchy
├── tests/
│   └── test_offline.py      # unit tests using a mocked client
├── logs/                    # log files land here
├── cli.py                   # CLI entry point (command layer)
├── requirements.txt
├── .env.example
└── README.md
```

---

## Setup

### 1. Get testnet credentials

1. Register at <https://testnet.binancefuture.com> and log in.
2. Scroll to the **API Key** panel at the bottom of the page.
3. Copy the API Key and API Secret. The testnet account is pre-funded with
   demo USDT — no real money is involved at any point.

### 2. Install

```bash
git clone <your-repo-url>
cd trading_bot

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

### 3. Configure credentials

```bash
cp .env.example .env
# then edit .env and paste your key/secret
```

`.env`:

```
BINANCE_API_KEY=your_testnet_api_key
BINANCE_API_SECRET=your_testnet_api_secret
BINANCE_BASE_URL=https://testnet.binancefuture.com
```

Environment variables and `--api-key` / `--api-secret` flags also work; the
precedence is **CLI flag → environment variable → `.env` file**.

---

## Usage

### Verify the connection first

```bash
python cli.py balance
python cli.py price --symbol BTCUSDT
```

### Market order

```bash
python cli.py market --symbol BTCUSDT --side BUY --quantity 0.002 --yes
```

```
----------------------------------------------------------
ORDER REQUEST
----------------------------------------------------------
  Symbol      : BTCUSDT
  Side        : BUY
  Type        : MARKET
  Quantity    : 0.002

----------------------------------------------------------
ORDER RESPONSE
----------------------------------------------------------
  Order ID        : 4088291733
  Symbol          : BTCUSDT
  Side            : BUY
  Type            : MARKET
  Status          : FILLED
  Original qty    : 0.002
  Executed qty    : 0.002
  Average price   : 95012.30

SUCCESS: order 4088291733 filled (0.002 @ avg 95012.30).
```

### Limit order

```bash
python cli.py limit --symbol BTCUSDT --side SELL --quantity 0.002 --price 99000 --yes
```

### Stop-limit order (bonus)

Triggers at `--stop-price`, then rests as a limit order at `--price`:

```bash
python cli.py stop-limit --symbol BTCUSDT --side SELL --quantity 0.002 \
    --stop-price 90000 --price 89900 --yes
```

### Interactive mode (bonus)

```bash
python cli.py interactive
```

A numbered menu prompts for each field, shows the live price before you commit,
prints a request summary and asks for confirmation before anything is sent.

### Other commands

```bash
python cli.py open-orders --symbol BTCUSDT
python cli.py cancel --symbol BTCUSDT --order-id 4088291733
python cli.py market --symbol BTCUSDT --side BUY --quantity 0.002 --dry-run
```

### Useful flags

| Flag | Effect |
|---|---|
| `--dry-run` | Run every validation, print the summary, send nothing |
| `-y, --yes` | Skip the interactive confirmation prompt |
| `-v, --verbose` | Mirror debug logs to the console |
| `--log-file NAME` | Write to `logs/NAME` instead of `logs/bot.log` |
| `--recv-window MS` | Binance `recvWindow`, default 5000 |
| `--time-in-force` | `GTC` (default), `IOC`, `FOK`, `GTX` |

---

## Logging

All logs go to `logs/bot.log` (rotating, 2 MB × 5 backups). The file captures every
request, response and error at DEBUG level; the console stays quiet at WARNING unless
`--verbose` is passed. API keys and HMAC signatures are replaced with
`***REDACTED***` before anything is written.

Sample:

```
2026-07-22 11:04:18 | INFO  | bot.client | REQUEST  POST /fapi/v1/order params={'symbol': 'BTCUSDT', 'side': 'BUY', 'type': 'MARKET', 'quantity': '0.002', 'timestamp': 1753182258412, 'recvWindow': 5000, 'signature': '***REDACTED***'}
2026-07-22 11:04:18 | INFO  | bot.client | RESPONSE POST /fapi/v1/order HTTP 200 body={'orderId': 4088291733, 'symbol': 'BTCUSDT', 'status': 'NEW', ...}
2026-07-22 11:04:19 | INFO  | bot.orders | Fill confirmed for order 4088291733: status=FILLED
```

To produce the two log files required by the task:

```bash
python cli.py market --symbol BTCUSDT --side BUY  --quantity 0.002 --yes --log-file market_order.log
python cli.py limit  --symbol BTCUSDT --side SELL --quantity 0.002 --price 99000 --yes --log-file limit_order.log
```

---

## Error handling

Every failure path exits with a readable message and a distinct exit code — no
tracebacks are ever shown to the user.

| Exit code | Cause | Example |
|---|---|---|
| 2 | Invalid input | quantity below `minQty`, price off the tick grid, missing `--price` on a LIMIT order |
| 3 | Configuration | API credentials not set |
| 4 | Binance API error | insufficient margin (`-2019`), invalid symbol (`-1121`) |
| 5 | Network | timeout or DNS failure after retries |
| 130 | Interrupted | Ctrl-C |

Example:

```
$ python cli.py limit --symbol BTCUSDT --side BUY --quantity 0.0025 --price 95000
FAILED: Invalid input - Quantity 0.0025 does not respect the exchange step size 0.001. Try 0.002.
```

---

## Tests

```bash
python -m unittest discover -s tests -v
```

15 tests covering validation rules, payload construction, the stop-limit alias and
the fill-polling path. They use a mocked client, so no credentials or network access
are required.

---

## Assumptions

1. **Testnet only.** The default base URL points at the testnet. Nothing in this
   project should be pointed at production without a proper risk review.
2. **One-way position mode.** `positionSide` is not sent, which assumes the account
   is in Binance's default one-way mode. Hedge mode would need that extra parameter.
3. **Stop-limit is implemented as Binance's `STOP` type** (`stopPrice` triggers,
   `price` becomes the resting limit). Futures has no native OCO, so OCO was not
   attempted.
4. **Leverage and margin type are not managed by the bot.** They are set in the
   testnet UI; the bot only places orders.
5. **`MIN_NOTIONAL` for market orders** is checked against the current ticker price,
   which is an approximation — the actual fill price may differ slightly.
6. **Decimal arithmetic throughout.** Prices and quantities are never converted to
   `float`, which avoids rounding drift when checking tick/step compliance.
7. **Fill polling is best-effort.** If the follow-up query fails, the original
   acknowledgement is still printed and the order is unaffected.
8. **No persistence.** There is no order database; the log file is the audit trail.
#   t r a d i n g _ b o t  
 #   t r a d i n g _ b o t  
 