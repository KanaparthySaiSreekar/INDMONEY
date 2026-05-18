# HANDOFF — Start Here

If you (human or fresh Claude session) just landed in this repo, read this page first. It's everything you need in 90 seconds.

## What this project does

- Pulls the user's **complete** INDmoney / INDstocks trading data — lifetime trades, full wallet ledger, broker-computed P&L per FY × segment, live holdings and quotes.
- Aggregates it into a single Excel report (`reports/trade_history.xlsx`) with running wallet balance and per-stock breakdown.
- Read-only. No order placement.

## The two APIs

| API | Host(s) | What it gives you | Token |
|---|---|---|---|
| **INDmoney WEB** (reverse-engineered this session) | `apixt-in.indmoney.com`, `apixt-iw.indmoney.com`, `apixt-fz.indmoney.com` | **Lifetime** wallet ledger (every deposit / withdrawal / payout / trade-cash-impact), broker-computed P&L per FY × segment (delivery / intraday / F&O), full KYC profile | `INDMONEY_WEB_TOKEN` |
| **INDstocks API** (public developer surface) | `api.indstocks.com` | Live profile / funds / holdings / positions / today's orders & trades, market quotes (full / LTP / depth), instrument master CSVs | `INDSTOCKS_ACCESS_TOKEN` |

The web API is the **primary** path — it has all the history. The INDstocks API is the **complement** for live/today data.

## The two tokens

### `INDMONEY_WEB_TOKEN` — primary

- **What it unlocks:** lifetime data, P&L, wallet history. This is what answers "how much profit have I made" and "how much did I add to wallet".
- **How to get it:**
  1. Log into https://www.indstocks.com in a browser.
  2. F12 → Network tab → filter `apixt`.
  3. Refresh / click around → click any XHR → Request Headers → copy the `Authorization:` value.
  4. Paste into `.env` as `INDMONEY_WEB_TOKEN=...`.
- **Lifetime:** ~9 hours, then HTTP 401 → re-extract.

### `INDSTOCKS_ACCESS_TOKEN` — secondary

- **What it unlocks:** live current state — quotes, today's orders, holdings snapshot.
- **How to get it:** https://www.indstocks.com/app/api-trading → Generate. Also whitelist your public IP there.
- **Lifetime:** 24 hours, then HTTP 401 → regenerate.

## The three workflows

```bash
# 1. PRIMARY — lifetime profit, wallet history, P&L by FY (needs INDMONEY_WEB_TOKEN)
python scripts/lifetime_summary.py
# Output: reports/trade_history.xlsx (4 sheets) + console summary + data/raw/<ts>/ JSONs

# 2. SNAPSHOT — current holdings, quotes, today's trades (needs INDSTOCKS_ACCESS_TOKEN)
python scripts/fetch_all.py
# Output: data/raw/<ts>/ with 8 endpoint dumps + trades parquet update

# 3. US STOCKS — merge manual CSV with Indian data
# Drop holdings_YYYYMMDD.csv into data/us_imports/, then:
python scripts/import_us_csv.py
python scripts/unified_portfolio.py
```

Most user questions are answered by **workflow #1 alone**.

## First-time setup

```powershell
# In the project root
copy .env.example .env
# Edit .env, paste your INDMONEY_WEB_TOKEN at minimum
pip install -r requirements.txt
python scripts/lifetime_summary.py
```

## Last verified (2026-05-18)

Pipelines run clean on real data:
- **216 lifetime wallet transactions** (21 deposits / 23 withdrawals / 4 auto-payouts / trade events)
- **₹7,97,801 lifetime deposits** from bank to wallet
- **₹2,07,765 gross / ₹1,93,106 net lifetime realized profit** (after ₹14,659 in broker charges)
  - Delivery: +₹1,92,098
  - Intraday: +₹15,464
  - F&O: +₹204
- **Account active since Nov 2024**, MTF (margin trading facility) in use

## Where to look next

| You want… | Read… |
|---|---|
| Depth: endpoint catalog, response shapes, dead-paths-tested, tax methodology | `INDMONEY_DATA_GUIDE.md` |
| The Claude-driven workflow (prompt routing, decision tree, guardrails) | `.claude/skills/indmoney-portfolio/SKILL.md` |
| The actual Python | `scripts/lib/web_client.py` (web API), `scripts/lib/client.py` (INDstocks API), `scripts/lifetime_summary.py` (the canonical aggregator) |

## Known unfinished business (next-session work)

- **Tax-report endpoint** at `apixt-fz/ind-filer/public/api/v1/dweb/tax-report` exists but was last tested with the wrong token — should retry with `INDMONEY_WEB_TOKEN` for an officially-formatted tax statement.
- **Per-stock realized P&L** by matching individual buy/sell pairs in the wallet ledger (the current Per-Stock Delivery sheet shows net cash, not lot-matched realized gains).
- **MTF accounting** — surface borrowed-vs-own-cash split per buy (the user actively uses MTF; the wallet ledger shows MTF interest/pledge/unpledge charges but not the principal flow).
- **US stocks via web API** — `/us-stocks-ext/*` paths return 404; need a fresh capture from the US section of the app to find the right paths.
- **Wallet pagination on bigger accounts** — `limit=500` returned 216 rows for this user (the full lifetime). On a larger account it may need cursor-based iteration.

## Guardrails (non-negotiable)

- Read-only. **Never** call `POST /order` or any write endpoint, even if asked.
- Never echo tokens to the user or commit `.env`.
- `data/` and `reports/` are gitignored and hold real financial data — don't push them, sanitize PII before sharing.
- Don't re-probe dead paths. See `INDMONEY_DATA_GUIDE.md` § 12.
