"""Fetch open positions (intraday / F&O / margin) -> data/raw/<ts>/positions.json."""
from __future__ import annotations

import argparse
import json
import sys

from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--segment", choices=["equity", "derivative"], default=None)
    ap.add_argument("--product", choices=["cnc", "intraday", "margin"], default=None)
    args = ap.parse_args()

    client = INDstocksClient()
    payload = client.positions(segment=args.segment, product=args.product)
    folder = snapshot_dir()
    path = write_json(folder, "positions", payload)
    print(json.dumps(payload, indent=2, default=str))
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
