"""Validate and ingest manually-exported US-stocks CSVs from the INDmoney app.

Expected files in data/us_imports/:

    holdings_YYYYMMDD.csv   columns:
        ticker, name, quantity, avg_cost_usd, current_price_usd, fx_inr_per_usd,
        market_value_usd, unrealized_pnl_usd

    trades_YYYYMMDD.csv     columns:
        ticker, trade_date (ISO), side (BUY|SELL), quantity, price_usd,
        fx_inr_per_usd, fees_usd

Rows failing validation are reported but not silently dropped.
Cleaned outputs are written to data/us_imports/_clean/.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
US_DIR = PROJECT_ROOT / "data" / "us_imports"
CLEAN_DIR = US_DIR / "_clean"


HOLDINGS_REQUIRED = {
    "ticker", "name", "quantity", "avg_cost_usd", "current_price_usd",
    "fx_inr_per_usd", "market_value_usd", "unrealized_pnl_usd",
}
TRADES_REQUIRED = {
    "ticker", "trade_date", "side", "quantity", "price_usd",
    "fx_inr_per_usd", "fees_usd",
}


def _validate(df: pd.DataFrame, required: set[str], name: str) -> tuple[pd.DataFrame, list[str]]:
    errors: list[str] = []
    missing = required - set(df.columns)
    if missing:
        errors.append(f"{name}: missing columns: {sorted(missing)}")
        return df, errors

    if "trade_date" in df.columns:
        df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
        bad = df["trade_date"].isna().sum()
        if bad:
            errors.append(f"{name}: {bad} rows with unparseable trade_date")

    if "side" in df.columns:
        df["side"] = df["side"].astype(str).str.upper().str.strip()
        bad_sides = ~df["side"].isin({"BUY", "SELL"})
        if bad_sides.any():
            errors.append(f"{name}: {int(bad_sides.sum())} rows with side not in {{BUY,SELL}}")

    numeric_cols = required - {"ticker", "name", "trade_date", "side"}
    for c in numeric_cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
            bad = df[c].isna().sum()
            if bad:
                errors.append(f"{name}: {bad} rows with non-numeric {c}")

    return df, errors


def main() -> int:
    if not US_DIR.exists():
        US_DIR.mkdir(parents=True, exist_ok=True)
        print(f"Created {US_DIR}. Drop your exported CSVs there and rerun.")
        return 0

    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    csvs = sorted(US_DIR.glob("*.csv"))
    if not csvs:
        print(f"No CSVs found in {US_DIR}.")
        print("Expected names: holdings_YYYYMMDD.csv and/or trades_YYYYMMDD.csv")
        return 0

    total_errors: list[str] = []
    for src in csvs:
        df = pd.read_csv(src)
        name = src.name
        if name.startswith("holdings"):
            df, errs = _validate(df, HOLDINGS_REQUIRED, name)
        elif name.startswith("trades"):
            df, errs = _validate(df, TRADES_REQUIRED, name)
        else:
            print(f"  skip  {name} (filename must start with 'holdings' or 'trades')")
            continue
        out = CLEAN_DIR / name
        df.to_csv(out, index=False)
        flag = "ok  " if not errs else "WARN"
        print(f"  {flag}  {name}  rows={len(df)}  -> {out}")
        total_errors.extend(errs)

    if total_errors:
        print("\nValidation warnings:")
        for e in total_errors:
            print(f"  - {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
