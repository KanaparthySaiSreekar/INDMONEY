"""One-shot snapshot driver.

Pulls profile, holdings, positions, order book, trade books (equity + derivative)
into a single timestamped folder under data/raw/, and appends new trades into
the canonical ledger. Run this as the daily/weekly refresh.
"""
from __future__ import annotations

import sys
import traceback

from lib import INDstocksClient, snapshot_dir, write_json, append_trades


def main() -> int:
    client = INDstocksClient()
    folder = snapshot_dir()
    print(f"snapshot folder: {folder}\n")

    steps = [
        ("profile", lambda: client.profile()),
        ("funds", lambda: client.funds()),
        ("holdings", lambda: client.holdings()),
        ("positions", lambda: client.positions()),
        ("order_book", lambda: client.order_book()),
    ]

    errors = 0
    for name, fn in steps:
        try:
            payload = fn()
            write_json(folder, name, payload)
            print(f"  ok    {name}")
        except Exception as e:
            errors += 1
            print(f"  FAIL  {name}: {e}")
            traceback.print_exc(limit=1)

    trade_total = 0
    for seg in ("EQUITY", "DERIVATIVE"):
        try:
            payload = client.trade_book(segment=seg)
            write_json(folder, f"trade_book_{seg}", payload)
            added = append_trades(payload, segment=seg)
            trade_total += added
            print(f"  ok    trade_book_{seg} (+{added} ledger rows)")
        except Exception as e:
            errors += 1
            print(f"  FAIL  trade_book_{seg}: {e}")
            traceback.print_exc(limit=1)

    # Live quotes for held symbols (so the trade history shows current MTM)
    try:
        h_payload = client.holdings()
        rows = h_payload.get("data") if isinstance(h_payload, dict) else None
        if isinstance(rows, list) and rows:
            scrips = []
            for r in rows:
                sec = r.get("security_id") or r.get("securityId")
                if sec:
                    scrips.append(f"NSE_{sec}")
            if scrips:
                q = client.quotes_full(scrips)
                write_json(folder, "quotes_full_holdings", q)
                print(f"  ok    quotes_full_holdings ({len(scrips)} scrips)")
    except Exception as e:
        errors += 1
        print(f"  FAIL  quotes_full_holdings: {e}")

    print(f"\nDone. snapshot={folder}  new_trades={trade_total}  errors={errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
