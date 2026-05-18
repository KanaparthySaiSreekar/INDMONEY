"""Fetch user profile (account, funds, margins) and snapshot to data/raw/."""
from __future__ import annotations

import json
import sys

from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    client = INDstocksClient()
    payload = client.profile()
    folder = snapshot_dir()
    path = write_json(folder, "profile", payload)
    print(json.dumps(payload, indent=2, default=str))
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
