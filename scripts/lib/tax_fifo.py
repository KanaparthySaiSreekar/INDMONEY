"""FIFO lot matcher for Indian equity STCG / LTCG computation.

Holding period rules used (listed equity, FY 2024-25 / FY 2025-26):
    - >= 12 months from purchase to sale -> LTCG
    - < 12 months                        -> STCG

LTCG aggregate exemption of Rs 1,00,000 per FY is applied at the end
(not per lot). Tax rates themselves are not applied here — we surface
realized gains; users compute liability per their slab/regime.

Edge cases explicitly NOT handled:
    - Corporate actions (splits, bonuses, buybacks) — flagged as a
      known accuracy gap. The user must reconcile manually.
    - Pre-2018 grandfathering for LTCG (Section 112A) — out of scope
      for typical post-2018 trade ledgers.
    - F&O classification as business income — F&O rows are reported
      separately as a pass-through P&L line, not FIFO-matched.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, date
from typing import Iterable

import pandas as pd


LTCG_THRESHOLD_DAYS = 365
LTCG_FY_EXEMPTION = 100_000.0


@dataclass
class _Lot:
    qty: float
    price: float
    trade_date: date
    symbol: str
    isin: str


def _fy_for(d: date) -> str:
    """Indian financial year label (e.g. '2025-26' for 2025-04-01..2026-03-31)."""
    if d.month >= 4:
        return f"{d.year}-{str(d.year + 1)[-2:]}"
    return f"{d.year - 1}-{str(d.year)[-2:]}"


def _coerce_date(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return pd.to_datetime(v).date()
    except Exception:
        return None


def _normalise(trades: pd.DataFrame) -> pd.DataFrame:
    """Project the trade-book frame onto canonical columns used by FIFO.

    Source columns vary slightly across INDstocks payload versions; this
    function looks up the most likely names and falls back to None.
    """
    aliases = {
        "trade_date": ["trade_date", "exchange_time", "order_timestamp", "trade_time", "filled_at"],
        "side": ["txn_type", "side", "transaction_type"],
        "qty": ["filled_qty", "quantity", "qty", "trade_qty"],
        "price": ["avg_price", "trade_price", "price", "filled_price"],
        "symbol": ["trading_symbol", "symbol", "tradingsymbol"],
        "isin": ["isin", "isin_code"],
        "segment": ["segment", "_segment"],
    }

    out = pd.DataFrame(index=trades.index)
    for canonical, candidates in aliases.items():
        col = next((c for c in candidates if c in trades.columns), None)
        out[canonical] = trades[col] if col else None

    out["trade_date"] = out["trade_date"].apply(_coerce_date)
    out["side"] = out["side"].astype(str).str.upper().str.strip()
    out["qty"] = pd.to_numeric(out["qty"], errors="coerce")
    out["price"] = pd.to_numeric(out["price"], errors="coerce")
    out["symbol"] = out["symbol"].astype(str)
    out["isin"] = out["isin"].astype(str).where(out["isin"].notna(), out["symbol"])
    return out.dropna(subset=["trade_date", "qty", "price"])


def compute_fifo_tax(
    trades: pd.DataFrame,
    fy: str | None = None,
) -> dict:
    """Run FIFO matching across the trade ledger.

    Args:
        trades: DataFrame from persist.read_all_trades() (raw trade book).
        fy: e.g. '2024-25' to filter realized lots to a single FY.
            If None, returns all realized lots across history.

    Returns:
        {
            "lots": DataFrame of realized lots,
            "summary": {"stcg": float, "ltcg_gross": float, "ltcg_taxable": float, ...},
            "fno_pnl": float,   # raw aggregate, derivative segment
        }
    """
    if trades is None or trades.empty:
        return {
            "lots": pd.DataFrame(),
            "summary": {"stcg": 0.0, "ltcg_gross": 0.0, "ltcg_taxable": 0.0, "trade_count": 0},
            "fno_pnl": 0.0,
        }

    df = _normalise(trades)
    if df.empty:
        return {
            "lots": pd.DataFrame(),
            "summary": {"stcg": 0.0, "ltcg_gross": 0.0, "ltcg_taxable": 0.0, "trade_count": 0},
            "fno_pnl": 0.0,
        }

    df = df.sort_values("trade_date", kind="stable")

    equity_mask = df["segment"].fillna("equity").str.lower().str.contains("equity")
    equity = df[equity_mask].copy()
    fno = df[~equity_mask].copy()

    open_lots: dict[str, deque[_Lot]] = defaultdict(deque)
    realized: list[dict] = []

    for row in equity.itertuples(index=False):
        if row.side == "BUY":
            open_lots[row.isin].append(
                _Lot(qty=row.qty, price=row.price, trade_date=row.trade_date, symbol=row.symbol, isin=row.isin)
            )
            continue
        if row.side != "SELL":
            continue

        remaining = row.qty
        lots = open_lots[row.isin]
        while remaining > 0 and lots:
            lot = lots[0]
            matched = min(lot.qty, remaining)
            holding_days = (row.trade_date - lot.trade_date).days
            gain_type = "LTCG" if holding_days >= LTCG_THRESHOLD_DAYS else "STCG"
            buy_cost = matched * lot.price
            sell_proceeds = matched * row.price
            realized.append({
                "isin": row.isin,
                "symbol": row.symbol or lot.symbol,
                "buy_date": lot.trade_date,
                "sell_date": row.trade_date,
                "qty": matched,
                "buy_price": lot.price,
                "sell_price": row.price,
                "buy_cost": buy_cost,
                "sell_proceeds": sell_proceeds,
                "holding_days": holding_days,
                "gain_type": gain_type,
                "realized_gain": sell_proceeds - buy_cost,
                "fy": _fy_for(row.trade_date),
            })
            lot.qty -= matched
            remaining -= matched
            if lot.qty <= 1e-9:
                lots.popleft()

    lots_df = pd.DataFrame(realized)
    if fy and not lots_df.empty:
        lots_df = lots_df[lots_df["fy"] == fy].reset_index(drop=True)

    if lots_df.empty:
        summary = {"stcg": 0.0, "ltcg_gross": 0.0, "ltcg_taxable": 0.0, "trade_count": 0}
    else:
        stcg = float(lots_df.loc[lots_df["gain_type"] == "STCG", "realized_gain"].sum())
        ltcg_gross = float(lots_df.loc[lots_df["gain_type"] == "LTCG", "realized_gain"].sum())
        ltcg_taxable = max(0.0, ltcg_gross - LTCG_FY_EXEMPTION) if ltcg_gross > 0 else ltcg_gross
        summary = {
            "stcg": stcg,
            "ltcg_gross": ltcg_gross,
            "ltcg_exemption_applied": min(LTCG_FY_EXEMPTION, max(0.0, ltcg_gross)),
            "ltcg_taxable": ltcg_taxable,
            "trade_count": int(len(lots_df)),
        }

    fno_pnl = 0.0
    if not fno.empty:
        signed = fno.apply(lambda r: (1 if r["side"] == "SELL" else -1) * r["qty"] * r["price"], axis=1)
        fno_pnl = float(signed.sum())

    return {"lots": lots_df, "summary": summary, "fno_pnl": fno_pnl}
