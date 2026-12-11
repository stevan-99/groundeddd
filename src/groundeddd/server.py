"""FastAPI web UI: paste a Solana address or ticker -> grounded memo + evidence."""
import json, os, time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .evidence import EvidenceLog
from .agent import run_analysis, UngroundedFigure
from .memo import render_markdown, render_html

app = FastAPI(title="GroundedDD")
SAMPLES = Path(os.getenv("GROUNDEDDD_SAMPLES", Path(__file__).parent.parent.parent / "samples"))

FORM = """<!doctype html><html><head><meta charset=utf-8><title>GroundedDD — grounded token due diligence</title>
<style>body{font-family:ui-sans-serif,system-ui;max-width:760px;margin:3rem auto;padding:0 1rem;color:#111;background:#fafaf7}
input,button{font-size:1.05em;padding:.6em .8em;border-radius:8px;border:1px solid #bbb}
button{background:#0b5cff;color:#fff;border:0;cursor:pointer} .muted{color:#666;font-size:.9em}
</style></head><body>
<h1>🛰 GroundedDD</h1>
<p>Token due-diligence agent where <b>every figure is programmatically validated against a recorded API response</b>. Paste a Solana token address or ticker (e.g. <code>JUP</code>, <code>BONK</code>, or a mint address).</p>
<form action="/analyze" method="get">
<input name="token" size="52" placeholder="Solana address or ticker" required>
<button>Analyze →</button>
</form>
<p class="muted">Data: Coingecko API (attribution: coingecko.com) + Solana mainnet JSON-RPC.
Each memo figure links to raw evidence (endpoint, UTC timestamp, response hash).</p>
<p class="muted">Samples: <a href="/sample/jup">JUP</a> · <a href="/sample/bonk">BONK</a> · <a href="/sample/wif">WIF</a></p>
</body></html>"""


@app.get("/", response_class=HTMLResponse)
def home():
    return FORM


@app.get("/analyze", response_class=HTMLResponse)
def analyze(token: str):
    log = EvidenceLog()
    try:
        res = run_analysis(token.strip(), log)
    except Exception as e:
        return HTMLResponse(f"<h1>Analysis failed</h1><p>{e}</p><p>Failures are recorded in the log, not fabricated.</p><a href='/'>← back</a>")
    slug = time.strftime("%Y%m%d-%H%M%S")
    (SAMPLES / f"memo-{slug}.md").write_text(res_markdown := render_markdown(res))
    ev = log.to_json()
    (SAMPLES / f"evidence-{slug}.json").write_text(json.dumps(ev, indent=2, default=str))
    return HTMLResponse(render_html(res, res_markdown, ev))


@app.get("/sample/{slug}", response_class=HTMLResponse)
def sample(slug: str):
    memo = SAMPLES / f"memo-{slug}.md"
    ev = SAMPLES / f"evidence-{slug}.json"
    if not memo.exists() or not ev.exists():
        return HTMLResponse("sample not found", status_code=404)
    evidence = json.loads(ev.read_text())
    from .agent import Fig
    res = {"figs_objs": [], "token": {}, "notes": {}, "validation": {"grounded": "sample", "figures": "sample"}}
    return HTMLResponse(render_html(res, memo.read_text(), evidence))


@app.get("/evidence/{eid}")
def evidence(eid: str):
    p = SAMPLES / f"evidence-{eid}.json"
    if p.exists():
        return JSONResponse(json.loads(p.read_text()))
    return JSONResponse({"error": "not found"}, status_code=404)


@app.post("/_dev/upload_screenshot")
async def upload_screenshot(request: Request):
    """Dev helper: save a screenshot (base64 JSON) into screenshots/."""
    import base64
    body = await request.json()
    out = SAMPLES.parent / "screenshots" / body["name"]
    out.write_bytes(base64.b64decode(body["b64"]))
    return {"saved": out.name}
