# 🛰 GroundedDD — grounded token due-diligence agent

> **Every figure in the memo is programmatically validated against a recorded API response.** The generator physically cannot emit a number that is not literally present in (or recomputable from) the recorded response it cites. Ungrounded figures abort the memo at render time.

Built for the **Long Tail hackathon — AI Agents with Coingecko Data** track (Coingecko × Superteam). *Built from scratch on 11 Dec 2026 during the hackathon window.*

## What it does

Paste a Solana token address or ticker → the agent:

1. **Resolves** the token (Coingecko `/search`, or onchain token-by-address)
2. **Gathers** market data, price history, liquidity pools, comparables, CEX venues
3. **Cross-checks against Solana RPC directly** — parses the on-chain mint account (mint/freeze authority), reads `getTokenSupply`, `getTokenLargestAccounts`
4. **Flags discrepancies** between Coingecko and on-chain data (e.g. JUP: on-chain supply 6.86B vs Coingecko circulating 3.32B — 2.07× — surfaced as an explicit warning citing both sources)
5. **Emits a markdown memo + evidence JSON** where every figure carries a citation id `[abc123]` mapping to a recorded API response (endpoint, UTC timestamp, SHA-256 response hash, raw excerpt)

### Zero-hallucination mechanism

- Each API call is appended to an `EvidenceLog` (raw response + hash + timestamp).
- The agent emits figures as `Fig(value, evidence_id)` objects — never free text.
- A final **validator** re-checks every figure: the literal value must appear in the cited recorded response. Figures *derived* from a response (volatility, drawdown, percentiles) are validated by **recomputing** them from the recorded raw data.
- If validation fails, the memo is **refused** — you get the ungrounded-figures report instead of a fabricated memo. Failures/rate-limits are recorded in the evidence log and shown in the memo's warnings section.

## Quickstart

```bash
pip install -r requirements.txt
cp .env.example .env          # optional: add keys
python -m groundeddd.cli JUP                     # markdown memo + evidence JSON
python -m groundeddd.cli <solana-mint-address>   # same, resolved on-chain-first
uvicorn groundeddd.server:app --factory=false --app-dir src --port 8000  # web UI
#   (or: PYTHONPATH=src uvicorn groundeddd.server:app --port 8000)
```

## 🌐 Live demo

**Live demo: https://commander-wichita-hormone-developmental.trycloudflare.com** (Cloudflare quick tunnel — temporary; paste a ticker like `BONK` or a Solana mint address; first analysis takes 40–90s on the free Coingecko tier).

▶ **Demo video:** [`demo/demo.mp4`](demo/demo.mp4) — full walkthrough: home → BONK analysis → scrolling the memo with citation hover/click → evidence JSON.

Web UI: open http://localhost:8000 — paste an address/ticker → memo renders with **hover/click any citation id to see the raw recorded API response** (endpoint, timestamp, hash, excerpt). Pre-generated samples: `/sample/jupiter-exchange-solana`, `/sample/bonk`, `/sample/dogwifcoin`.

## How Coingecko API is used

Coingecko is the core data source. Endpoints used (REST; `pro-api.coingecko.com/api/v3` when an API key is set, `api.coingecko.com/api/v3` keyless):

| Section | Endpoint(s) |
|---|---|
| Token resolution | `/search`, `/onchain/networks/solana/tokens/{address}` |
| Market data, supply, categories | `/coins/{id}` |
| Price history (volatility, drawdown) | `/coins/{id}/market_chart` |
| Comparables | `/coins/categories`, `/coins/markets?category=...` |
| CEX context | `/coins/{id}/tickers` |
| On-chain pools/liquidity | `/onchain/networks/solana/tokens/{address}/pools` (Analyst key; keyless runs fall back to the public GeckoTerminal API, recorded as fallback evidence) |

- Rate-limit handling: exponential backoff + retries; every 429/401 is recorded in the evidence log and surfaced in the memo's warnings — **failures are never papered over**.
- Key management: `CG_API_KEY` (or `COINGECKO_API_KEY`) env var. **Analyst key (active):** paid keys are sent as `x-cg-pro-api-key` against `pro-api.coingecko.com` — this unlocks the `/onchain/*` endpoints; set `GROUNDEDD_KEY_IS_DEMO=1` to force the Demo header on the public root. Keyless runs fall back to the public GeckoTerminal API for pool data (recorded as fallback evidence).
- **Attribution:** all market data © [Coingecko](https://www.coingecko.com/en/api) — attribution shown on every memo and in the web UI footer.

## How Solana is used

Direct JSON-RPC reads to Solana mainnet (`api.mainnet-beta.solana.com`, configurable) — meaningful chain reads, not just wallet connect:

- `getAccountInfo` on the mint → **parses the SPL mint account layout** → mint authority / freeze authority flags (supply-inflation & account-freeze risk)
- `getTokenSupply` → on-chain supply cross-checked vs Coingecko circulating supply (mismatch → explicit ⚠️ warning citing both evidence ids)
- `getTokenLargestAccounts` → on-chain holder-concentration substitute until the Analyst-tier holders endpoint is wired
- RPC 429s are retried with backoff; failures recorded like any other evidence

## Layout

```
src/groundeddd/
  evidence.py   # EvidenceLog: records, sha256 hashes, grounding + derived-figure validators
  coingecko.py  # REST client (keyless→key), rate-limit handling, GeckoTerminal fallback
  solana.py     # JSON-RPC cross-check + mint-account parser
  agent.py      # orchestration, Fig objects, validate()
  memo.py       # markdown + HTML rendering with clickable citations
  server.py     # FastAPI web UI
  cli.py        # python -m groundeddd.cli
samples/        # generated memos + evidence JSON (JUP, BONK, WIF)
screenshots/    # UI screenshots
tests/          # validator unit tests
```

## Screenshots

| | |
|---|---|
| ![Web UI](screenshots/ui-home.png) | ![Memo with citations](screenshots/memo-bonk.png) |

*(BONK memo — every figure cited)*

## Sample memo excerpt

```
## 2. On-chain Liquidity (Coingecko onchain / GeckoTerminal, network `solana`)
- Top pool: **JUP / SOL** (source: coingecko onchain)
- FDV (top pool): $1,346,179,050 [b40dd15c3f]
- Liquidity / reserve (top pool): $1,353,645 [b40dd15c3f]
- 24h pool volume: $925,000 [b40dd15c3f]
- Volume/liquidity ratio: 0.68 [b40dd15c3f]

- Market cap: $633,083,016 [bc674798e0]
- Mint authority: ✅ REVOKED (read from on-chain mint account)
- DISCREPANCY: on-chain supply 6.86B vs Coingecko circulating 3.32B (2.07x) — figures cite both sources.
- Market-cap rank in category: 5 [f01e9592de]  ← category 'Decentralized Exchange (DEX)'
```

Citation `[bc674798e0]` in `samples/evidence-jup.json` → endpoint, UTC timestamp, SHA-256 hash, and the full recorded response.

## What's next (post-key)

- Analyst-tier top-holders + megafilter endpoints → real holder-concentration section
- AI Coin Insights section (same evidence pattern)
- Pro RPC for reliable `getTokenLargestAccounts`

---
*Token data via [Coingecko API](https://www.coingecko.com/en/api) (© Coingecko). On-chain reads via Solana JSON-RPC. Agent output is research-grade, not financial advice.*
