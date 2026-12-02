"""python -m chartwell.headless"""
from .app import build

if __name__ == "__main__":
    app = build()
    app.reset(); app.tracer.reset()
    for s in ("ingest", "summaries", "medrec", "careplans", "billing", "audit"):
        print(s, app.run(s) or "ok", flush=True)
    for m in app.metrics():
        print(m.get("label") or m["note"], m.get("values", ""))
