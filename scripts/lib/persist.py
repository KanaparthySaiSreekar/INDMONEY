"""Persistence helpers: timestamped JSON snapshots + append-only trade ledger."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
TRADES_DIR = DATA_DIR / "trades"
TRADES_FILE = TRADES_DIR / "trades.parquet"


def snapshot_dir(now: datetime | None = None) -> Path:
    """Create (and return) a fresh timestamped folder under data/raw/."""
    now = now or datetime.now(timezone.utc)
    folder = RAW_DIR / now.strftime("%Y-%m-%dT%H%M%SZ")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_json(folder: Path, name: str, payload: Any) -> Path:
    """Write payload as <name>.json inside folder. Returns the file path."""
    path = folder / f"{name}.json"
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str, ensure_ascii=False)
    return path


def _flatten_trade_book(payload: Any, segment: str) -> pd.DataFrame:
    """Normalise the trade_book response into a flat DataFrame.

    The exact response shape can vary; we look for a list under common keys
    and fall back to the payload itself if it is already a list.
    """
    if isinstance(payload, dict):
        for key in ("data", "trades", "trade_book", "result"):
            if key in payload and isinstance(payload[key], list):
                rows = payload[key]
                break
        else:
            rows = []
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []

    if not rows:
        return pd.DataFrame()

    df = pd.json_normalize(rows)
    df["_segment"] = segment
    df["_ingested_at"] = datetime.now(timezone.utc).isoformat()
    return df


def append_trades(payload: Any, segment: str) -> int:
    """Append new trades into data/trades/trades.parquet, deduped.

    Returns the number of new rows actually added.
    """
    new_df = _flatten_trade_book(payload, segment)
    if new_df.empty:
        return 0

    TRADES_DIR.mkdir(parents=True, exist_ok=True)
    if TRADES_FILE.exists():
        existing = pd.read_parquet(TRADES_FILE)
        combined = pd.concat([existing, new_df], ignore_index=True)
    else:
        existing = pd.DataFrame()
        combined = new_df

    dedupe_keys = [c for c in ("order_id", "trade_id", "exchange_order_id", "exchange_trade_id") if c in combined.columns]
    if dedupe_keys:
        combined = combined.drop_duplicates(subset=dedupe_keys, keep="first")
    else:
        combined = combined.drop_duplicates(keep="first")

    combined.to_parquet(TRADES_FILE, index=False)
    added = len(combined) - len(existing)
    return max(added, 0)


def read_all_trades() -> pd.DataFrame:
    if not TRADES_FILE.exists():
        return pd.DataFrame()
    return pd.read_parquet(TRADES_FILE)
