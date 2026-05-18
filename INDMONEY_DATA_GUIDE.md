# IND Money / INDstocks Data Guide

A deep-dive reference for extracting, persisting, and analyzing your personal investing data from the IND Money / INDstocks ecosystem in this project. The companion Claude Code skill at `.claude/skills/indmoney-portfolio/SKILL.md` operationalizes the workflows below.

> **Scope.** This project is read-only and analytics-focused. Order placement endpoints (`POST /order`, modify, cancel, smart/GTT) exist in the INDstocks API but are deliberately not wired in here. If you want trading automation, build a separate, narrowly-permissioned tool — don't extend this one.

---

## Table of Contents

1. [Overview — Two APIs in Play](#1-overview--two-apis-in-play)
2. [Account Prerequisites](#2-account-prerequisites)
3. [Authentication & Token Lifecycle](#3-authentication--token-lifecycle)
3b. [INDmoney Web API (apixt-*)](#3b-indmoney-web-api-apixt-)
4. [Endpoint Catalog — INDstocks API](#4-endpoint-catalog--indstocks-api)
4b. [Endpoint Catalog — INDmoney Web API](#4b-endpoint-catalog--indmoney-web-api)
5. [Data Persistence Model](#5-data-persistence-model)
6. [Tax Computation Methodology](#6-tax-computation-methodology)
7. [US Stocks Workflow](#7-us-stocks-workflow)
8. [Dividends](#8-dividends)
9. [Gotchas](#9-gotchas)
10. [Operational Runbook](#10-operational-runbook)
11. [Glossary & References](#11-glossary--references)
12. [Dead Paths — Do Not Re-Probe](#12-dead-paths--do-not-re-probe)

---

## 1. Overview — Two APIs in Play

This project talks to **two distinct API surfaces**. Use the right one for the right question. They use **different tokens**.

| Surface | Host(s) | Token env var | What it gives you |
|---|---|---|---|
| **INDmoney Web API** (reverse-engineered) | `apixt-in.indmoney.com`, `apixt-iw.indmoney.com`, `apixt-fz.indmoney.com` | `INDMONEY_WEB_TOKEN` | **Lifetime** trade & wallet history, broker-computed P&L per FY × segment (delivery / intraday / F&O) with full charge breakdown, full KYC profile |
| **INDstocks API** (public developer) | `api.indstocks.com` (docs: https://api-docs.indstocks.com) | `INDSTOCKS_ACCESS_TOKEN` | Live profile / funds / holdings / positions / today's orders & trades, market quotes (full / LTP / depth), instrument master CSVs |

**The Web API is the primary path** — it answers nearly every analytical question (total profit, deposits, P&L by FY, charges paid). The INDstocks API is the **complement** for live/today data (current quotes, instrument master, today's order/trade book).

The Web API was discovered and wired in this project by inspecting the SPA's JS bundles. It's not publicly documented by INDmoney. The endpoints we use are stable as of 2026-05; if INDmoney changes their backend layout, the relevant calls in `scripts/lib/web_client.py` will need updating.

### What the COMBINED surface exposes (this project uses)

- Lifetime wallet ledger (every deposit / withdrawal / payout / trade cash impact) — Web API
- Realized P&L per FY × segment, with full charge breakdown — Web API
- Full KYC profile (PAN, address, segments enabled) — Web API
- Live demat holdings, positions, funds — INDstocks API
- Live market quotes (OHLC + 5-level depth) — INDstocks API
- Instrument master (NSE/BSE equity + F&O CSVs) — INDstocks API
- Today's order book & trade book — INDstocks API

### What's still NOT available and how we handle it

| Missing | How this project handles it |
|---|---|
| US stocks holdings & trades | Manual CSV import (`data/us_imports/`). Web API has `/us-stocks-ext/*` paths but they return 404 with current token — likely needs a different token scope. |
| Historical OHLCV bars | INDstocks `/market/historical/*` returns `candles: null` on this account tier (entitlement gap). |
| Dividends as a structured stream | The wallet ledger likely captures dividend credits as a `txn_type` — see § 8 for verification approach. |
| Mutual funds / FDs / NPS / crypto views | Out of scope. The wealth-app has these via paths under `apixt-iw/mf-ext`, `apixt-fz/fd-ext` etc., but we haven't cracked them. |
| Per-trade lot-matched P&L | Web API gives aggregate per-FY × segment; per-stock requires matching buy/sell pairs in the wallet ledger. The Excel report has a "Per-Stock Delivery" sheet that does this approximately. |

The mental model: **the wealth API has the history; the INDstocks API has the live state.** Pull both into `data/raw/<ts>/` as JSON for the audit trail — `data/raw/` is the canonical record once snapshotted.

---

## 2. Account Prerequisites

Before any of this works, the INDstocks account must be:

1. **KYC-completed** — PAN, Aadhaar, bank linkage, e-sign.
2. **F&O-onboarded** — SEBI requires explicit opt-in for derivatives. Required even if you only ever trade equity, because the API surface treats segments uniformly.
3. **API-enabled** — visit https://www.indstocks.com/app/api-trading, accept terms.
4. **Static IP whitelisted** — production API access enforces an IP allowlist. Add the IP you'll call the API from (your home/office/VPS public IP). Without this, requests fail with 401/403 even with a valid token.

If your IP is dynamic (most home ISPs in India are), you have three realistic options:
- Use a small cloud VM with an Elastic IP (AWS / DigitalOcean) and run snapshots from there on a schedule.
- Use a VPN with a static egress IP.
- Manually update the whitelist when your IP rotates (annoying, but free).

---

## 3. Authentication & Token Lifecycle

### How tokens work

- **Source:** https://www.indstocks.com/app/api-trading → "Access Tokens" → Generate.
- **Header format:** `Authorization: <token>` — the raw token value, **without** the `Bearer ` prefix that most REST APIs require.
- **Lifetime:** 24 hours from generation. After expiry, all calls return HTTP 401.
- **No refresh endpoint** — you regenerate manually each time.

### Where the token lives in this project

The token is stored in `.env` at the project root, which is gitignored:

```
INDSTOCKS_ACCESS_TOKEN=<paste-here>
# INDSTOCKS_BASE_URL=https://api.indstocks.com   # optional override
INDSTOCKS_DEBUG=0                                # 1 to log every HTTP call to stdout
```

`scripts/lib/client.py` loads `.env` via `python-dotenv` on import. The token is never printed, logged, or echoed in CSV output.

### Daily ritual

1. Generate a fresh token in the INDstocks web UI.
2. Replace the value in `.env`.
3. Run `python scripts/fetch_profile.py` as a single-call smoke test — if you get a JSON profile back, auth works.
4. Proceed with `fetch_all.py` or whatever else you need.

If the same IP/account hammers token generation, INDstocks may rate-limit your account. Once a day is fine.

### When auth fails

| Symptom | Likely cause | Fix |
|---|---|---|
| HTTP 401 with valid-looking token | Token > 24h old | Regenerate, update `.env` |
| HTTP 401 immediately after generation | Token typo / extra whitespace | Re-copy carefully — no quotes |
| HTTP 403 on every endpoint | IP not in whitelist | Add current public IP at the dashboard |
| Endpoint-specific 403 | F&O not onboarded (for `/trade-book?segment=derivative` etc.) | Complete F&O onboarding |

---

## 3b. INDmoney Web API (apixt-*)

The wealth-app uses a **separate authentication realm** from the INDstocks dev API. Same HTTP `Authorization` header name, but a different JWT issued by the indmoney.com web login flow. This is the primary path in this project.

### How the token works

- **Source:** browser-extracted from a logged-in `https://www.indstocks.com` session.
- **Header format:** `Authorization: Bearer <jwt>` — **WITH the `Bearer ` prefix** (unlike INDstocks which takes the raw value).
- **Lifetime:** ~9 hours (the JWT has `exp` ≈ 9h after `iat`). After expiry, all calls return 400 `Invalid/Expired auth token` or 401.
- **Required headers** (verified):
  - `Origin: https://www.indstocks.com` — CORS will block other origins (including `indmoney.com`).
  - `Referer: https://www.indstocks.com/`
  - `platform: web` — Kong rejects some endpoints without this.
  - Realistic browser User-Agent — Cloudflare/CF challenges minimal-fingerprint requests.
- **No refresh endpoint** — you re-extract from the browser each time.

### Extraction (every ~9h)

1. Open https://www.indstocks.com in a browser (logged in).
2. F12 → Network tab → in the filter box, type `apixt`.
3. Refresh, or navigate Portfolio / P&L / Wallet so XHRs fire.
4. Click any request → Request Headers → copy the `Authorization:` value (the long JWT, with or without the `Bearer ` prefix — the client tolerates both).
5. Paste into `.env` as `INDMONEY_WEB_TOKEN=...`.

### Hosts and what they serve

| Host | Service prefixes seen | Notable verified paths |
|---|---|---|
| `apixt-iw.indmoney.com` | `profilex-public`, `payments`, `core`, `goal`, `indshield`, `mf-ext`, `wright`, `track`, `octopus`, `acc-aggregator` | `GET /profilex-public/api/v3/userprofile/profile/` |
| `apixt-in.indmoney.com` | `indian-stock-broker`, `vyapar-backoffice`, `ind-nexa`, `vyapar`, `isb-bg` | `GET /vyapar-backoffice/pnl/data`, `GET /vyapar-backoffice/wallet/transactions` |
| `apixt-fz.indmoney.com` | `us-stocks-ext`, `us-trading`, `us-stock-broker`, `ind-filer`, `fd-ext`, `insurance-ext` | `GET /ind-filer/public/api/v1/dweb/tax-report` exists but token scope unverified |

### When Web API auth fails

| Symptom | Likely cause | Fix |
|---|---|---|
| HTTP 400 `Invalid/Expired auth token` | Token > 9h old | Re-extract from browser, update `.env` |
| HTTP 400 `Missing Auth Token` | Header not sent (forgot the `Bearer ` prefix on some clients) | The `INDmoneyWebClient` in `scripts/lib/web_client.py` handles this — use it instead of raw `requests` |
| HTTP 401 / CORS reject | Wrong Origin | Must be `https://www.indstocks.com`, NOT `indmoney.com` |
| HTTP 502 with HTML body | Kong has no route for the path (likely a guessed wrong endpoint) | Check § 12 dead paths; if not listed, the path probably doesn't exist |

### Web API is NOT a public surface

The web API is reverse-engineered from the SPA. INDmoney does not document or support it for third-party use. Use it only for **your own account** and treat it as best-effort — paths could change without notice. The `scripts/lib/web_client.py` wrapper isolates this fragility to one file.

---

## 4. Endpoint Catalog — INDstocks API

Base URL: `https://api.indstocks.com`. All endpoints return JSON. All examples assume `Authorization: <token>` and `Accept: application/json`.

Response shapes below are based on documented examples. Real responses may include additional fields — `scripts/lib/persist.py` saves the raw JSON verbatim, so you never lose information even if our flatteners ignore a field.

### 4.1 `GET /user/profile`

User identity, account number, available funds, margin utilization.

```
GET /user/profile
-> 200 OK
{
  "data": {
    "user_id": "...",
    "name": "...",
    "email": "...",
    "phone": "...",
    "pan": "...",
    "demat_account": "...",
    "funds": { "available_cash": 12345.67, "used_margin": 2345.67, ... },
    "segments_enabled": ["equity", "derivative", "commodity"]
  }
}
```

We use this only as a connectivity smoke test and to capture funds over time.

### 4.2 `GET /portfolio/holdings`

Current demat equity holdings (T+1 settled).

Key fields per row: `security_id`, `trading_symbol`, `exchange` (NSE|BSE), `isin`, `quantity`, `avg_price`, `ltp`, `close_price`, `market_value`, `pnl_absolute`, `pnl_percent`.

This is the foundation of the unified portfolio view. The unified merger in `scripts/unified_portfolio.py` reads the most recent snapshot's `holdings.json`.

### 4.3 `GET /portfolio/positions`

Open positions across segments — distinct from holdings (which is T+1-settled demat stock). Includes intraday equity, F&O legs, and margin positions.

Query params (both optional):
- `segment=equity` or `segment=derivative`
- `product=cnc` or `product=intraday` or `product=margin`

### 4.4 `GET /order-book`

All orders placed today, with current status:

`QUEUED`, `PENDING`, `PROCESSING`, `SUCCESS`, `CANCELLED`, `PARTIALLY_FILLED`, `EXPIRED`, `REJECTED`.

This is a *today-only* feed — yesterday's orders won't be here. The trade ledger is the historical record, this is the live status board.

### 4.5 `GET /order?order_id=<id>`

Single-order detail. Useful when reconciling a trade in the ledger that's missing fields — pull the order to backfill.

### 4.6 `GET /trade-book`

Executed trades. **Requires a `segment` query parameter** — without it the response may be empty or 400.

```
GET /trade-book?segment=equity
GET /trade-book?segment=derivative
```

`scripts/fetch_trade_book.py` loops both. Each row typically has: `order_id`, `trade_id`, `exchange_order_id`, `exchange_trade_id`, `trading_symbol`, `isin`, `txn_type` (BUY|SELL), `exchange`, `segment`, `product`, `filled_qty`, `avg_price` (or `trade_price`), `trade_date`/`exchange_time`.

The exact field names can drift across API revisions — `scripts/lib/tax_fifo.py` aliases the common variants, but if you see "no realized lots" output unexpectedly, dump one row of `data/trades/trades.parquet` in pandas and verify the columns match the alias list.

### 4.7 `GET /trades/{order_id}`

All fills for a specific order. A market order that hits depth from multiple counterparties produces multiple fills — this endpoint enumerates them. The trade book aggregates per-order; this endpoint is per-fill.

### 4.8 Market Quotes

| Mode | Path | Use when |
|---|---|---|
| Full | `GET /market/quotes/full?scrip-codes=NSE_3045,BSE_500325` | You want OHLC + day change + volume + 5-level depth + circuit limits |
| LTP | `GET /market/quotes/ltp?scrip-codes=...` | You just need the last traded price (lightweight) |
| Depth | `GET /market/quotes/mkt?scrip-codes=...` | You want the 5-level bid/ask book |

Scrip codes follow the pattern `<EXCHANGE>_<NUMERIC_TOKEN>`, e.g. `NSE_3045` for Reliance Industries. Numeric tokens are exchange-specific; find them in the holdings response (`security_id` column) or in a downloaded instrument master.

Up to 1000 scrips per request. We don't currently batch beyond what the user passes on the CLI.

### 4.9 Historical OHLCV

```
GET /market/historical/{interval}?scrip-code=NSE_3045&from=<ms>&to=<ms>
```

Supported `interval` values: `1s`, `5s`, `15s`, `1m`, `5m`, `15m`, `30m`, `1h`, `4h`, `1d`, `1w`, `1mo`.

`from` and `to` are Unix epoch **milliseconds in IST**.

Lookback ceilings (per docs):
- Sub-minute (1s/5s/15s): max 1 day
- Minute bars (1m..30m): max 7 days
- Hourly (1h, 4h): max 14 days
- Daily / weekly / monthly: max ~1 year

Response is typically an array of `[ts_ms, open, high, low, close, volume]` tuples.

**This is why backfilling is non-optional.** Anything older than ~1 year for daily bars is unreachable from the API. Once you've fetched it, the JSON sits forever under `data/raw/<ts>/historical_<scrip>_<interval>.json`.

### 4.10 WebSocket: real-time order updates

`wss://ws-order-updates.indstocks.com/api/v1/ws/trades` — pushes order placement, execution, cancellation events in real time. Useful for an algo system; this project doesn't use it because we snapshot, not stream. If you ever want it, build a separate consumer that writes to a parquet append log, then merge into the ledger.

### 4.11 Rate limits

- 10 orders / second (we don't place orders)
- 100 requests / second for market data
- 100 symbol subscriptions per WebSocket connection

`scripts/lib/client.py` uses a token bucket capped at 10 req/s — well below the ceiling, friendly to the API, and effectively unobservable for snapshot workloads.

---

## 5. Data Persistence Model

Three distinct storage layers, each with a different role:

```
data/
├── raw/                            # Lossless API snapshots, never deleted
│   ├── 2026-05-17T0930Z/
│   │   ├── profile.json
│   │   ├── holdings.json
│   │   ├── positions.json
│   │   ├── order_book.json
│   │   ├── trade_book_equity.json
│   │   ├── trade_book_derivative.json
│   │   └── historical_NSE_3045_1d.json
│   ├── 2026-05-18T0930Z/
│   │   └── ...
│   └── api.log
├── trades/
│   └── trades.parquet              # Append-only canonical ledger, deduped
├── us_imports/
│   ├── holdings_20260517.csv
│   ├── trades_20260517.csv
│   └── _clean/                     # Validated copies, used by mergers
└── dividends.csv                   # Manual log
```

### Why three layers?

1. **`data/raw/` is the immutable audit trail.** If the API later changes a field name or removes data, you still have the original payload. Every fetcher writes its JSON before any normalization happens.
2. **`data/trades/trades.parquet` is the derived, queryable ledger.** It's deduped on `order_id` + `trade_id`, append-only, and is the only input the tax computation reads. This decouples tax math from API quirks.
3. **`data/us_imports/` is the manual sidecar** for US data the API doesn't cover, plus dividends, plus anything else you import.

### `reports/`

`reports/` is *derived output*. Anything in there should be regeneratable from `data/`. Treat reports as ephemeral; if a report is wrong, fix the script and rerun rather than editing the CSV.

```
reports/
├── portfolio_summary.csv     # Unified IN+US view (unified_portfolio.py)
├── tax_fy_2024_25.csv        # Per-FY realized lots (compute_tax.py)
└── pnl_realized.csv          # Aggregate realized P&L across FYs
```

### A note on parquet vs CSV

The trade ledger uses parquet (via `pyarrow`) because:
- Preserves dtypes (dates, decimals) across read/write cycles.
- ~10x smaller than CSV on this kind of data.
- Pandas-native.

Reports stay as CSV because the user opens them in Excel / Numbers / Google Sheets, and CSV survives untouched.

---

## 6. Tax Computation Methodology

### Indian capital-gains tax rules used

Listed equity (and equity-oriented mutual funds) on a recognized stock exchange with STT paid:

| Holding period | Classification | Section | Rate (informational only) |
|---|---|---|---|
| ≥ 12 months | LTCG | 112A | 10% on gains > ₹1 lakh per FY (pre-Budget-2024) / 12.5% (post-Budget-2024 for transfers on or after 23-Jul-2024) |
| < 12 months | STCG | 111A | 15% (pre-Budget-2024) / 20% (post-Budget-2024 for transfers on or after 23-Jul-2024) |

> **Disclaimer.** Tax rates and rules change. We surface realized gains, not liability. Always cross-check with a CA before filing. The script applies the ₹1L LTCG exemption per FY (Section 112A) but does NOT apply slab/regime tax rates.

### FIFO matching algorithm

Implemented in `scripts/lib/tax_fifo.py`:

1. Sort trades chronologically.
2. Filter to equity segment (F&O is reported separately as business income — not FIFO-matched).
3. For each ISIN, maintain a deque of open BUY lots `(qty, price, trade_date)`.
4. On a SELL:
   - Pop from the front of the deque, oldest-first.
   - Match `min(lot.qty, remaining_sell_qty)`.
   - Compute holding period = `sell_date - lot.trade_date` in days.
   - Classify LTCG if ≥ 365 days, else STCG.
   - Emit a realized lot record: `(isin, symbol, buy_date, sell_date, qty, buy_cost, sell_proceeds, holding_days, gain_type, realized_gain, fy)`.
   - Decrement lot, repeat until SELL is fully matched.
5. After all trades processed, aggregate by gain type. Apply ₹1L LTCG exemption to the LTCG total per FY.

### What's NOT modeled

| Edge case | Why not | Workaround |
|---|---|---|
| Stock splits | API has no corporate-action feed | If a holding split during the holding window, manually adjust the buy qty/price in the ledger before running tax |
| Bonus issues | Same as above | Same as above; bonus shares get cost basis = 0 per Indian tax law |
| Buybacks | Same as above | Buyback proceeds are exempt under Section 10(34A) for the seller; manually remove the sell row |
| Pre-2018 grandfathering (112A) | Most users won't have pre-2018 holdings | If you do, override `buy_price` to the higher of actual cost or 31-Jan-2018 FMV |
| F&O classification | Treated as business income, not capital gains | Reported as a separate `fno_pnl` aggregate; consult a CA for ITR-3 |
| Intraday equity | Speculative business income | Same treatment as F&O in our output — separate aggregate |
| Off-market transfers (gifts) | No API surface | Manual ledger edit |

### CLI

```bash
python scripts/compute_tax.py --fy 2024-25
python scripts/compute_tax.py                # all FYs
```

Outputs:
- `reports/tax_fy_<label>.csv` — every realized lot.
- Stdout — summary: STCG total, LTCG gross, LTCG exemption applied, LTCG taxable, F&O aggregate.

### Worked example

Trade ledger:
```
2023-08-10  BUY  RELIANCE  10 @ 2400
2024-01-05  BUY  RELIANCE  10 @ 2500
2024-09-15  SELL RELIANCE  15 @ 2800
```

FIFO matches:
- 10 shares from the 2023-08-10 lot @ 2400, sold 2024-09-15 → holding = 402 days → LTCG → gain = (2800-2400)*10 = 4000
- 5 shares from the 2024-01-05 lot @ 2500, sold 2024-09-15 → holding = 254 days → STCG → gain = (2800-2500)*5 = 1500

Reported under FY 2024-25: LTCG gross = 4000 (below ₹1L exemption → taxable 0), STCG = 1500.

---

## 7. US Stocks Workflow

The INDstocks public API does **not** expose US stocks. INDmoney's US-stocks feature (9,000+ US stocks, fractional shares, IFSCA-regulated GAP) is app-only at the API level. So this project ingests US data via manual CSV export.

### Export from the INDmoney app

In the INDmoney app:
1. Profile → Reports (or Statements).
2. Pick "US Stocks" → "Holdings" or "Trades".
3. Date range → export as CSV → email or share to your computer.
4. Save into `data/us_imports/`.

### Expected file names

- `holdings_YYYYMMDD.csv` — point-in-time holdings on that date.
- `trades_YYYYMMDD.csv` — trades up to and including that date.

### Required columns

#### `holdings_*.csv`

| Column | Type | Notes |
|---|---|---|
| `ticker` | string | e.g. `AAPL`, `NVDA` |
| `name` | string | Company name |
| `quantity` | decimal | Fractional shares allowed |
| `avg_cost_usd` | decimal | Cost basis per share in USD |
| `current_price_usd` | decimal | LTP in USD on export date |
| `fx_inr_per_usd` | decimal | ₹/$ on export date — needed for INR view |
| `market_value_usd` | decimal | qty × current_price_usd |
| `unrealized_pnl_usd` | decimal | (current_price - avg_cost) × qty |

#### `trades_*.csv`

| Column | Type | Notes |
|---|---|---|
| `ticker` | string | |
| `trade_date` | ISO date | e.g. `2025-09-15` |
| `side` | string | `BUY` or `SELL` |
| `quantity` | decimal | |
| `price_usd` | decimal | |
| `fx_inr_per_usd` | decimal | FX on trade date — locks the INR cost basis |
| `fees_usd` | decimal | LRS fees, brokerage, etc. |

### Header normalization

INDmoney's export headers may differ from the above. The importer in `scripts/import_us_csv.py` requires the canonical names — if your export has e.g. `Avg Cost ($)` instead of `avg_cost_usd`, rename the headers in the CSV (or write a small mapper) before running the importer.

### FX handling

US stock value in INR requires an FX rate. We use the rate **at the time of export** for holdings and **at the time of trade** for trades. This is:
- Correct for current portfolio valuation (mark-to-INR at the export FX).
- Approximately correct for trade-level INR cost basis under LRS rules.

For tax-grade FX (RBI reference rate on settlement date for LRS reporting), maintain a separate FX log — out of scope for this project.

### US capital gains tax

US stocks are classified differently for Indian tax:
- **Listed on a recognized US exchange, held > 24 months:** LTCG @ 20% with indexation (pre-Budget-2024) / 12.5% without indexation (post-Budget-2024).
- **Held ≤ 24 months:** STCG taxed at slab rate.

The current `compute_tax.py` only handles Indian listed equity. To extend for US:
1. Adapt `tax_fifo.py` to take a `holding_period_threshold_days` parameter (730 for US vs 365 for IN).
2. Drop the ₹1L Section 112A exemption (it's IN-listed-only).
3. Apply DTAA credit logic for any US withholding (15% on dividends typically) — out of scope.

This is a known unfinished area; the skill's tax workflow currently runs on Indian trades only.

---

## 7a. Funds Ledger & Consolidated Trade History

The INDstocks API has **no funds-movement endpoint** — `/user/profile` exposes the *current* available cash, but not the history of deposits and withdrawals into the trading wallet. So this project keeps a manual ledger at `data/funds_ledger.csv` (schema: `date,type,amount,mode,note`; `type` ∈ {DEPOSIT, WITHDRAWAL}).

**Logging movements**

Use the helper CLI instead of editing the CSV by hand:

```
python scripts/log_funds.py                                            # interactive
python scripts/log_funds.py deposit 25000 --date 2026-05-17 --mode UPI --note "salary"
python scripts/log_funds.py withdrawal 10000 --date 2026-05-15 --mode NEFT
```

Each invocation appends one row. If you missed past movements, backfill from your bank statement.

**Building the consolidated view**

```
python scripts/build_trade_history.py [--starting-balance 50000] [--fy 2024-25]
```

Outputs `reports/trade_history.xlsx` with two sheets:

| Sheet | What it contains |
|---|---|
| Trade History | Chronological event log. Every BUY, SELL, DEPOSIT, WITHDRAWAL on its own row, with running Wallet Balance, cumulative Money Added, cumulative Money Withdrawn, per-event Realized P&L (FIFO) and cumulative Realized P&L. Green/red conditional formatting on P&L and Cash Impact columns. |
| Summary | Starting balance, totals, computed wallet balance vs API-reported cash from the latest profile snapshot, and a Reconciliation Diff row. Trades/Deposits/Withdrawals counts. |

**Reconciliation against the INDmoney app**

If "Computed Wallet Balance" differs from "API-reported Cash", the gap is almost always one of:

1. A deposit or withdrawal that wasn't logged → fix with `log_funds.py`.
2. Brokerage / charges not captured in the trade row (the trade book sometimes omits the `brokerage` field) → manually adjust the trade row in the ledger or accept the ~Rs 5/trade gap.
3. Dividends credited to the wallet but not logged → add a deposit row with note "DIVIDEND <symbol>" until the dividend sheet is wired into this view.
4. Pending settlements (T+1 / T+2 for equity, T+0 for some segments) → the API cash reflects settled balance; running our ledger is trade-date based, so a small short-term diff is expected.

**Why "Money Added" and "Money Withdrawn" are separate from Wallet Balance**

The wallet balance reflects everything (deposits − withdrawals + sells − buys − fees + realized P&L). The Money Added / Withdrawn columns are cumulative *cash-in-from-outside-the-broker* and *cash-out-to-bank* — i.e. how much real-world money you've moved into the trading account vs taken out. The difference between (Money Added − Money Withdrawn) and Wallet Balance is your unrealized + realized P&L still sitting in the account.

---

## 8. Dividends

There is no INDstocks API endpoint for dividend history. The official source of truth is your CDSL/NSDL consolidated account statement (CAS) sent monthly by email.

### Manual log: `data/dividends.csv`

| Column | Type | Notes |
|---|---|---|
| `ex_date` | ISO date | Record date for entitlement |
| `pay_date` | ISO date | Date credited to bank |
| `isin` | string | |
| `symbol` | string | |
| `dividend_per_share` | decimal | INR for IN, USD for US |
| `qty_held` | decimal | Holdings on the ex-date |
| `gross_amount` | decimal | qty × dps |
| `tds` | decimal | TDS u/s 194 — 10% above ₹5000 (FY24-25) for residents |
| `net_amount` | decimal | gross − tds |
| `fy` | string | e.g. `2024-25` |
| `region` | string | `IN` or `US` |

### Tax treatment

- **Indian dividends:** Taxable at slab rate post-FY20 (DDT was abolished). TDS is credit-claimable.
- **US dividends:** 25% US withholding by default; reduced to **25%** under the India-US DTAA (specifically Article 10(2)(b)). Claim Foreign Tax Credit in your ITR. Wait — that's actually retained at 25% by US brokers for Indians; the credit goes in Schedule TR / FSI.

(Tax treatment paragraphs above are informational only — consult a CA.)

---

## 9. Gotchas

A non-exhaustive list of things that have bitten people building against this API:

1. **Token expiry is 24 hours, no refresh.** Build refresh into your daily ritual, not into a long-running daemon.
2. **Authorization header is the raw token,** not `Bearer <token>`. Don't follow OAuth muscle memory.
3. **Static IP whitelist is enforced for production.** First-time setups commonly get 401/403 because the IP wasn't added.
4. **`/trade-book` requires `segment`.** Without it, the response can be empty or 400 depending on the API version.
5. **Order book is today-only.** Don't expect yesterday's orders to appear here — they live in the trade ledger if executed.
6. **Holdings are T+1 settled.** A trade executed today won't appear in `/portfolio/holdings` until tomorrow. It WILL appear in `/trade-book` and `/portfolio/positions` immediately.
7. **Historical lookback ceilings are hard caps.** Asking for 2 years of daily bars returns 1 year and may not flag the truncation explicitly. The project's solution: backfill quarterly, retain locally.
8. **Field name drift across API revisions.** INDstocks has tweaked field names over time. The tax module aliases common variants; if it breaks, check `data/trades/trades.parquet` columns vs the alias map in `scripts/lib/tax_fifo.py`.
9. **Corporate actions silently break FIFO.** A 2:1 split makes your old qty look halved without any corresponding event in the trade book. Manually reconcile.
10. **Weekends and holidays return empty / stale data** for some market endpoints. Don't assume an empty response means "no data" — could just be a closed market.
11. **F&O P&L is business income.** Reporting it as capital gains in ITR-2 is incorrect. ITR-3 with a CA.
12. **WebSocket subscriptions cap at 100 symbols per connection.** If you want more, multiplex across connections.
13. **The `.env` file is gitignored.** Don't commit it. Don't paste your token into chat, screenshots, issues, or commit messages.
14. **API support is `api-support@indstocks.com`.** They respond on business days. Document everything (request, response, timestamp, IP) before mailing.

---

## 10. Operational Runbook

### Daily (when actively trading)

```
python scripts/fetch_all.py
```

Reviews: stdout summary, recent snapshot folder, ledger row count delta.

### Weekly

- `python scripts/fetch_all.py`
- `python scripts/compute_tax.py --fy <current-fy>` — sanity-check running gains.
- Skim `data/raw/api.log` for any 4xx/5xx anomalies.

### Monthly

- Backfill historical bars for any new positions: `python scripts/fetch_historical.py <scrip> --interval 1d --days 365`.
- If you have US activity that month, export from INDmoney app and `python scripts/import_us_csv.py`.
- Update `data/dividends.csv` from your CAS statement.

### Quarterly

- Full historical backfill for all held symbols (insulates you against the 1-year API ceiling).
- Archive `data/raw/` to cold storage if it's getting large (each snapshot is small, but they accumulate).

### Yearly (post-March 31)

1. Final `fetch_all.py` for the FY.
2. `python scripts/compute_tax.py --fy YYYY-YY` — generate the FY tax report.
3. Manually reconcile against your CDSL/NSDL CAS for the same FY.
4. Manually adjust for any corporate actions, buybacks, off-market transfers.
5. Export the cleaned `reports/tax_fy_*.csv` for your CA.
6. `python scripts/unified_portfolio.py` after dropping a year-end US holdings CSV — snapshot of net worth for personal records.

### If your token leaks

1. Immediately go to https://www.indstocks.com/app/api-trading → revoke the active token.
2. Generate a new one.
3. Update `.env`.
4. Audit `data/raw/api.log` for any requests you don't recognize (the log captures method, path, params, status — not the token).
5. If you suspect actual abuse, email `api-support@indstocks.com` and consider rotating your account password & 2FA.

### Wipe and re-snapshot

If you want to start over (e.g. you suspect ledger corruption):

```powershell
Remove-Item -Recurse -Force data\trades
Remove-Item -Recurse -Force data\raw
python scripts/fetch_all.py
```

You'll lose historical trade-book entries beyond what the API still returns. The API's trade-book lookback is finite — start fresh only if you have a backup.

---

## 11. Glossary & References

### Glossary

- **Demat:** Dematerialised securities account, held with CDSL or NSDL.
- **ISIN:** International Securities Identification Number — the canonical 12-character security identifier.
- **STT:** Securities Transaction Tax — levied on equity trades on Indian exchanges; required for Section 111A/112A treatment.
- **STCG:** Short-Term Capital Gains.
- **LTCG:** Long-Term Capital Gains.
- **FY:** Indian Financial Year, April 1 – March 31. FY 2024-25 means 2024-04-01 to 2025-03-31.
- **CNC:** Cash-and-carry. Delivery-based equity buy/sell (no leverage).
- **MIS / Intraday:** Intraday squared-off equity positions.
- **F&O:** Futures and Options.
- **GTT:** Good Till Triggered — conditional/smart orders.
- **LRS:** Liberalised Remittance Scheme — RBI framework for Indian residents to send up to USD 250k/year abroad (used for US stocks).
- **CAS:** Consolidated Account Statement — monthly statement from CDSL/NSDL listing all securities and corporate actions.
- **DTAA:** Double Taxation Avoidance Agreement — between India and the source country, e.g. US.
- **FTC:** Foreign Tax Credit — credit in Indian ITR for tax withheld abroad.

### References

Primary:
- INDstocks Trading API docs: https://api-docs.indstocks.com/
- INDstocks API trading product page: https://www.indstocks.com/features/api-trading
- INDmoney web trading platform: https://www.indmoney.com/features/web-trading-platform
- INDmoney US stocks: https://www.indmoney.com/us-stocks

Endpoint sections (within api-docs.indstocks.com):
- Getting Started: https://api-docs.indstocks.com/getting-started/
- Portfolio & Funds: https://api-docs.indstocks.com/portfolio_funds/
- Order Management (normal orders): https://api-docs.indstocks.com/normal_orders/
- Market Quotes: https://api-docs.indstocks.com/MarketQuote/
- Historical Data: https://api-docs.indstocks.com/historicalData/
- FAQ: https://api-docs.indstocks.com/faq/

Tax references (Government of India):
- Income Tax Act §111A (STCG on listed equity)
- Income Tax Act §112A (LTCG on listed equity with STT, ₹1L exemption)
- CBDT circulars and Finance Act updates for current-FY rate changes

Community:
- OpenAlgo broker connector docs (INDmoney): https://docs.openalgo.in/connect-brokers/brokers/indmoney
- `india-stocks-api` (archived, but useful as a reference implementation): https://pypi.org/project/india-stocks-api/

Support:
- INDstocks API: `api-support@indstocks.com`
- INDmoney general: in-app help

---

*Last updated: 2026-05-17. This document is a working reference — if the API surface changes or you discover a new gotcha, update this file in the same PR that fixes the code.*
