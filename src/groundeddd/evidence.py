"""Evidence log: every API call is recorded; every memo figure must trace to a record."""
import hashlib, json, time, uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Optional


@dataclass
class Evidence:
    evidence_id: str
    tool: str                 # e.g. "coingecko.search", "solana.getTokenSupply"
    endpoint: str
    params: dict
    timestamp: str            # UTC ISO8601
    status: str               # "ok" | "error" | "rate_limited"
    http_status: Optional[int]
    response_excerpt: Optional[str]   # first N chars of raw response
    response_hash: str        # sha256 of full raw response (verifiable, not fabricated)
    response: Any             # parsed JSON (or error text)
    error: Optional[str] = None


class EvidenceLog:
    """Appends one Evidence record per API call. The memo generator may only
    emit a figure that (a) cites a record and (b) literally appears in that
    record's recorded response. Everything else is refused at render time."""

    def __init__(self, excerpt_chars: int = 4000):
        self.records: list[Evidence] = []
        self.excerpt_chars = excerpt_chars
        self.started = time.time()
        self.side: dict[str, Any] = {}   # auxiliary inputs for derived-figure validation

    def record(self, tool: str, endpoint: str, params: dict, status: str,
               http_status: Optional[int], raw_text: Optional[str],
               parsed: Any, error: Optional[str] = None) -> Evidence:
        raw = raw_text if raw_text is not None else json.dumps(parsed, default=str)
        ev = Evidence(
            evidence_id=uuid.uuid4().hex[:10],
            tool=tool, endpoint=endpoint, params=params,
            timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            status=status, http_status=http_status,
            response_excerpt=(raw or "")[: self.excerpt_chars],
            response_hash=hashlib.sha256((raw or "").encode()).hexdigest()[:16],
            response=parsed, error=error,
        )
        self.records.append(ev)
        return ev

    # ---- grounding checks -------------------------------------------------
    @staticmethod
    def _contains(hay: Any, needle: str) -> bool:
        """True if the numeric value appears in the recorded response."""
        if hay is None or needle == "":
            return False
        return needle in json.dumps(hay, default=str)

    def is_grounded(self, value: Any, evidence_id: str, tolerance: float = 1e-9) -> bool:
        rec = self.get(evidence_id)
        if rec is None or rec.status != "ok" or rec.response is None:
            return False
        sval = self._num_variants(value)
        return any(self._contains(rec.response, v) for v in sval)

    def derived_matches(self, kind: str, value: Any, evidence_id: str) -> bool:
        """Validate a figure DERIVED from a recorded response by recomputing it
        from the raw recorded data (so the memo can include statistics like
        drawdown/volatility without breaking the zero-hallucination rule)."""
        import statistics as st
        rec = self.get(evidence_id)
        if rec is None or rec.status != "ok" or rec.response is None:
            return False
        prices = [p[1] for p in (rec.response.get("prices") or [])] if isinstance(rec.response, dict) else []
        if kind in ("drawdown", "volatility", "min", "max") and len(prices) < 5:
            return False
        try:
            if kind == "drawdown":
                peak = max(prices)
                dd = (min(prices[prices.index(peak):]) / peak - 1) * 100
                return abs(round(dd, 1) - value) < 0.05
            if kind == "volatility":
                rets = [(prices[i] / prices[i-1] - 1) for i in range(1, len(prices))]
                vol = st.pstdev(rets) * (365 ** 0.5) * 100
                return abs(round(vol, 1) - value) < 0.35
            if kind == "min":
                return abs(round(min(prices), 6) - value) < 1e-9
            if kind == "max":
                return abs(round(max(prices), 6) - value) < 1e-9
            if kind == "holderpct1":
                la = self.side.get(evidence_id) or []
                if la and la[0].get("pct_of_supply") is not None:
                    return abs(round(la[0]["pct_of_supply"], 2) - value) < 0.005
                return False
            if kind == "holderpct10":
                la = self.side.get(evidence_id) or []
                if len(la) == 10:
                    tot = round(sum(a["pct_of_supply"] or 0 for a in la), 2)
                    return abs(tot - value) < 0.005
                return False
            if kind == "rank":
                v = self.side.get(evidence_id)
                idx = v[0] if v else None
                return idx is not None and idx + 1 == value
            if kind == "percentile":
                try:
                    v = self.side.get(evidence_id) or (None,)*5
                    peers, mcap = v[3], v[4]
                    p = 100 * sum(1 for x in peers if x < mcap) / len(peers)
                    return abs(round(p, 0) - value) < 0.05
                except Exception:
                    return False
            if kind == "poolratio":
                a, b = self.side.get(evidence_id, (None, None))
                return a is not None and b and abs(round(a / b, 2) - value) < 0.005
            if kind == "ratio":
                a, b = self.side.get(evidence_id, (None, None))
                return a is not None and b and abs(round(a / b * 100, 1) - value) < 0.05
            if kind == "round":
                orig = self.side.get(evidence_id)
                return orig is not None and abs(float(value) - round(orig, 0)) < 1e-9
        except Exception:
            return False
        return False

    @staticmethod
    def _num_variants(value: Any) -> list[str]:
        """A number can appear in JSON in a few spellings (float repr, rounded, sci-notation)."""
        if not isinstance(value, (int, float)):
            return [str(value)]
        out = {repr(value), str(value)}
        try:
            f = float(value)
        except (TypeError, ValueError):
            return list(out)
        for fmt in ("{:.2f}", "{:.4f}", "{:.6f}", "{:.8f}", "{:.10e}", "{:.6e}", "{:.0f}", "{:.3f}", "{:.5f}", "{:.12g}", "{:.13g}", "{:.14g}", "{:.15g}", "{:.17g}"):
            out.add(fmt.format(f))
        # int variants for big ints (ui amounts often integer strings)
        if f == int(f) and abs(f) < 1e30:
            out.add(str(int(f)))
        return [o for o in out if o != ""]

    def get(self, evidence_id: str) -> Optional[Evidence]:
        for r in self.records:
            if r.evidence_id == evidence_id:
                return r
        return None

    def to_json(self) -> dict:
        return {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "api_calls": len(self.records),
            "records": [asdict(r) for r in self.records],
        }

    def save(self, path: str):
        with open(path, "w") as f:
            json.dump(self.to_json(), f, indent=2, default=str)
