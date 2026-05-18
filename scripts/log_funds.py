"""Append a deposit or withdrawal row to data/funds_ledger.csv.

The INDstocks API does not expose funds-movement history, so you log it here
as it happens (or backfill from your bank statement). The trade-history
report consumes this file alongside the trade ledger.

Usage:
    python scripts/log_funds.py deposit    25000 --date 2026-05-17 --mode UPI --note "salary buffer"
    python scripts/log_funds.py withdrawal 10000 --date 2026-05-15 --mode NEFT
    python scripts/log_funds.py            # interactive prompt
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import date as date_cls
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LEDGER = PROJECT_ROOT / "data" / "funds_ledger.csv"
HEADER = ["date", "type", "amount", "mode", "note"]


def _ensure_ledger() -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    if not LEDGER.exists() or LEDGER.stat().st_size == 0:
        with LEDGER.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(HEADER)


def _append(row: dict) -> None:
    _ensure_ledger()
    with LEDGER.open("a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=HEADER).writerow(row)


def _interactive() -> dict:
    print("Log a funds movement. Press Ctrl+C to abort.")
    kind = input("Type [deposit/withdrawal]: ").strip().lower()
    if kind not in ("deposit", "withdrawal"):
        raise SystemExit("type must be 'deposit' or 'withdrawal'")
    amount = float(input("Amount (INR): ").strip())
    when = input(f"Date [YYYY-MM-DD, default {date_cls.today().isoformat()}]: ").strip() or date_cls.today().isoformat()
    mode = input("Mode [UPI/NEFT/IMPS/Bank/Other]: ").strip() or "Other"
    note = input("Note (optional): ").strip()
    return {"date": when, "type": kind.upper(), "amount": f"{amount:.2f}", "mode": mode, "note": note}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("type", nargs="?", choices=["deposit", "withdrawal"], help="Movement type")
    ap.add_argument("amount", nargs="?", type=float, help="Amount in INR (positive)")
    ap.add_argument("--date", default=date_cls.today().isoformat(), help="ISO date (default today)")
    ap.add_argument("--mode", default="Other", help="UPI / NEFT / IMPS / Bank / Other")
    ap.add_argument("--note", default="", help="Free-text note")
    args = ap.parse_args()

    if args.type is None or args.amount is None:
        row = _interactive()
    else:
        if args.amount <= 0:
            print("amount must be positive", file=sys.stderr)
            return 2
        row = {
            "date": args.date,
            "type": args.type.upper(),
            "amount": f"{args.amount:.2f}",
            "mode": args.mode,
            "note": args.note,
        }

    _append(row)
    print(f"-> logged {row['type']} of Rs {row['amount']} on {row['date']} ({row['mode']})")
    print(f"   {LEDGER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
