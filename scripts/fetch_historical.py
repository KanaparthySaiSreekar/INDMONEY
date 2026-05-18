"""Fetch OHLCV historical bars.

INDstocks documents lookback ceilings per interval:
    sub-minute (1s..15s)  : 1 day
    minute (1m..30m)      : 7 days
    hourly (1h, 4h)       : 14 days
    daily / weekly / mo   : ~1 year

Use this regularly to backfill older bars locally — once fetched they
live in data/raw/<ts>/historical_<scrip>_<interval>.json forever.

Usage:
    python scripts/fetch_historical.py NSE_3045 --interval 1d --days 365
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scrip", help="Scrip code, e.g. NSE_3045")
    ap.add_argument("--interval", default="1d")
    ap.add_argument("--days", type=int, default=365, help="Lookback in days from now")
    args = ap.parse_args()

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=args.days)
    to_s = int(end.timestamp())
    from_s = int(start.timestamp())

    client = INDstocksClient()
    payload = client.historical(args.scrip, args.interval, from_s, to_s)
    folder = snapshot_dir()
    path = write_json(folder, f"historical_{args.scrip}_{args.interval}", payload)
    print(json.dumps(payload, indent=2, default=str)[:2000])
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
