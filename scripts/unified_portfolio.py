"""Merge Indian holdings (API) + US holdings (CSV) into one unified view.

Outputs reports/portfolio_summary.csv with columns:
    region (IN|US), ticker/isin, name, quantity, avg_cost_local, ltp_local,
    market_value_local, market_value_inr, unrealized_pnl_inr

Uses the most recent IN snapshot under data/raw/<ts>/holdings.json and the
most recent US holdings CSV under data/us_imports/_clean/holdings_*.csv.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw"
US_CLEAN_DIR = PROJECT_ROOT / "data" / "us_imports" / "_clean"
REPORTS_DIR = PROJECT_ROOT / "reports"


def _latest_snapshot_with(name: str) -> Path | None:
    if not RAW_DIR.exists():
        return None
    for folder in sorted(RAW_DIR.iterdir(), reverse=True):
        candidate = folder / f"{name}.json"
        if candidate.exists():
            return candidate
    return None


def _flatten_holdings(payload) -> pd.DataFrame:
    if isinstance(payload, dict):
        for key in ("data", "holdings", "result"):
            if key in payload and isinstance(payload[key], list):
                rows = payload[key]
                break
        else:
            rows = []
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    return pd.json_normalize(rows) if rows else pd.DataFrame()


def _load_indian() -> pd.DataFrame:
    p = _latest_snapshot_with("holdings")
    if not p:
        print("(no Indian holdings snapshot found — run scripts/fetch_holdings.py)")
        return pd.DataFrame()
    payload = json.loads(p.read_text(encoding="utf-8"))
    df = _flatten_holdings(payload)
    if df.empty:
        return df

    def pick(*cands):
        for c in cands:
            if c in df.columns:
                return df[c]
        return pd.Series([None] * len(df))

    out = pd.DataFrame({
        "region": "IN",
        "ticker": pick("trading_symbol", "symbol", "tradingsymbol"),
        "isin": pick("isin", "isin_code"),
        "name": pick("name", "company_name", "trading_symbol"),
        "quantity": pd.to_numeric(pick("quantity", "qty"), errors="coerce"),
        "avg_cost_local": pd.to_numeric(pick("avg_price", "average_price"), errors="coerce"),
        "ltp_local": pd.to_numeric(pick("ltp", "last_price", "close_price"), errors="coerce"),
        "market_value_local": pd.to_numeric(pick("market_value", "current_value"), errors="coerce"),
    })
    out["market_value_inr"] = out["market_value_local"]
    out["unrealized_pnl_inr"] = (out["ltp_local"] - out["avg_cost_local"]) * out["quantity"]
    return out


def _load_us() -> pd.DataFrame:
    if not US_CLEAN_DIR.exists():
        return pd.DataFrame()
    candidates = sorted(US_CLEAN_DIR.glob("holdings_*.csv"), reverse=True)
    if not candidates:
        print("(no US holdings CSV found — run scripts/import_us_csv.py after exporting)")
        return pd.DataFrame()
    df = pd.read_csv(candidates[0])
    out = pd.DataFrame({
        "region": "US",
        "ticker": df.get("ticker"),
        "isin": None,
        "name": df.get("name"),
        "quantity": pd.to_numeric(df.get("quantity"), errors="coerce"),
        "avg_cost_local": pd.to_numeric(df.get("avg_cost_usd"), errors="coerce"),
        "ltp_local": pd.to_numeric(df.get("current_price_usd"), errors="coerce"),
        "market_value_local": pd.to_numeric(df.get("market_value_usd"), errors="coerce"),
    })
    fx = pd.to_numeric(df.get("fx_inr_per_usd"), errors="coerce")
    out["market_value_inr"] = out["market_value_local"] * fx
    out["unrealized_pnl_inr"] = pd.to_numeric(df.get("unrealized_pnl_usd"), errors="coerce") * fx
    return out


def main() -> int:
    parts = [df for df in (_load_indian(), _load_us()) if not df.empty]
    if not parts:
        print("No data to merge yet.")
        return 0

    unified = pd.concat(parts, ignore_index=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORTS_DIR / "portfolio_summary.csv"
    unified.to_csv(out_path, index=False)

    by_region = unified.groupby("region")[["market_value_inr", "unrealized_pnl_inr"]].sum(min_count=1)
    print(by_region.round(2).to_string())
    print(f"\n-> {len(unified)} rows written to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
