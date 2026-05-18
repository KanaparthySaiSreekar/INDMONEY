"""Run FIFO STCG/LTCG computation over the accumulated trade ledger.

Usage:
    python scripts/compute_tax.py                # all FYs combined
    python scripts/compute_tax.py --fy 2024-25   # single FY
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from lib import read_all_trades, compute_fifo_tax


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPORTS_DIR = PROJECT_ROOT / "reports"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fy", default=None, help="Financial year, e.g. 2024-25")
    args = ap.parse_args()

    trades = read_all_trades()
    if trades.empty:
        print("No trades in ledger. Run scripts/fetch_trade_book.py first.")
        return 0

    result = compute_fifo_tax(trades, fy=args.fy)
    lots = result["lots"]
    summary = result["summary"]
    fno_pnl = result["fno_pnl"]

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    label = (args.fy or "all").replace("-", "_")
    out_path = REPORTS_DIR / f"tax_fy_{label}.csv"
    if not lots.empty:
        lots.to_csv(out_path, index=False)
        print(f"-> {len(lots)} realized lots written to {out_path}")
    else:
        out_path.write_text("isin,symbol,buy_date,sell_date,qty,buy_price,sell_price,buy_cost,sell_proceeds,holding_days,gain_type,realized_gain,fy\n", encoding="utf-8")
        print(f"-> no realized lots for fy={args.fy or 'all'}; empty report at {out_path}")

    print("\n=== Equity realized P&L ===")
    for k, v in summary.items():
        if isinstance(v, float):
            print(f"  {k:<25s} {v:>15,.2f}")
        else:
            print(f"  {k:<25s} {v:>15}")
    print(f"\n=== F&O aggregate P&L (signed proceeds, NOT FIFO-matched) ===")
    print(f"  fno_pnl                  {fno_pnl:>15,.2f}")
    print("\nReminder: F&O is treated as business income under Indian tax law.")
    print("This figure is informational; consult a CA for ITR-3 classification.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
