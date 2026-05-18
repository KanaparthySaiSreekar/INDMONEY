"""Fetch trade book for equity + derivative segments.

Writes per-segment JSON to data/raw/<ts>/trade_book_<segment>.json AND
appends new rows into the canonical ledger data/trades/trades.parquet.
"""
from __future__ import annotations

import sys

from lib import INDstocksClient, snapshot_dir, write_json, append_trades


SEGMENTS = ("EQUITY", "DERIVATIVE")


def main() -> int:
    client = INDstocksClient()
    folder = snapshot_dir()
    grand_total = 0
    for seg in SEGMENTS:
        payload = client.trade_book(segment=seg)
        write_json(folder, f"trade_book_{seg}", payload)
        added = append_trades(payload, segment=seg)
        grand_total += added
        print(f"[{seg}] saved snapshot, +{added} new rows in ledger")
    print(f"\n-> snapshot folder: {folder}")
    print(f"-> total new ledger rows: {grand_total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
