"""Direct Solana RPC cross-check (public mainnet RPC).

Reads: mint authority (getAccountInfo base64 -> parse), token supply
(getTokenSupply), top token accounts (getTokenLargestAccounts). Results are
recorded as evidence like any other call so chain-vs-Coingecko discrepancies
are themselves grounded figures."""
import base64, json, os, struct, urllib.request

from .evidence import EvidenceLog

RPC_URL = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")

# SPL Token program + Mint layout (MintAccountData):
#  [0:4]   mint_authority_option (COption u32)
#  [4:36]  mint_authority (Pubkey)
#  [36:44] supply (u64)
#  [44]    decimals (u8)
#  [45]    is_initialized
#  [46]    freeze_authority_option
#  [47:79] freeze_authority


def _rpc(log: EvidenceLog, method: str, params: list, retries: int = 3) -> dict:
    import time
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                          "params": params}).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(RPC_URL, data=payload,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode()
                ev = log.record(f"solana.{method}", RPC_URL, {"method": method, "params": params},
                                "ok", resp.status, raw, json.loads(raw))
                return ev.response
        except Exception as e:
            err = str(e)
            log.record(f"solana.{method}", RPC_URL, {"method": method}, "error", None,
                       None, None, error=err)
            if "429" in err and attempt < retries - 1:
                time.sleep(10 * (attempt + 1))
                continue
            return {"error": err}


def parse_mint_account(b64: str) -> dict:
    data = base64.b64decode(b64)
    if len(data) < 82:
        return {"error": f"mint data too short: {len(data)} bytes"}
    auth_opt = struct.unpack_from("<I", data, 0)[0]
    mint_auth = base64.b32encode(data[4:36]).decode().lower().rstrip("=")
    # base32 not human Solana format; do proper bs58 decode of authority for display
    supply = struct.unpack_from("<Q", data, 36)[0]
    decimals = data[44]
    frz_opt = struct.unpack_from("<I", data, 46)[0]
    frz = base64.b32encode(data[47:79]).decode().lower().rstrip("=") if frz_opt else None
    return {
        "mint_authority": _bs58(data[4:36]) if auth_opt else None,
        "has_mint_authority": bool(auth_opt),
        "raw_supply": supply,
        "decimals": decimals,
        "freeze_authority": _bs58(data[47:79]) if frz_opt else None,
        "has_freeze_authority": bool(frz_opt),
    }


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

def _bs58(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    out = ""
    while n > 0:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    for byte in b:
        if byte == 0:
            out = "1" + out
        else:
            break
    return out


def verify_token(log: EvidenceLog, mint: str) -> dict:
    """Cross-check a Solana mint directly against the chain."""
    out: dict = {"rpc_url": RPC_URL, "mint": mint}

    acct = _rpc(log, "getAccountInfo", [mint, {"encoding": "base64"}])
    val = (acct.get("result") or {}).get("value")
    if not val:
        out["error"] = "account not found on-chain (or RPC error)"
        return out
    b64data = val["data"][0]
    out["owner_program"] = val.get("owner")
    try:
        mint_parsed = parse_mint_account(b64data)
        # fix authority parsing: bs58 above is computed on the right slices already
        out["mint"] = mint_parsed
    except Exception as e:
        out["mint"] = {"error": f"parse failed: {e}"}

    sup = _rpc(log, "getTokenSupply", [mint])
    sv = (sup.get("result") or {}).get("value")
    if sv:
        out["chain_supply_ui"] = float(sv["uiAmount"]) if sv.get("uiAmount") is not None else None
        out["chain_supply_raw"] = int(sv["amount"])
        out["decimals"] = sv["decimals"]

    largest = _rpc(log, "getTokenLargestAccounts", [mint])
    lv = (largest.get("result") or {}).get("value")
    if lv:
        total = out.get("chain_supply_raw") or sum(int(a["amount"]) for a in lv)
        out["largest_accounts"] = [
            {"address": a["address"], "uiAmount": a.get("uiAmount"),
             "amount": int(a["amount"]), "pct_of_supply": round(100 * int(a["amount"]) / total, 2) if total else None}
            for a in lv[:10]
        ]
        top1 = out["largest_accounts"][0] if out["largest_accounts"] else None
        top10 = out["largest_accounts"]
        if top1:
            out["top1_pct"] = top1["pct_of_supply"]
        if len(top10) == 10:
            out["top10_pct"] = round(sum(a["pct_of_supply"] or 0 for a in top10), 2)
    return out
