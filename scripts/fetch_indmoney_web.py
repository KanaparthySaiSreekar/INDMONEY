"""Pull every known apixt-* endpoint into the snapshot, using INDMONEY_WEB_TOKEN.

Run this AFTER setting INDMONEY_WEB_TOKEN in .env (see .env.example for
how to extract it from your browser session at indmoney.com).

For each endpoint we try the best-guess path. 404s are expected on some —
when we get a 200, we capture the response shape and refine the paths
in lib/web_client.py over time.
"""
from __future__ import annotations
import sys, traceback

from lib import INDmoneyWebClient, IndmoneyWebAPIError, snapshot_dir, write_json


CALLS = [
    ("isb_dashboard", lambda c: c.isb_dashboard()),
    ("isb_holdings", lambda c: c.isb_holdings()),
    ("isb_orders", lambda c: c.isb_orders()),
    ("isb_transactions", lambda c: c.isb_transactions()),
    ("tax_report", lambda c: c.tax_report()),
    ("us_holdings", lambda c: c.us_holdings()),
    ("us_transactions", lambda c: c.us_transactions()),
    ("indmoney_profile", lambda c: c.profile()),
    ("wallet_balance", lambda c: c.wallet_balance()),
    ("wallet_transactions", lambda c: c.wallet_transactions()),
    ("mf_holdings", lambda c: c.mf_holdings()),
]


def main() -> int:
    try:
        client = INDmoneyWebClient()
    except RuntimeError as e:
        print(f"FAIL: {e}")
        print("\nFix:")
        print("  1. Open https://www.indmoney.com in a browser, log in.")
        print("  2. F12 -> Network tab -> filter 'apixt'.")
        print("  3. Refresh, click any XHR -> Headers -> copy Authorization value.")
        print("  4. Paste into .env as INDMONEY_WEB_TOKEN=<that value>.")
        return 2

    folder = snapshot_dir()
    print(f"snapshot folder: {folder}\n")

    ok = 0
    fail_auth = 0
    fail_404 = 0
    fail_other = 0

    for name, fn in CALLS:
        try:
            payload = fn(client)
            write_json(folder, f"web_{name}", payload)
            print(f"  ok    {name}")
            ok += 1
        except IndmoneyWebAPIError as e:
            if e.status == 404:
                print(f"  404   {name}  (path needs refinement)")
                fail_404 += 1
            elif e.status in (400, 401, 403) and "auth" in e.body.lower():
                print(f"  AUTH  {name}  -> INDMONEY_WEB_TOKEN invalid/expired")
                fail_auth += 1
            else:
                print(f"  FAIL  {name}  {e.status}  {e.body[:120]}")
                fail_other += 1
        except Exception as e:
            print(f"  ERR   {name}: {e}")
            traceback.print_exc(limit=1)
            fail_other += 1

    print(f"\nDone. ok={ok}  404={fail_404}  auth={fail_auth}  other={fail_other}")
    if fail_auth and not ok:
        print("\nAll calls failed auth. Regenerate INDMONEY_WEB_TOKEN from a fresh browser session.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
