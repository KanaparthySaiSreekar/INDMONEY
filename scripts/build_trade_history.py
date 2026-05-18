"""Build a consolidated chronological trade-and-funds history into an Excel file.

Combines:
    - Trades from data/trades/trades.parquet (API-sourced via fetch_trade_book.py)
    - Deposits / Withdrawals from data/funds_ledger.csv (manual, via log_funds.py)
    - Current wallet snapshot from the latest data/raw/<ts>/profile.json (for reconciliation)

Columns in the output (data/../reports/trade_history.xlsx):
    Date, Event Type, Symbol, ISIN, Side, Qty, Price, Trade Value, Fees,
    Cash Impact, Wallet Balance, Money Added (cum), Money Withdrawn (cum),
    Realized P&L (this event), Realized P&L (cumulative), Notes

FIFO is applied per ISIN/symbol to compute per-sell realized P&L.
Brokerage / fees are taken from the trade row if present, else 0.

Usage:
    python scripts/build_trade_history.py
    python scripts/build_trade_history.py --starting-balance 50000
    python scripts/build_trade_history.py --fy 2024-25
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.formatting.rule import CellIsRule


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TRADES_FILE = PROJECT_ROOT / "data" / "trades" / "trades.parquet"
FUNDS_FILE = PROJECT_ROOT / "data" / "funds_ledger.csv"
RAW_DIR = PROJECT_ROOT / "data" / "raw"
REPORTS_DIR = PROJECT_ROOT / "reports"
OUT_FILE = REPORTS_DIR / "trade_history.xlsx"


COLUMNS = [
    "Date", "Event Type", "Symbol", "ISIN", "Side", "Qty", "Price",
    "Trade Value", "Fees", "Cash Impact", "Wallet Balance",
    "Money Added (cum)", "Money Withdrawn (cum)",
    "Realized P&L (event)", "Realized P&L (cum)",
    "LTP", "Market Value", "Unrealized P&L", "Notes",
]


@dataclass
class _Lot:
    qty: float
    price: float
    when: date


def _fy_for(d: date) -> str:
    if d.month >= 4:
        return f"{d.year}-{str(d.year + 1)[-2:]}"
    return f"{d.year - 1}-{str(d.year)[-2:]}"


def _coerce_date(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return pd.to_datetime(v).date()
    except Exception:
        return None


def _pick(df: pd.DataFrame, *cands: str) -> pd.Series:
    for c in cands:
        if c in df.columns:
            return df[c]
    return pd.Series([None] * len(df), index=df.index)


def _load_trades() -> pd.DataFrame:
    if not TRADES_FILE.exists():
        return pd.DataFrame()
    df = pd.read_parquet(TRADES_FILE)
    if df.empty:
        return df

    out = pd.DataFrame({
        "date": _pick(df, "trade_date", "exchange_time", "order_timestamp", "trade_time", "filled_at"),
        "side": _pick(df, "txn_type", "side", "transaction_type"),
        "qty": _pick(df, "filled_qty", "quantity", "qty", "trade_qty"),
        "price": _pick(df, "avg_price", "trade_price", "price", "filled_price"),
        "symbol": _pick(df, "trading_symbol", "symbol", "tradingsymbol"),
        "isin": _pick(df, "isin", "isin_code"),
        "fees": _pick(df, "brokerage", "fees", "charges", "total_charges"),
        "segment": _pick(df, "segment", "_segment"),
    })
    out["date"] = out["date"].apply(_coerce_date)
    out["side"] = out["side"].astype(str).str.upper().str.strip()
    out["qty"] = pd.to_numeric(out["qty"], errors="coerce")
    out["price"] = pd.to_numeric(out["price"], errors="coerce")
    out["fees"] = pd.to_numeric(out["fees"], errors="coerce").fillna(0.0)
    out["symbol"] = out["symbol"].astype(str)
    out["isin"] = out["isin"].astype(str).where(out["isin"].notna() & (out["isin"] != "nan"), out["symbol"])
    return out.dropna(subset=["date", "qty", "price", "side"])


def _load_funds() -> pd.DataFrame:
    if not FUNDS_FILE.exists():
        return pd.DataFrame(columns=["date", "type", "amount", "mode", "note"])
    df = pd.read_csv(FUNDS_FILE)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
    df["type"] = df["type"].astype(str).str.upper().str.strip()
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    return df.dropna(subset=["date", "type", "amount"])


def _latest_funds() -> tuple[dict | None, str | None]:
    """Return the most recent /funds payload data dict + snapshot ts."""
    if not RAW_DIR.exists():
        return None, None
    for folder in sorted(RAW_DIR.iterdir(), reverse=True):
        p = folder / "funds.json"
        if not p.exists():
            continue
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict):
                return data, folder.name
        except Exception:
            continue
    return None, None


def _latest_holdings() -> list[dict]:
    if not RAW_DIR.exists():
        return []
    for folder in sorted(RAW_DIR.iterdir(), reverse=True):
        p = folder / "holdings.json"
        if not p.exists():
            continue
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, list):
                return data
        except Exception:
            continue
    return []


def _latest_quotes() -> dict:
    if not RAW_DIR.exists():
        return {}
    for folder in sorted(RAW_DIR.iterdir(), reverse=True):
        p = folder / "quotes_full_holdings.json"
        if not p.exists():
            continue
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def _build_opening_positions(holdings: list[dict], quotes: dict) -> list[dict]:
    """Synthesize OPENING_POSITION rows from current holdings.

    These rows are informational only — they have no cash impact (the cash
    has already moved historically). They show the cost basis, current LTP,
    market value, and unrealized P&L so the user has a complete picture
    even when the historical trade book is empty.
    """
    rows: list[dict] = []
    for h in holdings:
        qty = float(h.get("total_qty") or 0)
        if qty <= 0:
            continue
        avg = float(h.get("avg_price") or 0)
        symbol = h.get("symbol") or ""
        isin = h.get("isin") or ""
        sec = h.get("security_id") or h.get("securityId")
        scrip_key = f"NSE_{sec}" if sec else None
        ltp = None
        if scrip_key and scrip_key in quotes:
            ltp = quotes[scrip_key].get("live_price") or quotes[scrip_key].get("ltp")
        cost = qty * avg
        mtm = (qty * ltp) if ltp is not None else None
        unrealized = (mtm - cost) if mtm is not None else None
        rows.append({
            "date": None,
            "event_type": "OPENING_POSITION",
            "symbol": symbol, "isin": isin,
            "side": "", "qty": qty, "price": avg,
            "trade_value": cost, "fees": 0.0,
            "cash_impact": 0.0,
            "realized_pnl": None,
            "ltp": ltp,
            "mtm": mtm,
            "unrealized_pnl": unrealized,
            "segment": "EQUITY",
            "note": "Pre-existing holding — historical trades not available via API",
        })
    return rows


def _build_events(trades: pd.DataFrame, funds: pd.DataFrame) -> list[dict]:
    events: list[dict] = []

    for r in funds.itertuples(index=False):
        signed = float(r.amount) if r.type == "DEPOSIT" else -float(r.amount)
        events.append({
            "date": r.date,
            "event_type": r.type,
            "symbol": "", "isin": "",
            "side": "", "qty": None, "price": None,
            "trade_value": None, "fees": 0.0,
            "cash_impact": signed,
            "realized_pnl": None,
            "note": f"{getattr(r, 'mode', '')} {getattr(r, 'note', '')}".strip(),
        })

    for r in trades.itertuples(index=False):
        trade_value = r.qty * r.price
        if r.side == "BUY":
            cash_impact = -(trade_value + (r.fees or 0.0))
        elif r.side == "SELL":
            cash_impact = trade_value - (r.fees or 0.0)
        else:
            continue
        events.append({
            "date": r.date,
            "event_type": f"TRADE_{r.side}",
            "symbol": r.symbol, "isin": r.isin,
            "side": r.side, "qty": float(r.qty), "price": float(r.price),
            "trade_value": float(trade_value), "fees": float(r.fees or 0.0),
            "cash_impact": float(cash_impact),
            "realized_pnl": None,
            "segment": getattr(r, "segment", "equity"),
            "note": "",
        })

    events.sort(key=lambda e: (e["date"], 0 if e["event_type"].startswith("TRADE") else 1))
    return events


def _walk(events: list[dict], opening_rows: list[dict], starting_balance: float) -> list[dict]:
    wallet = float(starting_balance)
    cum_deposits = 0.0
    cum_withdrawals = 0.0
    cum_pnl = 0.0
    open_lots: dict[str, deque[_Lot]] = defaultdict(deque)

    rows: list[dict] = []

    for op in opening_rows:
        key = op["isin"] or op["symbol"]
        open_lots[key].append(_Lot(qty=op["qty"], price=op["price"], when=date.today()))
        rows.append({
            "Date": "(pre-existing)",
            "Event Type": op["event_type"],
            "Symbol": op["symbol"],
            "ISIN": op["isin"],
            "Side": op["side"],
            "Qty": op["qty"],
            "Price": op["price"],
            "Trade Value": op["trade_value"],
            "Fees": op["fees"],
            "Cash Impact": op["cash_impact"],
            "Wallet Balance": wallet,
            "Money Added (cum)": cum_deposits,
            "Money Withdrawn (cum)": cum_withdrawals,
            "Realized P&L (event)": None,
            "Realized P&L (cum)": cum_pnl,
            "LTP": op.get("ltp"),
            "Market Value": op.get("mtm"),
            "Unrealized P&L": op.get("unrealized_pnl"),
            "Notes": op.get("note", ""),
        })

    for e in events:
        if e["event_type"] == "DEPOSIT":
            cum_deposits += e["cash_impact"]
        elif e["event_type"] == "WITHDRAWAL":
            cum_withdrawals += abs(e["cash_impact"])
        elif e["event_type"] == "TRADE_BUY":
            key = e["isin"] or e["symbol"]
            open_lots[key].append(_Lot(qty=e["qty"], price=e["price"], when=e["date"]))
        elif e["event_type"] == "TRADE_SELL":
            key = e["isin"] or e["symbol"]
            lots = open_lots[key]
            remaining = e["qty"]
            pnl = 0.0
            while remaining > 0 and lots:
                lot = lots[0]
                matched = min(lot.qty, remaining)
                pnl += matched * (e["price"] - lot.price)
                lot.qty -= matched
                remaining -= matched
                if lot.qty <= 1e-9:
                    lots.popleft()
            pnl -= e["fees"]
            e["realized_pnl"] = pnl
            cum_pnl += pnl

        wallet += e["cash_impact"]

        rows.append({
            "Date": e["date"],
            "Event Type": e["event_type"],
            "Symbol": e["symbol"],
            "ISIN": e["isin"],
            "Side": e["side"],
            "Qty": e["qty"],
            "Price": e["price"],
            "Trade Value": e["trade_value"],
            "Fees": e["fees"],
            "Cash Impact": e["cash_impact"],
            "Wallet Balance": wallet,
            "Money Added (cum)": cum_deposits,
            "Money Withdrawn (cum)": cum_withdrawals,
            "Realized P&L (event)": e["realized_pnl"],
            "Realized P&L (cum)": cum_pnl,
            "LTP": None,
            "Market Value": None,
            "Unrealized P&L": None,
            "Notes": e.get("note", ""),
        })
    return rows


def _write_excel(rows: list[dict], starting_balance: float, funds: dict | None, funds_ts: str | None) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "Trade History"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="305496")
    border = Border(left=Side(style="thin", color="DDDDDD"), right=Side(style="thin", color="DDDDDD"),
                    top=Side(style="thin", color="DDDDDD"), bottom=Side(style="thin", color="DDDDDD"))

    for col_idx, h in enumerate(COLUMNS, 1):
        c = ws.cell(row=1, column=col_idx, value=h)
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    for r_idx, row in enumerate(rows, 2):
        for c_idx, key in enumerate(COLUMNS, 1):
            val = row.get(key)
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.border = border
            if key in ("Price", "Trade Value", "Fees", "Cash Impact", "Wallet Balance",
                      "Money Added (cum)", "Money Withdrawn (cum)",
                      "Realized P&L (event)", "Realized P&L (cum)",
                      "LTP", "Market Value", "Unrealized P&L"):
                cell.number_format = '#,##0.00'
            if key == "Date":
                cell.number_format = 'YYYY-MM-DD'
                cell.alignment = Alignment(horizontal="center")
            if key in ("Event Type", "Side"):
                cell.alignment = Alignment(horizontal="center")

    widths = {
        "Date": 14, "Event Type": 18, "Symbol": 14, "ISIN": 14, "Side": 6,
        "Qty": 10, "Price": 12, "Trade Value": 14, "Fees": 10, "Cash Impact": 14,
        "Wallet Balance": 16, "Money Added (cum)": 18, "Money Withdrawn (cum)": 20,
        "Realized P&L (event)": 20, "Realized P&L (cum)": 20,
        "LTP": 12, "Market Value": 14, "Unrealized P&L": 16, "Notes": 36,
    }
    for i, h in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 14)

    last_row = len(rows) + 1
    if last_row >= 2:
        green_fill = PatternFill("solid", fgColor="C6EFCE")
        red_fill = PatternFill("solid", fgColor="FFC7CE")
        for col_name in ("Realized P&L (event)", "Realized P&L (cum)", "Cash Impact", "Unrealized P&L"):
            col_letter = get_column_letter(COLUMNS.index(col_name) + 1)
            rng = f"{col_letter}2:{col_letter}{last_row}"
            ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=green_fill))
            ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=red_fill))

    ws.freeze_panes = "A2"

    summary = wb.create_sheet("Summary")
    summary.column_dimensions["A"].width = 32
    summary.column_dimensions["B"].width = 22

    cum_dep = rows[-1]["Money Added (cum)"] if rows else 0.0
    cum_wd = rows[-1]["Money Withdrawn (cum)"] if rows else 0.0
    cum_pnl = rows[-1]["Realized P&L (cum)"] if rows else 0.0
    wallet = rows[-1]["Wallet Balance"] if rows else starting_balance

    unrealized = sum(
        (r.get("Unrealized P&L") or 0)
        for r in rows
        if r["Event Type"] == "OPENING_POSITION" and r.get("Unrealized P&L") is not None
    )
    holdings_mtm = sum(
        (r.get("Market Value") or 0)
        for r in rows
        if r["Event Type"] == "OPENING_POSITION" and r.get("Market Value") is not None
    )

    api_cash = (funds or {}).get("sod_balance")
    api_realized = (funds or {}).get("realized_pnl")
    api_unrealized = (funds or {}).get("unrealized_pnl")
    api_brokerage = (funds or {}).get("brokerage")
    api_eq_charges = (funds or {}).get("eq_charges")
    api_fno_charges = (funds or {}).get("fno_charges")
    api_funds_added = (funds or {}).get("funds_added")
    api_funds_withdrawn = (funds or {}).get("funds_withdrawn")

    s_rows = [
        ("Starting Balance (used)", starting_balance),
        ("Total Money Added (logged)", cum_dep),
        ("Total Money Withdrawn (logged)", cum_wd),
        ("Total Realized P&L (computed)", cum_pnl),
        ("Computed Wallet Balance", wallet),
        ("Holdings Market Value (MTM)", holdings_mtm),
        ("Holdings Unrealized P&L", unrealized),
        ("TOTAL PORTFOLIO VALUE", wallet + holdings_mtm),
        ("", ""),
        ("--- From /funds snapshot ---", funds_ts or "n/a"),
        ("API SOD Balance", api_cash if api_cash is not None else "n/a"),
        ("API Funds Added (today)", api_funds_added if api_funds_added is not None else "n/a"),
        ("API Funds Withdrawn (today)", api_funds_withdrawn if api_funds_withdrawn is not None else "n/a"),
        ("API Realized P&L (today)", api_realized if api_realized is not None else "n/a"),
        ("API Unrealized P&L (snapshot)", api_unrealized if api_unrealized is not None else "n/a"),
        ("API Brokerage (today)", api_brokerage if api_brokerage is not None else "n/a"),
        ("API Equity Charges (today)", api_eq_charges if api_eq_charges is not None else "n/a"),
        ("API F&O Charges (today)", api_fno_charges if api_fno_charges is not None else "n/a"),
        ("", ""),
        ("Reconciliation diff (computed - API)", (wallet - api_cash) if api_cash is not None else "n/a"),
        ("Trades counted", sum(1 for r in rows if r["Event Type"].startswith("TRADE"))),
        ("Deposits counted", sum(1 for r in rows if r["Event Type"] == "DEPOSIT")),
        ("Withdrawals counted", sum(1 for r in rows if r["Event Type"] == "WITHDRAWAL")),
        ("Opening positions counted", sum(1 for r in rows if r["Event Type"] == "OPENING_POSITION")),
    ]
    bold = Font(bold=True)
    for i, (k, v) in enumerate(s_rows, 1):
        a = summary.cell(row=i, column=1, value=k)
        b = summary.cell(row=i, column=2, value=v)
        a.font = bold
        if isinstance(v, (int, float)):
            b.number_format = '#,##0.00'

    wb.save(OUT_FILE)
    return OUT_FILE


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--starting-balance", type=float, default=None,
                    help="Wallet balance override. Default: pull from latest /funds snapshot (sod_balance).")
    ap.add_argument("--fy", default=None,
                    help="Filter chronological view to a single FY (e.g. 2024-25). FIFO uses full history.")
    args = ap.parse_args()

    trades = _load_trades()
    funds_log = _load_funds()
    funds_api, funds_ts = _latest_funds()
    holdings = _latest_holdings()
    quotes = _latest_quotes()

    if args.starting_balance is not None:
        starting = float(args.starting_balance)
    elif funds_api and funds_api.get("sod_balance") is not None:
        starting = float(funds_api["sod_balance"])
    else:
        starting = 0.0

    opening = _build_opening_positions(holdings, quotes)
    events = _build_events(trades, funds_log)
    rows = _walk(events, opening, starting)

    if args.fy:
        rows = [r for r in rows
                if r["Event Type"] == "OPENING_POSITION"
                or (r["Date"] and _fy_for(r["Date"]) == args.fy)]

    out = _write_excel(rows, starting, funds_api, funds_ts)

    print(f"-> wrote {len(rows)} rows to {out}")
    last_real = next((r for r in reversed(rows) if r["Event Type"] != "OPENING_POSITION"), None)
    if last_real:
        print(f"   wallet balance (computed): Rs {last_real['Wallet Balance']:,.2f}")
        print(f"   total money added:         Rs {last_real['Money Added (cum)']:,.2f}")
        print(f"   total money withdrawn:     Rs {last_real['Money Withdrawn (cum)']:,.2f}")
        print(f"   cumulative realized P&L:   Rs {last_real['Realized P&L (cum)']:,.2f}")
    else:
        print(f"   wallet balance (computed): Rs {starting:,.2f}  (from /funds)")
    mtm = sum((r.get("Market Value") or 0) for r in rows if r["Event Type"] == "OPENING_POSITION")
    unr = sum((r.get("Unrealized P&L") or 0) for r in rows if r["Event Type"] == "OPENING_POSITION")
    if mtm:
        print(f"   holdings MTM:              Rs {mtm:,.2f}")
        print(f"   holdings unrealized P&L:   Rs {unr:+,.2f}")
        print(f"   TOTAL PORTFOLIO VALUE:     Rs {(last_real['Wallet Balance'] if last_real else starting) + mtm:,.2f}")
    if funds_api:
        print(f"   /funds snapshot ({funds_ts}): SOD={funds_api.get('sod_balance')}, "
              f"realized_pnl={funds_api.get('realized_pnl')}, "
              f"unrealized_pnl={funds_api.get('unrealized_pnl')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
