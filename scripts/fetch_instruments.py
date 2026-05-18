"""Download instrument master CSVs (equity + fno) to data/raw/<ts>/."""
from __future__ import annotations
import sys
from lib import INDstocksClient, snapshot_dir
from pathlib import Path


def main() -> int:
    client = INDstocksClient()
    folder = snapshot_dir()
    for source in ("equity", "fno"):
        payload = client.instruments(source=source)
        body = payload.get("_raw") if isinstance(payload, dict) and "_raw" in payload else str(payload)
        out = folder / f"instruments_{source}.csv"
        out.write_text(body, encoding="utf-8")
        print(f"  ok    instruments_{source}  -> {out}  ({len(body):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
