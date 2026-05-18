"""Thin INDstocks Trading API client.

Read-only methods only. Order placement endpoints are intentionally omitted —
this project is scoped to portfolio data extraction, tax analytics, and
unified IN+US reporting.

Reference: https://api-docs.indstocks.com
"""
from __future__ import annotations

import os
import time
import logging
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE_URL = "https://api.indstocks.com"
LOG_PATH = PROJECT_ROOT / "data" / "raw" / "api.log"


class INDstocksAPIError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"INDstocks API {status} on {url}: {body[:300]}")
        self.status = status
        self.body = body
        self.url = url


class _TokenBucket:
    """Simple token bucket. Kept well under the documented 100 req/s ceiling."""

    def __init__(self, rate_per_sec: float = 10.0, capacity: float = 10.0):
        self.rate = rate_per_sec
        self.capacity = capacity
        self.tokens = capacity
        self.last = time.monotonic()

    def take(self) -> None:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if self.tokens < 1:
            sleep = (1 - self.tokens) / self.rate
            time.sleep(sleep)
            self.tokens = 0
        else:
            self.tokens -= 1


def _build_logger() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("indstocks")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(fh)
    return logger


class INDstocksClient:
    """Read-only INDstocks Trading API client.

    Token is read from INDSTOCKS_ACCESS_TOKEN (env or .env file).
    The Authorization header is sent verbatim — INDstocks docs specify the raw
    token value, not the "Bearer <token>" form.
    """

    def __init__(self, token: str | None = None, base_url: str | None = None):
        load_dotenv(PROJECT_ROOT / ".env")
        self.token = token or os.getenv("INDSTOCKS_ACCESS_TOKEN", "").strip()
        if not self.token:
            raise RuntimeError(
                "INDSTOCKS_ACCESS_TOKEN missing. Copy .env.example to .env and "
                "paste a fresh token from https://www.indstocks.com/app/api-trading"
            )
        self.base_url = (base_url or os.getenv("INDSTOCKS_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.debug = os.getenv("INDSTOCKS_DEBUG", "0") == "1"
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": self.token,
            "Accept": "application/json",
            "User-Agent": "indmoney-portfolio-skill/1.0",
        })
        self._bucket = _TokenBucket(rate_per_sec=10.0, capacity=10.0)
        self._log = _build_logger()

    # ---- core HTTP ----

    def _request(self, method: str, path: str, params: dict | None = None, max_retries: int = 4) -> Any:
        url = f"{self.base_url}{path}"
        attempt = 0
        while True:
            self._bucket.take()
            attempt += 1
            try:
                resp = self._session.request(method, url, params=params, timeout=30)
            except requests.RequestException as e:
                self._log.warning("network error %s on %s (attempt %d): %s", method, url, attempt, e)
                if attempt >= max_retries:
                    raise
                time.sleep(min(2 ** attempt, 16))
                continue

            self._log.info("%s %s params=%s -> %s", method, path, params, resp.status_code)
            if self.debug:
                print(f"[{resp.status_code}] {method} {url} params={params}")

            if resp.status_code == 429:
                wait = min(2 ** attempt, 30)
                self._log.warning("rate-limited, sleeping %ds", wait)
                time.sleep(wait)
                if attempt >= max_retries:
                    raise INDstocksAPIError(429, resp.text, url)
                continue

            if resp.status_code == 401:
                raise INDstocksAPIError(401, resp.text, url) from None

            if resp.status_code >= 400:
                raise INDstocksAPIError(resp.status_code, resp.text, url)

            try:
                return resp.json()
            except ValueError:
                return {"_raw": resp.text}

    def get(self, path: str, params: dict | None = None) -> Any:
        return self._request("GET", path, params=params)

    # ---- typed endpoints (read-only) ----

    def profile(self) -> Any:
        return self.get("/user/profile")

    def funds(self) -> Any:
        """Wallet balance, segment-wise margin, today's funds added/withdrawn, realized/unrealized P&L."""
        return self.get("/funds")

    def holdings(self) -> Any:
        return self.get("/portfolio/holdings")

    def positions(self, segment: str | None = None, product: str | None = None) -> Any:
        params = {k: v for k, v in {"segment": segment, "product": product}.items() if v}
        return self.get("/portfolio/positions", params=params or None)

    def order_book(self) -> Any:
        return self.get("/order-book")

    def order(self, order_id: str) -> Any:
        return self.get("/order", params={"order_id": order_id})

    def trade_book(self, segment: str = "EQUITY") -> Any:
        """segment: 'EQUITY' or 'DERIVATIVE' (API requires uppercase)."""
        return self.get("/trade-book", params={"segment": segment.upper()})

    def trades_for_order(self, order_id: str) -> Any:
        return self.get(f"/trades/{order_id}")

    def quotes_full(self, scrip_codes: list[str]) -> Any:
        return self.get("/market/quotes/full", params={"scrip-codes": ",".join(scrip_codes)})

    def quotes_ltp(self, scrip_codes: list[str]) -> Any:
        return self.get("/market/quotes/ltp", params={"scrip-codes": ",".join(scrip_codes)})

    def quotes_depth(self, scrip_codes: list[str]) -> Any:
        return self.get("/market/quotes/mkt", params={"scrip-codes": ",".join(scrip_codes)})

    def historical(
        self,
        scrip_code: str,
        interval: str,
        start_time_sec: int,
        end_time_sec: int,
    ) -> Any:
        """Historical OHLCV bars.

        Empirically the endpoint accepts the request but our account tier
        returns `candles: null` for every interval/window combination —
        historical bars appear to be a paid add-on.
        Param shape kept here so it works automatically if entitlement is
        granted later.
        """
        return self.get(
            f"/market/historical/{interval}",
            params={
                "scrip-codes": scrip_code,
                "start_time": start_time_sec,
                "end_time": end_time_sec,
            },
        )

    def instruments(self, source: str = "equity") -> Any:
        """Instrument master CSV. source ∈ {equity, fno} (case-insensitive)."""
        return self.get("/market/instruments", params={"source": source})
