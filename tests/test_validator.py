"""Unit tests for the grounding validator (no network needed)."""
import json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from groundeddd.evidence import EvidenceLog

log = EvidenceLog()
log.record("coingecko.test", "https://example/x", {}, "ok", 200,
           json.dumps({"price": 1.2345, "supply": 6861485326979500}), {"price": 1.2345, "supply": 6861485326979500})
ev = log.records[0].evidence_id

def test_literal():
    assert log.is_grounded(1.2345, ev)
    assert log.is_grounded(6861485326979500, ev)
    assert not log.is_grounded(9.999, ev)
    assert not log.is_grounded(1.0, "nonexistent")

def test_missing_record():
    assert not log.is_grounded(1.2345, "deadbeef01")

def test_error_records_not_grounded():
    log.record("coingecko.bad", "https://example/y", {}, "rate_limited", 429, None, None, error="429")
    assert not log.is_grounded(42, log.records[1].evidence_id)

def test_derived_round():
    log.side[ev] = 6861485326.9795
    assert log.derived_matches("round", 6861485327.0, ev)

if __name__ == "__main__":
    test_literal(); test_missing_record(); test_error_records_not_grounded(); test_derived_round()
    print("ALL VALIDATOR TESTS PASSED")
