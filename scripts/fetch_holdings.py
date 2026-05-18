"""Fetch demat equity holdings -> data/raw/<ts>/holdings.json."""
from __future__ import annotations

import json
import sys

from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    client = INDstocksClient()
    payload = client.holdings()
    folder = snapshot_dir()
    path = write_json(folder, "holdings", payload)
    print(json.dumps(payload, indent=2, default=str))
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
