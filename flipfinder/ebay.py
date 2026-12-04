"""Minimal eBay Browse API client (application token, read-only).

Uses only public listing data. No buying is done through the API: FlipFinder
alerts you, and you decide and buy yourself.
"""
from __future__ import annotations

import base64
import time
from urllib.parse import quote
from typing import Optional

import requests

API = "https://api.ebay.com"
SCOPE = "https://api.ebay.com/oauth/api_scope"


class EbayError(RuntimeError):
    pass


class EbayClient:
    def __init__(self, client_id: str, client_secret: str, marketplace: str = "EBAY_GB",
                 postcode: Optional[str] = None, session: Optional[requests.Session] = None):
        client_id = (client_id or "").strip()
        client_secret = (client_secret or "").strip()
        if not client_id or not client_secret:
            raise EbayError("EBAY_CLIENT_ID and EBAY_CLIENT_SECRET must be set")
        if "-SBX-" in client_id:
            raise EbayError("EBAY_CLIENT_ID is a Sandbox App ID (contains -SBX-); use the Production keyset")
        self.client_id = client_id
        self.client_secret = client_secret
        self.marketplace = marketplace
        self.postcode = postcode
        self.http = session or requests.Session()
        self._token: Optional[str] = None
        self._token_expiry = 0.0
        self.calls = 0

    # ------------------------------------------------------------------ auth
    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = self.http.post(
            f"{API}/identity/v1/oauth2/token",
            headers={"Authorization": f"Basic {basic}",
                     "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "scope": SCOPE},
            timeout=20,
        )
        if r.status_code != 200:
            raise EbayError(f"Token request failed ({r.status_code}): {r.text[:300]}")
        body = r.json()
        self._token = body["access_token"]
        self._token_expiry = time.time() + int(body.get("expires_in", 7200))
        return self._token

    def _headers(self) -> dict:
        h = {
            "Authorization": f"Bearer {self._get_token()}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            "Accept-Language": "en-GB",
        }
        if self.postcode:
            h["X-EBAY-C-ENDUSERCTX"] = "contextualLocation=" + quote(f"country=GB,zip={self.postcode}", safe="")
        return h

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        for attempt in range(3):
            r = self.http.get(f"{API}{path}", headers=self._headers(), params=params, timeout=25)
            self.calls += 1
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 404:
                return {}
            raise EbayError(f"GET {path} failed ({r.status_code}): {r.text[:300]}")
        raise EbayError(f"GET {path} kept failing (rate limited or eBay down)")

    # ------------------------------------------------------------------ calls
    def search(self, query: str, min_price: float, max_price: float, limit: int = 50,
               category_ids: Optional[str] = None, sort: str = "newlyListed",
               buying_options: str = "FIXED_PRICE|AUCTION|BEST_OFFER") -> list[dict]:
        filters = [
            f"price:[{min_price:.0f}..{max_price:.0f}]",
            "priceCurrency:GBP",
            "itemLocationCountry:GB",
            "deliveryCountry:GB",
            f"buyingOptions:{{{buying_options}}}",
        ]
        params = {"q": query, "filter": ",".join(filters), "limit": str(limit), "sort": sort}
        if category_ids:
            params["category_ids"] = category_ids
        data = self._get("/buy/browse/v1/item_summary/search", params)
        return data.get("itemSummaries", []) or []

    def get_item(self, item_id: str) -> dict:
        return self._get(f"/buy/browse/v1/item/{item_id}")
