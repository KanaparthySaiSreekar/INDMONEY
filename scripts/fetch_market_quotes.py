"""Fetch market quotes for a list of scrip codes.

Usage:
    python scripts/fetch_market_quotes.py NSE_3045 NSE_2885 --mode full
"""
from __future__ import annotations

import argparse
import json
import sys

from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scrips", nargs="+", help="Scrip codes, e.g. NSE_3045 BSE_500325")
    ap.add_argument("--mode", choices=["full", "ltp", "depth"], default="full")
    args = ap.parse_args()

    client = INDstocksClient()
    method = {"full": client.quotes_full, "ltp": client.quotes_ltp, "depth": client.quotes_depth}[args.mode]
    payload = method(args.scrips)

    folder = snapshot_dir()
    path = write_json(folder, f"quotes_{args.mode}", payload)
    print(json.dumps(payload, indent=2, default=str))
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
