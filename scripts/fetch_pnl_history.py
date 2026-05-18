"""Pull full historical P&L from /vyapar-backoffice/pnl/data across all segments.

Saves raw JSON per (segment, pnl_type) combo and prints the summary block.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
from lib import INDmoneyWebClient, snapshot_dir, write_json


SEGMENTS = ("delivery", "intraday", "fno")
GRANS = ("yearly", "monthly")


def main() -> int:
    c = INDmoneyWebClient()
    folder = snapshot_dir()
    print(f"snapshot folder: {folder}\n")

    for seg in SEGMENTS:
        for gran in GRANS:
            try:
                r = c.get("in", "/vyapar-backoffice/pnl/data",
                          params={"response_format": "json",
                                  "segment": seg,
                                  "pnl_type": gran})
                write_json(folder, f"pnl_{seg}_{gran}", r)
                # Trim the chiclets out for a clean summary print
                summary = {k: v for k, v in r.items()
                           if k not in ("yearly_chiclets", "monthly_chiclets")}
                print(f"=== {seg} {gran} ===")
                print(json.dumps(summary, indent=2, default=str)[:4000])
                print()
            except Exception as e:
                print(f"FAIL {seg} {gran}: {e}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
