---
name: indmoney-portfolio
description: Fetch, refresh, and analyze the user's IND Money / INDstocks portfolio — lifetime trade history, full wallet ledger, broker-computed realized P&L per FY × segment (delivery / intraday / F&O), live holdings, market quotes, US-stocks merge. Invoke when the user mentions "IND Money", "INDstocks", "my portfolio", "lifetime profit", "wallet history", "money I added", "STCG / LTCG / tax", "holdings", "trade book", "refresh portfolio", "merge US stocks", or any analytics derived from their broker account in this project.
---

# IND Money / INDstocks Portfolio Skill

This skill operates on the local project at the repository root. It is **read-only**: no order placement.

There are **two distinct APIs** in play. Use the right one for the right question:

| API | Host | Use for | Token |
|---|---|---|---|
| **INDmoney WEB** (reverse-engineered) | `apixt-in/iw/fz.indmoney.com` | **Lifetime** trade history, full wallet ledger, broker-computed P&L per FY × segment, full KYC profile | `INDMONEY_WEB_TOKEN` (Bearer, ~9h) |
| **INDstocks API** (public dev API) | `api.indstocks.com` | Live quotes, current holdings/positions/funds, today's order book, instrument master | `INDSTOCKS_ACCESS_TOKEN` (raw, 24h) |

The WEB API is the primary path — it has the historical data. The INDstocks API is the complement for live/today data. They use **different tokens**.

All deep documentation — endpoint catalog, dead-paths-tested table, data shapes, gotchas — lives in `INDMONEY_DATA_GUIDE.md` at the project root. Read it whenever a question goes beyond the workflows below.

---

## 0. Pre-flight (every session, before any fetch)

1. Verify `.env` exists at project root. If not: copy `.env.example` to `.env`.
2. Check both token slots:
   - `INDMONEY_WEB_TOKEN` — required for lifetime data, P&L, wallet history. Token lasts ~9h. If missing/expired, walk the user through extraction (see § 9 below).
   - `INDSTOCKS_ACCESS_TOKEN` — required only for live quotes, instrument master, today's order/trade book. 24h lifetime. Regenerate at https://www.indstocks.com/app/api-trading.
3. If user asks a question that needs the web token but it's missing, **do not fall back silently** — surface the extraction recipe and stop.
4. `pip install -r requirements.txt` if first run.
5. Never echo a token back to the user. Never commit `.env`.

---

## 1. Lifetime view (PRIMARY workflow — answers most questions)

When the user asks anything about lifetime profit, total deposits, wallet history, per-FY P&L, charges paid, or "how am I doing overall":

```
python scripts/lifetime_summary.py
```

Outputs in one shot:
- **Console summary** — deposits, withdrawals, auto-payouts, gross/net realized P&L per FY × segment, total costs.
- **`reports/trade_history.xlsx`** — 4 sheets:
  1. *Summary* — color-coded bottom line.
  2. *Wallet Ledger* — every lifetime wallet transaction with running balance, green/red conditional formatting.
  3. *P&L by FY* — matrix + top-profit stock per FY.
  4. *Per-Stock Delivery* — buys vs sells per stock with net cash & status (Holding / Closed / Partial).
- **`data/raw/<ts>/`** — raw JSON for `wallet_transactions_lifetime` + `pnl_{segment}_FY{label}` for the audit trail.

All numbers are **broker-computed** (from `/vyapar-backoffice/pnl/data`) — no FIFO accuracy gap, charges included, no manual entry needed.

---

## 2. Live snapshot (INDstocks API path — current state)

When the user asks "what do I hold right now", "current price of X", "what trades did I do today":

```
python scripts/fetch_all.py
```

Writes timestamped folder under `data/raw/<ISO-ts>/` with: `profile.json`, `funds.json`, `holdings.json`, `positions.json`, `order_book.json`, `trade_book_{EQUITY,DERIVATIVE}.json`, `quotes_full_holdings.json`. Appends today's new trades into `data/trades/trades.parquet`.

Per-endpoint scripts for targeted refreshes:
- `python scripts/fetch_profile.py`, `fetch_funds.py`, `fetch_holdings.py`, `fetch_positions.py`, `fetch_order_book.py`, `fetch_trade_book.py`
- `python scripts/fetch_market_quotes.py NSE_3063 NSE_2885 [--mode full|ltp|depth]`
- `python scripts/fetch_instruments.py` (downloads ~14 MB CSV instrument master: equity + F&O)
- `python scripts/fetch_historical.py NSE_3063 --interval 1d --days 365` (NOTE: returns `candles: null` on current account tier — see § 9)

---

## 3. US stocks workflow (manual CSV — wealth-API US paths not yet cracked)

The INDstocks API doesn't expose US stocks. The INDmoney WEB API has paths like `/us-stocks-ext/*` and `/us-trading/*` but they return 404 with the current web token (may need a different token scope). For now, manual CSV is the only path:

1. Export holdings/trades from the INDmoney app: Profile → Reports → save to `data/us_imports/`.
2. Required filenames: `holdings_YYYYMMDD.csv`, `trades_YYYYMMDD.csv`. Schema in `INDMONEY_DATA_GUIDE.md` § 7.
3. Run:
   ```
   python scripts/import_us_csv.py
   python scripts/unified_portfolio.py
   ```
4. Result: `reports/portfolio_summary.csv` merging Indian (from latest API snapshot) + US (from CSV, INR-converted via the FX column).

---

## 4. Decision tree

| User says | Run this |
|---|---|
| "lifetime profit / total P&L / how am I doing overall" | **`lifetime_summary.py`** |
| "total money I added / wallet history / deposits & withdrawals" | **`lifetime_summary.py`** |
| "STCG / LTCG / tax for FY X" | **`lifetime_summary.py`** — broker-computed numbers; the local FIFO `compute_tax.py` is a fallback if web token is unavailable |
| "what did I make on stock X" | `lifetime_summary.py` → check the Per-Stock Delivery sheet |
| "refresh / sync / pull current portfolio" | `fetch_all.py` |
| "what do I hold right now / current market value" | `fetch_holdings.py` then `fetch_market_quotes.py` for held tokens |
| "live price of X" | `fetch_market_quotes.py X --mode ltp` |
| "what trades did I place today" | `fetch_order_book.py` + `fetch_trade_book.py` |
| "show me US stocks too" | Prompt for CSV drop, then `import_us_csv.py` + `unified_portfolio.py` |
| HTTP 401 from web API | `INDMONEY_WEB_TOKEN` expired (~9h). Walk through extraction (§ 9). |
| HTTP 401 from INDstocks API | `INDSTOCKS_ACCESS_TOKEN` expired (24h). Regenerate at https://www.indstocks.com/app/api-trading. |
| HTTP 403 from INDstocks API | Static IP not whitelisted at INDstocks dashboard. |
| Anything else | Open `INDMONEY_DATA_GUIDE.md` and find the relevant section. |

---

## 5. Fallback / secondary scripts (only when primary workflow unavailable)

These exist for the case where the web token is unavailable or you want a different computation. The lifetime workflow above supersedes them in normal use.

- `scripts/compute_tax.py --fy <fy>` — local FIFO STCG/LTCG over `data/trades/trades.parquet`. Has accuracy gaps (corporate actions, pre-2018 grandfathering not modeled). Prefer the broker-computed numbers from `lifetime_summary.py`.
- `scripts/log_funds.py deposit|withdrawal <amount>` — manual funds-ledger entry into `data/funds_ledger.csv`. Was needed when only INDstocks API was available. With web API, the wallet ledger comes from `/vyapar-backoffice/wallet/transactions` automatically.
- `scripts/build_trade_history.py` — earlier Excel builder using INDstocks data + manual funds. Superseded by `lifetime_summary.py`. Kept for the case where only the INDstocks token is available.
- `scripts/fetch_pnl_history.py` — focused P&L pull (subset of what `lifetime_summary.py` already does).
- `scripts/fetch_indmoney_web.py` — scaffold for additional web-API endpoints, mostly probing (most paths 404 currently).

---

## 6. Guardrails

- **Read-only.** No order placement, modification, or cancellation. Even if asked. INDstocks API has `POST /order` etc., they are deliberately NOT wired in.
- **Never echo or log either token.** Both clients read from env and use in headers only.
- **`data/` and `reports/` are gitignored** and contain real financial data. Don't push them. If sharing results, sanitize PII (PAN, account number, name, mobile).
- **Don't re-probe dead paths** (`api.indmoney.com`, `/funds/history`, `/market/historical/*` for null-candle accounts, etc.). See `INDMONEY_DATA_GUIDE.md` § 12 "Dead Paths — Do Not Re-Probe" for the full list.
- **No internet calls outside `api.indstocks.com` and `apixt-*.indmoney.com`** without asking. No third-party fallbacks (NSE bhavcopy, RBI FX rates) without user approval.

---

## 7. Last verified

Pipelines confirmed working on 2026-05-18:
- `lifetime_summary.py` → 216 wallet txns, 3 FYs × 3 segments of P&L, ₹1.93L lifetime net realized profit, Excel + JSONs written cleanly.
- `fetch_all.py` → all 8 INDstocks endpoints pulled when token is valid (verified 2026-05-17 — token expires daily, so will need a fresh one).

---

## 8. Token quick reference (for prompting the user)

### `INDMONEY_WEB_TOKEN` (primary — needed for lifetime data)

1. Open https://www.indstocks.com in a browser (logged in).
2. F12 → Network tab → filter `apixt`.
3. Refresh or click around (Portfolio / P&L / Wallet pages will fire XHRs).
4. Click any request row → Headers → Request Headers → copy the value of `Authorization:` (the long JWT after any `Bearer ` prefix is optional, both forms work).
5. Paste into `.env` as `INDMONEY_WEB_TOKEN=...`.

Expires in ~9 hours; re-extract when you get 401s.

### `INDSTOCKS_ACCESS_TOKEN` (secondary — needed only for live quotes)

1. Go to https://www.indstocks.com/app/api-trading → Access Tokens → Generate.
2. Copy the token, paste into `.env` as `INDSTOCKS_ACCESS_TOKEN=...`.
3. Whitelist your current public IP in the same dashboard if you get 403s.

Expires in 24 hours.

---

## 9. Pointers

- Deep reference: `INDMONEY_DATA_GUIDE.md` (project root) — endpoint catalog, response shapes, dead-paths table, gotchas.
- Entry point for new sessions: `HANDOFF.md` (project root).
- INDstocks public docs: https://api-docs.indstocks.com/
- INDmoney web app (token source): https://www.indmoney.com / https://www.indstocks.com
