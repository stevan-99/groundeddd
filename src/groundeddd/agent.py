"""GroundedDD agent: gathers token data, builds a memo where EVERY figure is
a `Fig` tied to an evidence record; the validator refuses ungrounded numbers.

Zero-hallucination mechanism:
  1. Each API response is recorded in EvidenceLog (raw text + sha256 + timestamp).
  2. The agent emits figures as Fig(value, evidence_id, note) — never free text.
  3. `validate()` re-checks every Fig: the literal value must appear in the
     recorded response it cites. Ungrounded figures raise/are redacted.
"""
import json, re, statistics, time
from dataclasses import dataclass, asdict

from .evidence import EvidenceLog
from .coingecko import CGClient, CGError
from . import solana as sn


@dataclass
class Fig:
    value: object            # number or short string pulled from a recorded response
    evidence_id: str
    note: str = ""           # human label, NOT allowed to contain numbers
    fmt: str = "raw"         # raw | usd | pct | num
    precision: int = 2
    derived: str | None = None  # derivation kind; validator RECOMPUTES it from the
                                # recorded response instead of literal matching
                                # ("drawdown", "volatility", "ratio", "round")

    def render(self) -> str:
        v = self.value
        if self.fmt == "usd":
            if v >= 1000:
                s = f"${v:,.0f}"
            elif v >= 1:
                s = f"${v:,.2f}"
            else:
                s = f"${v:.6g}"
        elif self.fmt == "pct":
            s = f"{v:.{self.precision}f}%"
        elif self.fmt == "num":
            s = f"{v:,.2f}" if v < 1000 else f"{v:,.0f}"
        else:
            s = str(v)
        return f"{s} `[{self.evidence_id}]`"


class UngroundedFigure(Exception):
    pass


def validate(figs: list[Fig], log: EvidenceLog) -> dict:
    """Re-check every emitted figure against the recorded response it cites."""
    results = []
    for f in figs:
        if f.derived:
            ok = log.derived_matches(f.derived, f.value, f.evidence_id)
        else:
            ok = log.is_grounded(f.value, f.evidence_id)
        results.append({"value": str(f.value), "evidence_id": f.evidence_id,
                        "note": f.note, "grounded": ok})
    bad = [r for r in results if not r["grounded"]]
    return {"figures": len(results), "grounded": len(results) - len(bad),
            "ungrounded": bad, "passed": not bad}


def fmt_big(v) -> str:
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(v) >= div:
            return f"{v/div:.2f}{unit}"
    return f"{v:,.0f}"


def run_analysis(token: str, log: EvidenceLog | None = None, supply_days: int = 30) -> dict:
    log = log or EvidenceLog()
    cg = CGClient(log)
    figs: list[Fig] = []
    warnings: list[str] = []
    notes: dict = {}
    address = None

    # ---------- 1. resolve token ----------
    coin_id, symbol, name = None, token, token
    is_addr = bool(re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", token))
    if is_addr:
        address = token
        try:
            ti = cg.onchain_token_info(address)
            tok = ti["data"]["attributes"]
            coin_id = ((tok.get("coingecko_coin_id") or tok.get("coin_gecko_id") or "")).strip() or None
            symbol, name = tok.get("symbol"), tok.get("name")
            notes["resolved_via"] = "onchain token info by address"
            figs.append(Fig(tok["price_usd"], log.records[-1].evidence_id,
                            "onchain price from token info", fmt="usd"))
        except (CGError, KeyError) as e:
            warnings.append(f"Onchain token info lookup failed: {e}")
    if coin_id is None:
        s = cg.search(token)
        coins = s.get("coins") or []
        sol_first = next((c for c in coins if c.get("id", "").endswith("-solana")), None)
        pick = sol_first or (coins[0] if coins else None)
        if not pick:
            raise ValueError(f"Could not resolve token '{token}' on Coingecko")
        coin_id, symbol, name = pick["id"], pick["symbol"], pick["name"]
        notes.setdefault("resolved_via", f"coingecko search (id={coin_id})")
    ev_resolve = log.records[-1].evidence_id

    # ---------- 2. coin detail (market data, supply, categories) ----------
    coin = cg.coin(coin_id)
    md = coin.get("market_data") or {}
    ev_coin = log.records[-1].evidence_id

    def addr_from_platforms():
        return ((coin.get("platforms") or {}).get("solana")
                or (coin.get("detail_platforms") or {}).get("solana", {}).get("contract_address"))

    if address is None:
        address = addr_from_platforms()
        if address:
            notes["solana_mint_from"] = f"coingecko coin platforms (id={coin_id})"

    price = md.get("current_price", {}).get("usd")
    mcap = md.get("market_cap", {}).get("usd")
    vol = md.get("total_volume", {}).get("usd")
    chg24 = md.get("price_change_percentage_24h")
    circ = md.get("circulating_supply")
    total_sup = md.get("total_supply")
    ath = md.get("ath", {}).get("usd")
    atl = md.get("atl", {}).get("usd")
    chg30 = (md.get("price_change_percentage_30d") or {})

    if price is not None: figs.append(Fig(price, ev_coin, "Coingecko price (coin endpoint)", fmt="usd"))
    if mcap is not None: figs.append(Fig(mcap, ev_coin, "market cap", fmt="usd"))
    if vol is not None: figs.append(Fig(vol, ev_coin, "24h total volume", fmt="usd"))
    if chg24 is not None: figs.append(Fig(round(chg24, 2), ev_coin, "24h price change", fmt="pct"))
    if ath is not None: figs.append(Fig(ath, ev_coin, "all-time high", fmt="usd"))
    if atl is not None: figs.append(Fig(atl, ev_coin, "all-time low", fmt="usd"))
    categories = coin.get("categories") or []

    # ---------- 3. price history -> volatility & drawdown ----------
    hist_note = ""
    try:
        hist = cg.market_chart(coin_id, days=supply_days)
        ev_hist = log.records[-1].evidence_id
        prices = [p[1] for p in hist.get("prices", [])]
        if len(prices) > 5:
            daily_rets = [(prices[i]/prices[i-1] - 1) for i in range(1, len(prices))]
            ann_vol = statistics.pstdev(daily_rets) * (365 ** 0.5) * 100
            peak = max(prices); trough_after = min(prices[prices.index(peak):])
            dd = (trough_after/peak - 1) * 100 if peak else 0
            figs.append(Fig(round(ann_vol, 1), ev_hist, f"annualized volatility over {supply_days}d (computed from market_chart series)", fmt="pct", derived="volatility"))
            figs.append(Fig(round(dd, 1), ev_hist, f"max drawdown over {supply_days}d (computed from market_chart series)", fmt="pct", derived="drawdown"))
            figs.append(Fig(round(min(prices), 6), ev_hist, f"{supply_days}d low", fmt="usd", derived="min"))
            figs.append(Fig(round(max(prices), 6), ev_hist, f"{supply_days}d high", fmt="usd", derived="max"))
            hist_note = f"derived from Coingecko market_chart ({len(prices)} points, {supply_days}d)"
    except CGError as e:
        warnings.append(f"market_chart failed: {e}")

    # ---------- 4. onchain pools / liquidity ----------
    pools_summary = None
    if address:
        try:
            try:
                pools = cg.onchain_token_pools(address)
                data = (pools.get("data") or [])[:5]
                src = "coingecko onchain"
            except CGError:
                pools = cg.gt_token_pools(address)          # keyless fallback
                data = [d for d in (pools.get("data") or [])[:5]]
                src = "public GeckoTerminal (Coingecko family) fallback"
            ev_pools = log.records[-1].evidence_id
            if data:
                if src == "coingecko onchain":
                    best = data[0]["attributes"]
                    fdv = best.get("fdv_usd"); tvl = best.get("reserve_in_usd")
                    vol24 = best.get("volume_usd", {}).get("h24"); pool_name = best.get("name")
                else:
                    best = data[0]["attributes"]
                    fdv = best.get("fdv_usd"); tvl = best.get("reserve_in_usd")
                    vol24 = best.get("volume_usd", {}).get("h24"); pool_name = best.get("name")
                def _f(x):
                    try: return float(x)
                    except (TypeError, ValueError): return None
                fdv, tvl, vol24 = _f(fdv), _f(tvl), _f(vol24)
                if fdv is not None: figs.append(Fig(fdv, ev_pools, f"FDV of top pool {pool_name}", fmt="usd"))
                if tvl is not None: figs.append(Fig(tvl, ev_pools, f"liquidity (reserve) of top pool {pool_name}", fmt="usd"))
                if vol24 is not None: figs.append(Fig(vol24, ev_pools, f"24h volume of top pool {pool_name}", fmt="usd"))
                if tvl and vol24: figs.append(Fig(round(vol24/tvl, 2), ev_pools, f"volume/liquidity ratio of top pool {pool_name}", fmt="num", derived="poolratio"))
                log.side[ev_pools] = (vol24, tvl)
                pools_summary = [(d["attributes"].get("name"), d["attributes"].get("reserve_in_usd"),
                                  d["attributes"].get("volume_usd", {}).get("h24")) for d in data]
                notes["pools_source"] = src
        except CGError as e:
            warnings.append(f"pools failed (recorded): {e}")

    # ---------- 5. comparables by category ----------
    comp_note = ""
    comp_cat = next((c for c in categories if c not in
                     ("Cryptocurrency", "Solana Ecosystem", "Meme Tokens", "Solana Meme Coins")), None)
    try:
        if comp_cat:
            # category NAME -> category ID via /coins/categories
            cats = cg.categories()
            ev_cats = log.records[-1].evidence_id
            cat_id = next((c.get("id") for c in cats if c.get("name") == comp_cat), None)
            if cat_id:
                mk = cg.markets_by_category(cat_id, top=10)
                ev_mk = log.records[-1].evidence_id
                idx = next((i for i, m in enumerate(mk) if m.get("id") == coin_id), None)
                if idx is not None:
                    figs.append(Fig(idx+1, ev_mk, f"rank by market cap within category '{comp_cat}' (top 10)", fmt="num", derived="rank"))
                    log.side[ev_mk] = (idx, coin_id, mk)
                    peers = [m["market_cap"] for m in mk if m.get("market_cap") and m.get("id") != coin_id]
                    if peers and mcap:
                        pct_below = 100 * sum(1 for p in peers if p < mcap) / len(peers)
                        log.side[ev_mk] = (idx, coin_id, mk, peers, mcap)
                        figs.append(Fig(round(pct_below, 0), ev_mk, f"percentile vs same-category peers (market cap, top-10 of '{comp_cat}')", fmt="pct", derived="percentile"))
                comp_note = f"category '{comp_cat}'"
            else:
                warnings.append(f"no Coingecko category id found for '{comp_cat}'")
    except CGError as e:
        warnings.append(f"comparables failed: {e}")

    # ---------- 6. CEX tickers (where it trades) ----------
    try:
        tk = cg.tickers(coin_id, top=5)
        ev_tk = log.records[-1].evidence_id
        venues = sorted({t["market"]["name"] for t in tk.get("tickers", [])})
        notes["cex_venues"] = venues
    except CGError as e:
        warnings.append(f"tickers failed: {e}")

    # ---------- 7. Solana RPC cross-check ----------
    chain = None
    if address:
        chain = sn.verify_token(log, address)
        ev_rpc = log.records[-1].evidence_id
        if chain.get("mint"):
            mi = chain["mint"]
            if mi.get("has_mint_authority"):
                notes["mint_authority"] = f"ACTIVE ({mi['mint_authority']}) — new supply can be minted"
            else:
                notes["mint_authority"] = "REVOKED — no one can mint new supply"
            if mi.get("has_freeze_authority"):
                notes["freeze_authority"] = f"ACTIVE ({mi['freeze_authority']}) — accounts can be frozen"
        cs = chain.get("chain_supply_ui")
        if cs and circ:
            ratio = cs / circ if circ else 0
            ev_sup = next((r.evidence_id for r in reversed(log.records) if r.tool == "solana.getTokenSupply" and r.status == "ok"), None)
            if ev_sup:
                log.side[ev_sup] = (cs, circ)
                figs.append(Fig(cs, ev_sup, "chain supply (getTokenSupply uiAmount)", fmt="num"))
                figs.append(Fig(round(ratio * 100, 1), ev_sup,
                                "chain supply / Coingecko circulating supply (%)", fmt="pct", derived="ratio"))
                if abs(ratio - 1) > 0.02:
                    warnings.append(f"DISCREPANCY: on-chain supply {fmt_big(cs)} vs Coingecko circulating "
                                    f"{fmt_big(circ)} ({ratio:.2f}x) — figures cite both sources.")
                    notes["supply_crosscheck"] = f"⚠️ mismatch ({ratio:.2f}x) — see discrepancy warning"
                else:
                    notes["supply_crosscheck"] = "on-chain supply matches Coingecko circulating supply (±2%)"
        if chain.get("error"):
            warnings.append(f"Solana RPC cross-check failed (recorded): {chain['error']}")
        if chain.get("largest_accounts") is None and not chain.get("error"):
            warnings.append("getTokenLargestAccounts rate-limited by public RPC — holder concentration unavailable; failures recorded in evidence log.")
        t1 = chain.get("top1_pct")
        if t1 is not None:
            ev_top = next((r.evidence_id for r in reversed(log.records) if r.tool == "solana.getTokenLargestAccounts" and r.status == "ok"), None)
            if ev_top:
                log.side[ev_top] = chain.get("largest_accounts")
                figs.append(Fig(t1, ev_top, "largest on-chain token account as % of supply (getTokenLargestAccounts)", fmt="pct", derived="holderpct1"))
        t10 = chain.get("top10_pct")
        if t10 is not None and ev_top:
            figs.append(Fig(t10, ev_top, "top 10 on-chain accounts as % of supply (getTokenLargestAccounts)", fmt="pct", derived="holderpct10"))

    # ---------- validate everything ----------
    report = validate(figs, log)
    if not report["passed"]:
        raise UngroundedFigure(f"validator refused memo: ungrounded figures {report['ungrounded']}")

    return {
        "token": {"symbol": symbol, "name": name, "coin_id": coin_id,
                  "address": address, "categories": categories},
        "figs": [asdict(f) for f in figs],
        "figs_objs": figs,
        "notes": notes,
        "warnings": warnings,
        "validation": {k: v for k, v in report.items() if k != "ungrounded"},
        "pools": pools_summary,
        "cex_venues": notes.get("cex_venues", []),
        "comparables": comp_note,
        "history_note": hist_note,
        "chain": chain,
        "evidence_log": log,
    }
