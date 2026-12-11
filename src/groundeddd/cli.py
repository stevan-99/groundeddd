"""CLI: python -m groundeddd.cli <address-or-ticker> [--out samples]"""
import argparse, json, sys, time
from pathlib import Path

from .evidence import EvidenceLog
from .agent import run_analysis
from .memo import render_markdown


def main():
    ap = argparse.ArgumentParser(description="GroundedDD token due-diligence")
    ap.add_argument("token", help="Solana address or ticker")
    ap.add_argument("--out", default="samples")
    ap.add_argument("--markdown-only", action="store_true")
    a = ap.parse_args()
    log = EvidenceLog()
    try:
        res = run_analysis(a.token, log)
    except Exception as e:
        print(f"FAILED: {e}\n(API failures were recorded in the evidence log, not fabricated.)", file=sys.stderr)
        Path(a.out).mkdir(exist_ok=True)
        log.save(f"{a.out}/evidence-{a.token}-failed.json")
        sys.exit(1)
    Path(a.out).mkdir(exist_ok=True)
    slug = a.token.lower()
    md = render_markdown(res)
    memo_path = Path(a.out) / f"memo-{slug}.md"
    ev_path = Path(a.out) / f"evidence-{slug}.json"
    memo_path.write_text(md)
    log.save(ev_path)
    print(md)
    print(f"\n---\nMemo: {memo_path}\nEvidence: {ev_path}\n"
          f"Validation: {res['validation']['grounded']}/{res['validation']['figures']} figures grounded", file=sys.stderr)


if __name__ == "__main__":
    main()
