"""Fetch tax report + US stocks data (new endpoints discovered in this session)."""
from __future__ import annotations
import json, sys, traceback

from lib import INDmoneyWebClient, snapshot_dir, write_json


def main() -> int:
    c = INDmoneyWebClient()
    folder = snapshot_dir()
    print(f"snapshot folder: {folder}\n")

    calls = [
        ("tax_report_FY2025_26", lambda: c.tax_report(fy="2025-26")),
        ("tax_report_FY2024_25", lambda: c.tax_report(fy="2024-25")),
        ("tax_report_FY2026_27", lambda: c.tax_report(fy="2026-27")),
        ("us_dashboard", lambda: c.us_dashboard()),
        ("us_holdings", lambda: c.us_holdings(limit=100)),
        ("us_transactions", lambda: c.us_transactions(limit=100)),
        ("us_statements_2026", lambda: c.us_statements("2026-01-01", "2026-12-31")),
        ("us_fund_transfers", lambda: c.us_fund_transfers(limit=100)),
        ("us_indices", lambda: c.us_indices()),
    ]

    ok = fail = 0
    for name, fn in calls:
        try:
            r = fn()
            write_json(folder, name, r)
            size = len(json.dumps(r, default=str))
            print(f"  ok    {name:30s}  ({size:,} bytes)")
            ok += 1
        except Exception as e:
            print(f"  FAIL  {name:30s}  {e}")
            fail += 1
            traceback.print_exc(limit=1)

    print(f"\nDone. ok={ok}  fail={fail}  -> {folder}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
