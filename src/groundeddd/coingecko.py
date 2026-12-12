"""Coingecko REST client (free tier keyless; DEMO/PRO key supported via env).

Every call is appended to the EvidenceLog. Rate-limit handling: exponential
backoff on 429 and record the failure; callers fall back to alternative
endpoints when a call fails."""
import os, time, json
import urllib.request, urllib.parse, urllib.error

from .evidence import EvidenceLog

BASE = "https://api.coingecko.com/api/v3"
PRO_BASE = "https://pro-api.coingecko.com/api/v3"
# Analyst/paid keys must hit pro-api.coingecko.com with x-cg-pro-api-key;
# keyless/demo traffic stays on api.coingecko.com.
ONCHAIN = PRO_BASE + "/onchain"


class CGError(Exception):
    pass


class CGClient:
    def __init__(self, log: EvidenceLog, api_key: str | None = None, max_retries: int = 4):
        self.log = log
        self.api_key = (api_key or os.getenv("CG_API_KEY")
                        or os.getenv("COINGECKO_API_KEY") or None)
        # Any key present is treated as a paid (Analyst+) key -> pro-api root
        # + x-cg-pro-api-key header (verified against the Analyst key).
        # Keyless traffic stays on the public root. Demo keys can override via
        # GROUNDEDD_KEY_IS_DEMO=1.
        self.paid = bool(self.api_key) and os.getenv("GROUNDEDD_KEY_IS_DEMO") != "1"
        self.base = PRO_BASE if self.paid else BASE
        self.onchain = (PRO_BASE if self.paid else BASE) + "/onchain"
        self.max_retries = max_retries

    def _headers(self) -> dict:
        h = {"Accept": "application/json",
             "User-Agent": "GroundedDD/0.1 (hackathon due-diligence agent)"}
        if self.api_key:
            if self.paid:
                h["x-cg-pro-api-key"] = self.api_key
            else:
                h["x-cg-demo-api-key"] = self.api_key
        return h

    def get(self, tool: str, url: str, params: dict | None = None) -> dict:
        params = dict(params or {})
        url = url + ("?" + urllib.parse.urlencode(params) if params else "")
        last_err = None
        for attempt in range(self.max_retries):
            try:
                req = urllib.request.Request(url, headers=self._headers())
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read().decode()
                    ev = self.log.record(tool, url.split("?")[0], params, "ok",
                                         resp.status, raw, json.loads(raw))
                    return ev.response
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="replace")[:1000]
                status = "rate_limited" if e.code in (429, 502, 503) else "error"
                self.log.record(tool, url.split("?")[0], params, status, e.code,
                                body, None, error=f"HTTP {e.code}: {body[:200]}")
                if status == "rate_limited" and attempt < self.max_retries - 1:
                    wait = 8 * (2 ** attempt)          # 8s, 16s, 32s ...
                    time.sleep(wait)
                    last_err = CGError(f"rate limited (HTTP {e.code})")
                    continue
                raise CGError(f"HTTP {e.code} for {url}: {body[:200]}") from e
            except Exception as e:                     # network etc.
                self.log.record(tool, url.split("?")[0], params, "error", None,
                                None, None, error=str(e))
                raise CGError(str(e)) from e
        raise last_err or CGError("unreachable")

    # ---------------- tool wrappers ----------------
    def search(self, query: str) -> dict:
        return self.get("coingecko.search", f"{self.base}/search", {"query": query})

    def coin(self, coin_id: str, params: dict | None = None) -> dict:
        p = {"localization": "false", "tickers": "false", "market_data": "true",
             "community_data": "false", "developer_data": "false"}
        p.update(params or {})
        return self.get("coingecko.coin", f"{self.base}/coins/{coin_id}", p)

    def market_chart(self, coin_id: str, days: int = 30, vs: str = "usd") -> dict:
        return self.get("coingecko.market_chart", f"{self.base}/coins/{coin_id}/market_chart",
                        {"vs_currency": vs, "days": days})

    def tickers(self, coin_id: str, top: int = 10) -> dict:
        return self.get("coingecko.tickers", f"{self.base}/coins/{coin_id}/tickers",
                        {"include_exchange_logo": "false", "depth": "false",
                         "order": "coingecko_rank", "per_page": top, "page": "1"})

    def categories(self) -> dict:
        return self.get("coingecko.categories", f"{self.base}/coins/categories")

    def markets_by_category(self, category: str, top: int = 10) -> dict:
        return self.get("coingecko.markets_by_category", f"{self.base}/coins/markets",
                        {"vs_currency": "usd", "category": category,
                         "order": "market_cap_desc", "per_page": top, "page": "1"})

    # --------- public GeckoTerminal fallback (used when onchain endpoints
    # need an API key, i.e. keyless 401) ---------
    def gt_token_pools(self, address: str) -> dict:
        return self.get("geckoterminal.fallback_token_pools",
                        f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{address}/pools",
                        {"sort": "h24_volume_usd_liquidity_desc"})

    def gt_token_info(self, address: str) -> dict:
        return self.get("geckoterminal.fallback_token_info",
                        f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{address}")

    # --------- onchain (GeckoTerminal-style) endpoints, network id 'solana' ---------
    def onchain_token_info(self, address: str) -> dict:
        return self.get("coingecko.onchain_token_info",
                        f"{self.onchain}/networks/solana/tokens/{address}")

    def onchain_token_pools(self, address: str, top: int = 5) -> dict:
        return self.get("coingecko.onchain_token_pools",
                        f"{self.onchain}/networks/solana/tokens/{address}/pools",
                        {"page": "1"})

    def onchain_token_price(self, addresses: str) -> dict:
        return self.get("coingecko.onchain_token_price",
                        f"{self.onchain}/simple/networks/solana/token_price/{addresses}",
                        {"include_24hr_vol": "true", "include_24hr_change": "true"})

    def trending_pools(self) -> dict:
        return self.get("coingecko.trending_pools",
                        f"{self.onchain}/networks/solana/trending_pools")
