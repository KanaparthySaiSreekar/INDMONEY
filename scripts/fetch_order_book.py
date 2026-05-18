"""Fetch today's order book -> data/raw/<ts>/order_book.json."""
from __future__ import annotations

import json
import sys

from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    client = INDstocksClient()
    payload = client.order_book()
    folder = snapshot_dir()
    path = write_json(folder, "order_book", payload)
    print(json.dumps(payload, indent=2, default=str))
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
