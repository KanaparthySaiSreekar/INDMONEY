"""INDmoney wealth-app web client.

Targets the three Kong-gateway hosts discovered by SPA inspection:
    apixt-in.indmoney.com  -> Indian stock broker services
    apixt-fz.indmoney.com  -> Foreign assets, tax reports, US stocks
    apixt-iw.indmoney.com  -> Wealth, profile, payments, MF, goals, insurance

These services do NOT accept the INDstocks API JWT (audience mismatch).
They require a token issued by the indmoney.com login flow — set it in
.env as INDMONEY_WEB_TOKEN (see .env.example for extraction steps).

This client uses the standard Authorization header (raw token, same as
INDstocks). Origin/Referer/User-Agent are set to look like the SPA so
CloudFlare and Kong don't reject the request.
"""
from __future__ import annotations
import os, logging
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOG_PATH = PROJECT_ROOT / "data" / "raw" / "indmoney_web.log"

HOSTS = {
    "in": "https://apixt-in.indmoney.com",
    "fz": "https://apixt-fz.indmoney.com",
    "iw": "https://apixt-iw.indmoney.com",
}


class IndmoneyWebAPIError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"INDmoney web API {status} on {url}: {body[:300]}")
        self.status = status
        self.body = body
        self.url = url


def _build_logger() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("indmoney_web")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(fh)
    return log


class INDmoneyWebClient:
    def __init__(self, token: str | None = None):
        load_dotenv(PROJECT_ROOT / ".env")
        self.token = (token or os.getenv("INDMONEY_WEB_TOKEN", "")).strip()
        if not self.token:
            raise RuntimeError(
                "INDMONEY_WEB_TOKEN missing. See .env.example for how to extract it "
                "from your browser session at https://www.indmoney.com"
            )
        self._session = requests.Session()
        bearer = self.token if self.token.startswith("Bearer ") else f"Bearer {self.token}"
        self._session.headers.update({
            "Authorization": bearer,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://www.indstocks.com",
            "Referer": "https://www.indstocks.com/",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/148.0.0.0 Safari/537.36"
            ),
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "cross-site",
            "sec-fetch-dest": "empty",
            "platform": "web",
        })
        self._log = _build_logger()

    def _request(self, host_key: str, method: str, path: str, params=None, json=None,
                 origin: str = "indstocks") -> Any:
        """origin: 'indstocks' (default — vyapar-backoffice, profilex, tax-report)
                   'indmoney'  (required for /us-stocks-ext/*, /us-stock-broker/*)
        """
        if host_key not in HOSTS:
            raise ValueError(f"unknown host_key {host_key!r}; expected one of {list(HOSTS)}")
        url = HOSTS[host_key] + path

        # Per-request header overrides (Origin/Referer differ for US services)
        headers = {}
        if origin == "indmoney":
            headers["Origin"] = "https://www.indmoney.com"
            headers["Referer"] = "https://www.indmoney.com/"
            headers["sec-fetch-site"] = "same-site"

        try:
            r = self._session.request(method, url, params=params, json=json,
                                       headers=headers, timeout=30)
        except requests.RequestException as e:
            self._log.warning("network error %s %s: %s", method, url, e)
            raise
        self._log.info("%s %s -> %s", method, url, r.status_code)
        if r.status_code == 401 or (r.status_code == 400 and "auth token" in r.text.lower()):
            raise IndmoneyWebAPIError(r.status_code, r.text, url)
        if r.status_code >= 400:
            raise IndmoneyWebAPIError(r.status_code, r.text, url)
        try:
            return r.json()
        except ValueError:
            return {"_raw": r.text}

    def get(self, host_key: str, path: str, params=None, origin: str = "indstocks") -> Any:
        return self._request(host_key, "GET", path, params=params, origin=origin)

    def post(self, host_key: str, path: str, json=None, origin: str = "indstocks") -> Any:
        return self._request(host_key, "POST", path, json=json, origin=origin)

    # ---- Discovered endpoint families (best-guess paths from SPA inspection) ----
    # These will need refinement once we have a working token and can probe
    # for the real path under each service prefix.

    # Indian stock broker (apixt-in)
    def isb_dashboard(self) -> Any:
        return self.get("in", "/indian-stock-broker/catalog/v1/dashboard")

    def isb_holdings(self) -> Any:
        return self.get("in", "/indian-stock-broker/equity/v1/holdings")

    def isb_transactions(self, from_date: str | None = None, to_date: str | None = None) -> Any:
        params = {k: v for k, v in {"from_date": from_date, "to_date": to_date}.items() if v}
        return self.get("in", "/indian-stock-broker/equity/v1/transactions", params=params or None)

    def isb_orders(self) -> Any:
        return self.get("in", "/indian-stock-broker/equity/v1/orders")

    # Tax / P&L (apixt-fz) — VERIFIED working
    def tax_report(self, fy: str | None = None) -> Any:
        """Tax Centre widget data. fy = '2024-25', '2025-26', etc."""
        params = {"financial_year": fy} if fy else None
        return self.get("fz", "/ind-filer/public/api/v1/dweb/tax-report", params=params)

    # US stocks (apixt-fz) — VERIFIED working, requires Origin: indmoney.com
    def us_holdings(self, page: int = 1, limit: int = 100) -> Any:
        """US demat holdings (DriveWealth). Returns paginated holdings list."""
        return self.get("fz", "/us-stocks-ext/api/v1/stocks/dw/user/account/holdings/",
                        params={"page": page, "limit": limit}, origin="indmoney")

    def us_transactions(self, page: int = 1, limit: int = 100, identifier: str = "CT") -> Any:
        """US transactions widget. identifier=CT for completed transactions."""
        return self.get("fz", "/us-stocks-ext/api/v3/getTransactionsPageWidget/",
                        params={"identifier": identifier, "page": page, "limit": limit},
                        origin="indmoney")

    def us_dashboard(self) -> Any:
        """US stocks dashboard masthead widget."""
        return self.get("fz", "/us-stocks-ext/api/v1/usstocks/widget/us-stocks/dashboard/masthead",
                        origin="indmoney")

    def us_statements(self, from_date: str, to_date: str, statement_type: str = "statement") -> Any:
        """US account statements (DriveWealth)."""
        return self.get("fz", "/us-stocks-ext/api/v3/equity/dw/account/statements",
                        params={"from": from_date, "to": to_date, "type": statement_type},
                        origin="indmoney")

    def us_fund_transfers(self, page: int = 1, limit: int = 100) -> Any:
        """US fund transfers (LRS deposits/withdrawals)."""
        return self.get("fz", "/us-stocks-ext/api/version/fund-transfer/transactionsForWeb/",
                        params={"page": page, "limit": limit}, origin="indmoney")

    def us_indices(self) -> Any:
        """US market indices (Dow, S&P, Nasdaq) — live."""
        return self.get("fz", "/us-stock-broker/us/catalog/indices",
                        params={"segment": "cash", "mkt-status-required": "true",
                                "require_live_feed": "true"}, origin="indmoney")

    # Wealth / payments / profile (apixt-iw)
    def profile(self) -> Any:
        return self.get("iw", "/profilex-public/api/v3/userprofile/profile/")

    # --- Vyapar back office (apixt-in) — verified working ---
    def vyapar_pnl(self, segment: str = "delivery", pnl_type: str = "yearly",
                   from_date: str | None = None, to_date: str | None = None) -> Any:
        """segment: delivery | intraday | fno. pnl_type: yearly | monthly."""
        params = {"response_format": "json", "segment": segment, "pnl_type": pnl_type}
        if from_date: params["from_date"] = from_date
        if to_date: params["to_date"] = to_date
        return self.get("in", "/vyapar-backoffice/pnl/data", params=params)

    def vyapar_wallet_transactions(self, limit: int = 500) -> Any:
        """Lifetime wallet ledger. limit=500 is enough — observed cap ~216 rows."""
        return self.get("in", "/vyapar-backoffice/wallet/transactions",
                        params={"response_format": "json", "limit": limit})

    def wallet_balance(self) -> Any:
        return self.get("iw", "/payments/v1/balance")

    def wallet_transactions(self, from_date: str | None = None, to_date: str | None = None) -> Any:
        params = {k: v for k, v in {"from_date": from_date, "to_date": to_date}.items() if v}
        return self.get("iw", "/payments/v1/transactions", params=params or None)

    def mf_holdings(self) -> Any:
        return self.get("iw", "/mf-ext/api/v1/holdings")
