"""Compute lifetime profit + cash flow + per-stock breakdown from INDmoney web APIs.

Data sources (all live):
    /vyapar-backoffice/wallet/transactions  - every wallet movement ever (216 rows)
    /vyapar-backoffice/pnl/data per (segment, FY) - realized P&L per segment

Output:
    - Console summary: bottom-line numbers + per-FY × segment grid
    - reports/trade_history.xlsx with 3 sheets:
        * Wallet Ledger - every txn with running balance
        * P&L by FY - matrix
        * Per-Stock Delivery - sum of buy/sell amounts per stock
"""
from __future__ import annotations
import json, sys
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.formatting.rule import CellIsRule

from lib import INDmoneyWebClient, snapshot_dir, write_json


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPORTS_DIR = PROJECT_ROOT / "reports"


# Buckets for wallet txn_type classification
EXTERNAL_IN  = {"DEPOSIT"}
EXTERNAL_OUT = {"WITHDRAW", "QUARTERLY PAYOUT", "MONTHLY PAYOUT", "NON TRADED PAYOUT"}
TRADE_BUY    = {"DELIVERY TRADE BUY"}
TRADE_SELL   = {"DELIVERY TRADE SELL"}
INTRADAY_PNL = {"INTRADAY"}
FNO_PNL      = {"FNO TRADES"}
MTF_CHARGES  = {"MTF INTEREST CHARGES", "MTF PLEDGE CHARGES", "MTF UNPLEDGE CHARGES"}
OTHER_CHARGE = {"SQUARE OFF CHARGES"}


def _signed_amount(row: dict) -> float:
    """Return a positive amount for money_direction=in, negative for out."""
    amt = float(row.get("amount") or 0)
    direction = (row.get("money_direction") or "").lower()
    if direction == "out":
        return -abs(amt)
    return abs(amt)


def main() -> int:
    c = INDmoneyWebClient()
    folder = snapshot_dir()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Wallet — lifetime
    wallet = c.vyapar_wallet_transactions(limit=500)
    write_json(folder, "wallet_transactions_lifetime", wallet)
    rows = wallet.get("wallet_transactions", []) if isinstance(wallet, dict) else []
    print(f"Pulled {len(rows)} lifetime wallet transactions")

    # Sort oldest -> newest for chronological walk
    rows_sorted = sorted(rows, key=lambda r: r.get("txn_time", ""))

    # 1b. Load current holdings (for cost-basis reconciliation in per-stock P&L)
    current_cost_basis = {}  # symbol -> cost basis still held
    raw_root = PROJECT_ROOT / "data" / "raw"
    if raw_root.exists():
        # Use rglob to find every holdings.json across all snapshots
        for hpath in sorted(raw_root.rglob("holdings.json"), key=lambda p: p.parent.name, reverse=True):
            try:
                hp = json.loads(hpath.read_text(encoding="utf-8"))
                hrows = hp.get("data") if isinstance(hp, dict) else None
                if isinstance(hrows, list) and hrows:
                    for hh in hrows:
                        sym = hh.get("symbol") or ""
                        qty = float(hh.get("total_qty") or 0)
                        avg = float(hh.get("avg_price") or 0)
                        if qty > 0:
                            current_cost_basis[sym] = qty * avg
                    if current_cost_basis:
                        print(f"  loaded current holdings from {hpath.parent.name}: {sorted(current_cost_basis.keys())}")
                        break
            except Exception:
                continue
    if not current_cost_basis:
        print("  (no current holdings found — all per-stock P&L computed as fully realized)")

    # 2. P&L per (FY, segment)
    FYS = [
        ("2024-25", "2024-04-01", "2025-03-31"),
        ("2025-26", "2025-04-01", "2026-03-31"),
        ("2026-27", "2026-04-01", "2027-03-31"),
    ]
    SEGS = ("delivery", "intraday", "fno")
    pnl_grid = {}
    for fy_label, fd, td in FYS:
        for seg in SEGS:
            r = c.vyapar_pnl(segment=seg, pnl_type="yearly", from_date=fd, to_date=td)
            write_json(folder, f"pnl_{seg}_FY{fy_label}", r)
            traded = r.get("has_traded", False)
            pnl_grid[(fy_label, seg)] = {
                "traded": traded,
                "pnl": float(r.get("total_realized_pnl", 0) or 0),
                "charges": r.get("trade_charges", {}) or {},
                "top_stock": r.get("max_profit_stock", {}) or {},
            }

    # ----- 3. Categorize wallet rows -----
    deposits = withdrawals = payouts = 0.0
    deposits_n = withdrawals_n = payouts_n = 0
    intraday_credits_in = intraday_debits_out = 0.0
    fno_in = fno_out = 0.0
    mtf_cost = 0.0
    other_cost = 0.0
    delivery_buy_total = delivery_sell_total = 0.0

    # Per-stock aggregation (DELIVERY only — buys are - , sells are +)
    per_stock = defaultdict(lambda: {"buy": 0.0, "sell": 0.0, "buy_n": 0, "sell_n": 0,
                                      "buy_events": [], "sell_events": []})

    for r in rows_sorted:
        t = r.get("txn_type", "")
        amt = abs(float(r.get("amount") or 0))
        direction = (r.get("money_direction") or "").lower()
        if t in EXTERNAL_IN:
            deposits += amt; deposits_n += 1
        elif t in EXTERNAL_OUT:
            if t == "WITHDRAW":
                withdrawals += amt; withdrawals_n += 1
            else:
                payouts += amt; payouts_n += 1
        elif t in TRADE_BUY:
            delivery_buy_total += amt
            stock = r.get("source") or "?"
            per_stock[stock]["buy"] += amt
            per_stock[stock]["buy_n"] += 1
            per_stock[stock]["buy_events"].append((r.get("txn_time", ""), amt))
        elif t in TRADE_SELL:
            delivery_sell_total += amt
            stock = r.get("source") or "?"
            per_stock[stock]["sell"] += amt
            per_stock[stock]["sell_n"] += 1
            per_stock[stock]["sell_events"].append((r.get("txn_time", ""), amt))
        elif t in INTRADAY_PNL:
            if direction == "in":
                intraday_credits_in += amt
            else:
                intraday_debits_out += amt
        elif t in FNO_PNL:
            if direction == "in":
                fno_in += amt
            else:
                fno_out += amt
        elif t in MTF_CHARGES:
            mtf_cost += amt
        elif t in OTHER_CHARGE:
            other_cost += amt

    # ----- 4. Console summary -----
    print("\n" + "=" * 78)
    print("EXTERNAL CASH FLOW (lifetime — money in/out of your trading wallet)")
    print("=" * 78)
    print(f"  Deposits from bank      ({deposits_n:>3d} txns)  Rs {deposits:>14,.2f}")
    print(f"  Withdrawals to bank     ({withdrawals_n:>3d} txns)  Rs {withdrawals:>14,.2f}")
    print(f"  Quarterly/Monthly payouts ({payouts_n:>3d} txns)  Rs {payouts:>14,.2f}")
    print(f"  {'-' * 60}")
    print(f"  NET MONEY YOU PUT IN (deposits - withdrawals - payouts):")
    print(f"                                     Rs {deposits - withdrawals - payouts:>14,.2f}")

    print("\n" + "=" * 78)
    print("REALIZED P&L by FY × segment (from /pnl/data — broker-computed)")
    print("=" * 78)
    print(f"  {'FY':<10s} {'Delivery':>15s} {'Intraday':>15s} {'F&O':>12s} {'Total':>15s}")
    grand_total = 0.0
    by_segment = {seg: 0.0 for seg in SEGS}
    total_charges = 0.0
    for fy_label, _, _ in FYS:
        fy_total = 0.0
        cells = []
        for seg in SEGS:
            cell = pnl_grid[(fy_label, seg)]
            if cell["traded"]:
                cells.append(cell["pnl"])
                fy_total += cell["pnl"]
                by_segment[seg] += cell["pnl"]
                ch = cell["charges"]
                # exclude actual_brokerage (it's already counted in eq_charges)
                total_charges += sum(float(v or 0) for k, v in ch.items() if k != "actual_brokerage")
            else:
                cells.append(None)
        if fy_total != 0:
            d = f"{cells[0]:>15,.2f}" if cells[0] is not None else f"{'-':>15s}"
            i = f"{cells[1]:>15,.2f}" if cells[1] is not None else f"{'-':>15s}"
            f = f"{cells[2]:>12,.2f}" if cells[2] is not None else f"{'-':>12s}"
            print(f"  FY {fy_label}  {d} {i} {f} {fy_total:>15,.2f}")
            grand_total += fy_total
    print(f"  {'-'*78}")
    print(f"  {'LIFETIME':<10s} {by_segment['delivery']:>15,.2f} {by_segment['intraday']:>15,.2f} "
          f"{by_segment['fno']:>12,.2f} {grand_total:>15,.2f}")

    print("\n" + "=" * 78)
    print("CHARGES & COSTS (lifetime)")
    print("=" * 78)
    print(f"  Trade charges (brokerage+STT+SEBI+etc): Rs {total_charges:>14,.2f}")
    print(f"  MTF charges (interest+pledge+unpledge): Rs {mtf_cost:>14,.2f}")
    print(f"  Other (auto square-off):                Rs {other_cost:>14,.2f}")
    total_cost = total_charges + mtf_cost + other_cost
    print(f"  TOTAL COSTS                             Rs {total_cost:>14,.2f}")

    net_profit = grand_total - total_cost
    print("\n" + "=" * 78)
    print("BOTTOM LINE")
    print("=" * 78)
    print(f"  Lifetime gross realized profit:    Rs {grand_total:>14,.2f}")
    print(f"  Lifetime total costs:              Rs {total_cost:>14,.2f}")
    print(f"  Lifetime NET realized profit:      Rs {net_profit:>14,.2f}")
    print(f"  Lifetime DEPOSITS:                 Rs {deposits:>14,.2f}  ({deposits_n} txns)")
    print(f"  Lifetime WITHDRAWALS to bank:      Rs {withdrawals:>14,.2f}  ({withdrawals_n} txns)")
    print(f"  Lifetime AUTO-PAYOUTS to bank:     Rs {payouts:>14,.2f}  ({payouts_n} txns)")
    print(f"  Money currently in trading wallet: Rs {deposits - withdrawals - payouts + net_profit:>14,.2f}")
    print(f"  (verify against /funds.sod_balance — small diff = open positions or pending settlement)")

    # ----- 5. Excel report -----
    out = REPORTS_DIR / "trade_history.xlsx"
    wb = Workbook()

    # Sheet 1: Wallet Ledger
    ws = wb.active
    ws.title = "Wallet Ledger"
    cols = ["Date", "Time", "Type", "Stock/Source", "Direction", "Amount",
            "Running Wallet", "Narration", "ID"]
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="305496")
    border = Border(*[Side(style="thin", color="DDDDDD")] * 4)
    for i, h in enumerate(cols, 1):
        c_ = ws.cell(row=1, column=i, value=h)
        c_.font = header_font; c_.fill = header_fill
        c_.alignment = Alignment(horizontal="center", vertical="center")
        c_.border = border

    running = 0.0
    for r_i, row in enumerate(rows_sorted, 2):
        signed = _signed_amount(row)
        running += signed
        vals = [
            row.get("txn_date", ""), row.get("txn_time", "")[-8:],
            row.get("txn_type", ""), row.get("source", "") or "—",
            row.get("money_direction", ""), signed, running,
            row.get("narration", ""), row.get("id", ""),
        ]
        for c_i, v in enumerate(vals, 1):
            cell = ws.cell(row=r_i, column=c_i, value=v)
            cell.border = border
            if c_i in (6, 7):
                cell.number_format = "#,##0.00"
    widths = [12, 10, 26, 28, 10, 14, 16, 30, 30]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"

    last_data_row = len(rows_sorted) + 1
    green = PatternFill("solid", fgColor="C6EFCE")
    red = PatternFill("solid", fgColor="FFC7CE")
    for col in (6,):
        rng = f"{get_column_letter(col)}2:{get_column_letter(col)}{last_data_row}"
        ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=green))
        ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=red))

    # Sheet 2: P&L by FY
    ws2 = wb.create_sheet("P&L by FY")
    cols2 = ["FY", "Delivery", "Intraday", "F&O", "Total", "Top Stock", "Top Stock P&L"]
    for i, h in enumerate(cols2, 1):
        c_ = ws2.cell(row=1, column=i, value=h)
        c_.font = header_font; c_.fill = header_fill
        c_.alignment = Alignment(horizontal="center"); c_.border = border
    r_i = 2
    for fy_label, _, _ in FYS:
        d = pnl_grid[(fy_label, "delivery")]
        i_ = pnl_grid[(fy_label, "intraday")]
        f = pnl_grid[(fy_label, "fno")]
        if not (d["traded"] or i_["traded"] or f["traded"]):
            continue
        tot = (d["pnl"] if d["traded"] else 0) + (i_["pnl"] if i_["traded"] else 0) + (f["pnl"] if f["traded"] else 0)
        top = max((d, i_, f), key=lambda x: x.get("top_stock", {}).get("amount", 0) or 0)
        top_stock = top.get("top_stock", {})
        vals = [fy_label, d["pnl"], i_["pnl"], f["pnl"], tot,
                top_stock.get("stock_name", ""), top_stock.get("amount", 0)]
        for c_i, v in enumerate(vals, 1):
            cell = ws2.cell(row=r_i, column=c_i, value=v)
            cell.border = border
            if c_i in (2, 3, 4, 5, 7):
                cell.number_format = "#,##0.00"
        r_i += 1
    # Lifetime row
    vals = ["LIFETIME", by_segment["delivery"], by_segment["intraday"], by_segment["fno"], grand_total, "", ""]
    for c_i, v in enumerate(vals, 1):
        cell = ws2.cell(row=r_i, column=c_i, value=v)
        cell.font = Font(bold=True); cell.border = border
        if c_i in (2, 3, 4, 5):
            cell.number_format = "#,##0.00"
    for i, w in enumerate([10, 14, 14, 14, 14, 28, 16], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    # Sheet 3: Per-Stock Realized P&L (FIFO cash-basis with current-holdings reconciliation)
    ws3 = wb.create_sheet("Per-Stock P&L")
    cols3 = ["Stock", "Buys (#)", "Bought (Rs)", "Sells (#)", "Sold (Rs)",
             "Still Held Cost", "Realized P&L", "Status"]
    for i, h in enumerate(cols3, 1):
        c_ = ws3.cell(row=1, column=i, value=h)
        c_.font = header_font; c_.fill = header_fill
        c_.alignment = Alignment(horizontal="center"); c_.border = border

    # Match stock name from wallet -> symbol in holdings for cost-basis lookup
    # Wallet uses "Vedanta", "Power Grid", etc. Holdings uses symbols like "VEDL", "POWERGRID".
    # We do a best-effort fuzzy match.
    def find_cost_basis(stock_name: str) -> float:
        # Try exact match by lowercase comparison or substring
        if not current_cost_basis:
            return 0.0
        # Lowercase + remove spaces/punctuation
        norm = stock_name.lower().replace(" ", "").replace("-", "").replace("&", "")
        for sym, cost in current_cost_basis.items():
            sym_norm = sym.lower().replace(" ", "")
            if sym_norm in norm or norm.startswith(sym_norm[:4]):
                return cost
        # Heuristic by common name
        name_to_sym = {
            "vedanta": "VEDL", "powergrid": "POWERGRID", "coalindia": "COALINDIA",
            "ongc": "ONGC", "kaynes": "KAYNES", "avipolymers": "AVIPOLY",
            "ircon": "IRCON", "rec": "RECLTD",
        }
        for key, sym in name_to_sym.items():
            if key in norm and sym in current_cost_basis:
                return current_cost_basis[sym]
        return 0.0

    # Compute realized P&L per stock:
    #   realized = sells_total - (buys_total - still_held_cost_basis)
    # If user no longer holds the stock, still_held_cost_basis = 0
    # If they do hold it, the still-held cost is preserved (not counted as realized).
    items = []
    for stock, agg in per_stock.items():
        still_held = find_cost_basis(stock)
        realized = agg["sell"] - (agg["buy"] - still_held)
        items.append((stock, agg, still_held, realized))

    # Sort by realized P&L descending
    items.sort(key=lambda x: -x[3])

    r_i = 2
    total_realized_per_stock = 0.0
    for stock, agg, still_held, realized in items:
        if agg["buy_n"] == 0 and agg["sell_n"] == 0:
            continue
        if still_held > 0:
            status = "Still holding (P&L on closed portion)"
        elif agg["sell"] > 0 and agg["buy"] > 0:
            status = "Closed (full round-trip)"
        elif agg["buy"] > 0:
            status = "Open (no sells yet)"
        else:
            status = "Sells without buys (data gap)"
        vals = [stock, agg["buy_n"], agg["buy"], agg["sell_n"], agg["sell"],
                still_held, realized, status]
        for c_i, v in enumerate(vals, 1):
            cell = ws3.cell(row=r_i, column=c_i, value=v)
            cell.border = border
            if c_i in (3, 5, 6, 7):
                cell.number_format = "#,##0.00"
        total_realized_per_stock += realized
        r_i += 1

    # Total row
    total_row = r_i
    ws3.cell(row=total_row, column=1, value="TOTAL").font = Font(bold=True)
    for c_i in (2, 3, 4, 5, 6, 7):
        ws3.cell(row=total_row, column=c_i, value="").border = border
    ws3.cell(row=total_row, column=7, value=total_realized_per_stock).number_format = "#,##0.00"
    ws3.cell(row=total_row, column=7).font = Font(bold=True)

    last_stock_row = r_i - 1
    rng = f"G2:G{last_stock_row}"
    ws3.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=green))
    ws3.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=red))
    for i, w in enumerate([28, 8, 16, 8, 16, 18, 18, 32], 1):
        ws3.column_dimensions[get_column_letter(i)].width = w
    ws3.freeze_panes = "A2"

    # Sheet 4: Summary
    ws4 = wb.create_sheet("Summary", 0)  # first sheet
    bold = Font(bold=True, size=12)
    sec = [
        ("LIFETIME PROFIT/LOSS", ""),
        ("Gross realized profit", grand_total),
        ("  Delivery", by_segment["delivery"]),
        ("  Intraday", by_segment["intraday"]),
        ("  F&O", by_segment["fno"]),
        ("Total costs", -total_cost),
        ("  Trade charges (brokerage/STT/etc)", -total_charges),
        ("  MTF charges", -mtf_cost),
        ("  Other charges", -other_cost),
        ("NET REALIZED PROFIT", net_profit),
        ("", ""),
        ("LIFETIME CASH FLOWS", ""),
        (f"Deposits ({deposits_n} txns)", deposits),
        (f"Withdrawals ({withdrawals_n} txns)", -withdrawals),
        (f"Auto-payouts ({payouts_n} txns)", -payouts),
        ("Net cash you put in", deposits - withdrawals - payouts),
        ("", ""),
        ("CURRENT", ""),
        ("Implied wallet balance", deposits - withdrawals - payouts + net_profit),
        ("(Verify against /funds.sod_balance)", ""),
    ]
    for i, (k, v) in enumerate(sec, 1):
        a = ws4.cell(row=i, column=1, value=k)
        b = ws4.cell(row=i, column=2, value=v if v != "" else None)
        if k.isupper() and k.strip():
            a.font = bold
        if isinstance(v, (int, float)):
            b.number_format = "#,##0.00"
            if v > 0:
                b.fill = green
            elif v < 0:
                b.fill = red
    ws4.column_dimensions["A"].width = 42
    ws4.column_dimensions["B"].width = 22

    wb.save(out)
    print(f"\n-> Excel report: {out}")
    print(f"-> Raw JSONs:    {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
