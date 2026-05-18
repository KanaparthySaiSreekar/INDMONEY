import pandas as pd
df = pd.read_excel("reports/trade_history.xlsx", sheet_name="Per-Stock P&L")
pd.set_option("display.max_rows", None)
pd.set_option("display.width", 200)
print(df.to_string(index=False))
realized_col = df["Realized P&L"].dropna()
print()
print(f"Sum of per-stock realized P&L: {realized_col.sum():,.2f}")
print(f"Compare vs broker /pnl/data Delivery lifetime: 192,097.54")
