"""Fetch wallet / funds snapshot -> data/raw/<ts>/funds.json.

Surfaces: sod_balance, withdrawal_balance, funds_added (today),
funds_withdrawn (today), realized_pnl, unrealized_pnl, brokerage,
eq_charges, fno_charges, and segment-wise available balance.
"""
from __future__ import annotations
import json, sys
from lib import INDstocksClient, snapshot_dir, write_json


def main() -> int:
    client = INDstocksClient()
    payload = client.funds()
    folder = snapshot_dir()
    path = write_json(folder, "funds", payload)
    print(json.dumps(payload, indent=2, default=str))
    print(f"\n-> saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
