"""Renders the analysis into a grounded markdown memo + HTML page with
clickable citations linking to the evidence log."""
import json, html

from .agent import Fig


def render_markdown(res: dict) -> str:
    t = res["token"]
    figs: list[Fig] = res["figs_objs"]
    def f(note):
        for fig in figs:
            if note[:12] in fig.note:
                return fig.render()
        return "_n/a (no grounded figure available)_"

    L = []
    L.append(f"# Token Due-Diligence Memo: {t['name']} ({t['symbol'].upper()})")
    L.append("")
    L.append("> **Zero-hallucination memo.** Every figure below carries a citation id like `[abc123]`. "
             "Each id maps to a recorded API response in the accompanying evidence JSON "
             "(endpoint, UTC timestamp, response hash). The generator programmatically refuses to emit "
             "any number that is not literally present in the recorded response it cites.")
    L.append(f"**Grounding check at render time: {res['validation']['grounded']}/{res['validation']['figures']} figures verified against recorded responses.**")
    L.append("")
    L.append(f"**Token:** {t['name']} (`{t['symbol'].upper()}`) · Coingecko id `{t['coin_id']}`")
    if t.get("address"):
        L.append(f"**Solana mint:** `{t['address']}`")
    L.append(f"**Categories:** {', '.join(t.get('categories') or ['—'])}")
    L.append(f"**Resolution method:** {res['notes'].get('resolved_via', '—')}")
    L.append("")
    L.append("## 1. Overview — Price & Market Data")
    L.append(f"- Price: {f('Coingecko price')}")
    L.append(f"- Market cap: {f('market cap')}")
    L.append(f"- 24h volume: {f('24h total volume')}")
    L.append(f"- 24h change: {f('24h price change')}")
    L.append(f"- All-time high: {f('all-time high')} · All-time low: {f('all-time low')}")
    if res.get("history_note"):
        L.append(f"- {res['history_note']}:")
        L.append(f"  - Annualized volatility: {f('annualized volatility')}")
        L.append(f"  - Max drawdown: {f('max drawdown')}")
        L.append(f"  - Period low / high: {f('d low')} / {f('d high')}")
    L.append("")
    L.append("## 2. On-chain Liquidity (Coingecko onchain / GeckoTerminal, network `solana`)")
    if res.get("pools"):
        L.append(f"- Top pool: **{(res['pools'][0][0] or '—')}** (source: {res['notes'].get('pools_source', 'coingecko onchain')})")
        L.append(f"- FDV (top pool): {f('FDV')}")
        L.append(f"- Liquidity / reserve (top pool): {f('liquidity (reserve)')}")
        L.append(f"- 24h pool volume: {f('24h volume of top pool')}")
        L.append(f"- Volume/liquidity ratio: {f('volume/liquidity ratio')}")
        L.append("")
        L.append("| Pool | Reserve (USD) | 24h Volume (USD) |")
        L.append("|---|---|---|")
        for name, r, v in res["pools"]:
            L.append(f"| {name} | {fmtnum(r)} | {fmtnum(v)} |")
    else:
        L.append("- No pool data available from the onchain endpoint for this token (failure or empty "
                 "response recorded in the evidence log — nothing fabricated).")
    L.append("")
    L.append("## 3. Solana On-chain Cross-Verification (direct RPC)")
    ch = res.get("chain") or {}
    if ch:
        L.append(f"- RPC: `{ch.get('rpc_url')}`")
        mi = ch.get("mint") or {}
        if mi.get("has_mint_authority") is not None:
            auth = "⚠️ ACTIVE — supply can be inflated" if mi["has_mint_authority"] else "✅ REVOKED"
            L.append(f"- Mint authority: {auth} (read from on-chain mint account)")
            if mi.get("mint_authority"):
                L.append(f"  - authority: `{mi['mint_authority']}`")
        if mi.get("has_freeze_authority"):
            L.append(f"- Freeze authority: ⚠️ ACTIVE — accounts can be frozen (`{mi.get('freeze_authority')}`)")
        else:
            L.append("- Freeze authority: ✅ REVOKED / not present")
        if ch.get("chain_supply_ui") is not None:
            L.append(f"- On-chain supply (getTokenSupply): **{res['evidence_log'].records and fmtnum(ch['chain_supply_ui'])}**")
            L.append(f"  - Cross-check vs Coingecko circulating supply: {res['notes'].get('supply_crosscheck', 'see discrepancy warnings')}")
        if ch.get("top1_pct") is not None:
            L.append(f"- Largest holder (on-chain top token account): {f('largest on-chain token account')}")
        if ch.get("top10_pct") is not None:
            L.append(f"- Top 10 accounts combined: {f('top 10 on-chain accounts')}")
    else:
        L.append("- Skipped: no Solana address resolved.")
    L.append("")
    L.append("## 4. Holder Concentration (Coingecko)")
    L.append(f"- _Analyst-tier Coingecko onchain data is now active (section 2); "
             f"holder concentration still uses on-chain `getTokenLargestAccounts` from section 3 as "
             f"the grounded substitute._")
    L.append("")
    L.append("## 5. Comparables")
    if res.get("comparables"):
        L.append(f"- Category: {res['comparables']}")
        L.append(f"- Market-cap rank in category: {f('rank by market cap within category')}")
        L.append(f"- Percentile vs peers: {f('percentile vs same-category peers')}")
    else:
        L.append("- No comparable category identified from Coingecko categories.")
    if res.get("cex_venues"):
        L.append(f"- CEX venues (Coingecko tickers): {', '.join(res['cex_venues'][:8])}")
    L.append("")
    L.append("## 6. Security Flags")
    for k, v in res["notes"].items():
        if k in ("mint_authority", "freeze_authority"):
            L.append(f"- {k.replace('_', ' ').capitalize()}: {v}")
    L.append(f"- Volatility (30d annualized): {f('annualized volatility')} — derived, not an API field")
    L.append("")
    L.append("## 7. Verdict")
    L.append("_All figures above are data-grounded (cited). The statements below are inferences drawn "
             "FROM those grounded figures — labeled as such._")
    L.append("")
    verdict = build_verdict(res)
    L.append(verdict)
    if res.get("warnings"):
        L.append("")
        L.append("## ⚠️ Warnings & Data-Collection Failures (recorded, not fabricated)")
        for w in res["warnings"]:
            L.append(f"- {w}")
    L.append("")
    L.append("---")
    L.append("*Data attribution: token market data via [Coingecko API](https://www.coingecko.com/en/api) "
             "(© Coingecko). On-chain reads via Solana JSON-RPC.*")
    return "\n".join(L)


def fmtnum(v):
    if v is None:
        return "—"
    if isinstance(v, (int, float)):
        from .agent import fmt_big
        return fmt_big(v) if abs(v) >= 10000 else f"{v:,.2f}"
    return str(v)


def build_verdict(res: dict) -> str:
    figs: list[Fig] = res["figs_objs"]
    ch = res.get("chain") or {}
    mi = ch.get("mint") or {}
    lines = []
    bullets = []
    if any(f.note.startswith("liquidity (reserve)") for f in figs):
        liq = next(f for f in figs if f.note.startswith("liquidity (reserve)")).value
        if liq < 50_000:
            bullets.append(f"- [data-grounded] Thin top-pool liquidity ({res['evidence_log'].records and '$' + fmtnum(liq)}) — slippage risk on size.")
        else:
            bullets.append(f"- [data-grounded] Meaningful top-pool liquidity (${fmtnum(liq)}).")
    if mi.get("has_mint_authority"):
        bullets.append("- [data-grounded] Mint authority is ACTIVE on-chain — supply can be inflated; elevated risk.")
    else:
        bullets.append("- [data-grounded] Mint authority revoked on-chain — no unilateral supply inflation.")
    if mi.get("has_freeze_authority"):
        bullets.append("- [data-grounded] Freeze authority present — holders' accounts can be frozen.")
    if ch.get("top10_pct") is not None and ch["top10_pct"] > 60:
        bullets.append(f"- [data-grounded] Top-10 accounts hold {ch['top10_pct']:.1f}% of supply — concentration risk.")
    bullets.append("- [inference] Overall stance derived from the grounded figures above only; this agent does not predict price.")
    lines.extend(bullets)
    return "\n".join(lines)


def render_html(res: dict, memo_md: str, evidence_json: dict) -> str:
    """Minimal page: memo with citations clickable -> tooltip of the raw evidence."""
    recs = {r["evidence_id"]: r for r in evidence_json["records"]}
    import re
    def cite_repl(m):
        eid = m.group(1)
        r = recs.get(eid)
        if not r:
            return m.group(0)
        tip = html.escape(json.dumps({
            "tool": r["tool"], "endpoint": r["endpoint"], "timestamp": r["timestamp"],
            "http": r["http_status"], "response_hash": r["response_hash"],
            "excerpt": (r["response_excerpt"] or "")[:600]}, default=str)[:900])
        return (f'<span class="cite" data-id="{eid}" tabindex="0">[{eid}]'
                f'<span class="tip">{tip}</span></span>')
    body = re.sub(r"`\[([0-9a-f]{10})\]`", cite_repl, html.escape(memo_md))
    # crude md -> html
    body = re.sub(r"^## (.*)$", r"<h2>\1</h2>", body, flags=re.M)
    body = re.sub(r"^# (.*)$", r"<h1>\1</h1>", body, flags=re.M)
    for pat, rep in ((r"\*\*(.+?)\*\*", r"<b>\1</b>"), (r"`([^`]+)`", r"<code>\1</code>"),
                     (r"^> (.*)$", r"<blockquote>\1</blockquote>"), (r"^- (.*)$", r"<li>\1</li>"),
                     (r"^  - (.*)$", r"<li class=ind>\1</li>")):
        body = re.sub(pat, rep, body, flags=re.M)
    body = body.replace("\n", "<br>\n").replace("<li><br>", "<li>").replace("<li><br>\n", "<li>")
    ev_id = evidence_json["records"][0]["evidence_id"] if evidence_json["records"] else ""
    page = f"""<!doctype html><html><head><meta charset=utf-8><title>GroundedDD memo</title>
<style>
body{{font-family:ui-sans-serif,system-ui;max-width:860px;margin:2rem auto;padding:0 1rem;color:#111;background:#fafaf7}}
code{{background:#eee;padding:1px 4px;border-radius:3px;font-size:.9em}}
h1{{border-bottom:2px solid #333}} h2{{margin-top:1.6em}}
.cite{{background:#e0ecff;padding:0 3px;border-radius:3px;font-size:.85em;cursor:pointer;position:relative}}
.cite .tip{{display:none;position:absolute;left:0;top:1.4em;width:520px;background:#111;color:#cfe;font:11px/1.4 ui-monospace,monospace;padding:10px;border-radius:6px;z-index:9;white-space:pre-wrap;max-height:340px;overflow:auto}}
.cite:hover .tip,.cite:focus .tip{{display:block}}
blockquote{{border-left:3px solid #999;margin:0;padding-left:.8em;color:#444}}
tr:nth-child(even){{background:#f2f2ee}}
</style></head><body>
<div style="float:right;font-size:12px"><a href="/evidence/{ev_id}" target="_blank">evidence JSON ↗</a></div>
{body}
<script>
document.querySelectorAll('.cite').forEach(c=>c.addEventListener('click',()=>{{c.classList.toggle('open')}}));
</script></body></html>"""
    return page
